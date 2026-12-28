from __future__ import annotations

import asyncio
import logging
import math
import ssl
import time
from collections.abc import Callable, Sequence
from datetime import datetime, timezone

import aiomqtt

from dataclasses import replace
from functools import partial

from config import BrokerConfig, SeriesConfig, TopicConfig, TabConfig, ValueConfig
from decoders import decode
from store import Store


logger = logging.getLogger(__name__)

# Cap stored string values — a hostile or misconfigured publisher must not
# be able to bloat memory and the database with huge payloads.
MAX_STRING_VALUE_LEN = 256


def _classify(s: str) -> tuple[float | None, bool]:
    """Classify a string value for storage.

    Returns (float_value, is_non_finite):
      (v, False)   — finite numeric → write as float
      (None, True) — non-finite (inf/nan) → skip entirely
      (None, False)— non-numeric string → write as string
    """
    try:
        v = float(s)
    except (ValueError, TypeError):
        return None, False
    if math.isfinite(v):
        return v, False
    return None, True


def _build_client_kwargs(broker: BrokerConfig) -> dict:
    kwargs: dict = {"hostname": broker.host, "port": broker.port}
    if broker.username:
        kwargs["username"] = broker.username
    if broker.password:
        kwargs["password"] = broker.password
    if broker.tls:
        kwargs["tls_params"] = aiomqtt.TLSParameters()
    has_tls = "tls_params" in kwargs or "tls_context" in kwargs
    logger.info(
        "Broker '%s': connecting to %s:%d (auth=%s, tls=%s) …",
        broker.name, broker.host, broker.port,
        "yes" if broker.username else "no",
        "yes" if has_tls else "no",
    )
    if broker.port == 8883 and not has_tls:
        logger.warning(
            "Broker '%s': port 8883 typically requires TLS but no tls_params/tls_context "
            "is configured — connection will likely time out waiting for TLS handshake",
            broker.name,
        )
    return kwargs


async def _attempt_connect(
    broker: BrokerConfig,
    kwargs: dict,
    t0: float,
    reconnect_interval: int,
) -> aiomqtt.Client | None:
    has_tls = "tls_params" in kwargs
    client = aiomqtt.Client(**kwargs)
    try:
        # asyncio.timeout covers TCP connect + MQTT handshake;
        # aiomqtt's own timeout param only applies after TCP is up.
        async with asyncio.timeout(30):
            await client.__aenter__()
        return client
    except TimeoutError:
        elapsed = asyncio.get_event_loop().time() - t0
        logger.warning(
            "Broker '%s' connection timed out after %.1fs "
            "(port=%d, auth=%s, tls=%s) — reconnecting in %ds",
            broker.name, elapsed, broker.port,
            "yes" if broker.username else "no",
            "yes" if has_tls else "no",
            reconnect_interval,
        )
    except ssl.SSLError as e:
        logger.warning(
            "Broker '%s' TLS/SSL error: [%s] %s — "
            "check certificate validity and TLS configuration; reconnecting in %ds",
            broker.name, type(e).__name__, e, reconnect_interval,
        )
    except OSError as e:
        logger.warning(
            "Broker '%s' network error: [%s] %s — reconnecting in %ds",
            broker.name, type(e).__name__, e, reconnect_interval,
        )
    except aiomqtt.MqttError as e:
        logger.warning(
            "Broker '%s' MQTT error during connect: [%s] %s — reconnecting in %ds",
            broker.name, type(e).__name__, e, reconnect_interval,
        )
    except Exception:
        logger.exception(
            "Unexpected error connecting to broker '%s' — reconnecting in %ds",
            broker.name, reconnect_interval,
        )
    await asyncio.sleep(reconnect_interval)
    return None


async def _disconnect(client: aiomqtt.Client) -> None:
    try:
        await client.__aexit__(None, None, None)
    except Exception:
        pass


def _process_plain(
    broker_id: str, topic_str: str, payload: str, store: Store,
) -> None:
    value_str = decode(payload, "plain", "plain")
    float_val, is_non_finite = _classify(value_str)
    if float_val is not None:
        logger.debug("WRITE [%s] %s plain=%s", broker_id, topic_str, float_val)
        store.write_value(broker_id, topic_str, "plain", float_val, datetime.now(timezone.utc))
    elif not is_non_finite:
        value_str = value_str[:MAX_STRING_VALUE_LEN]
        logger.debug("WRITE_STR [%s] %s plain=%r", broker_id, topic_str, value_str)
        store.write_string_value(broker_id, topic_str, "plain", value_str, datetime.now(timezone.utc))
    else:
        logger.debug("SKIP [%s] %s — non-finite: %r", broker_id, topic_str, value_str)


def _process_json(
    broker_id: str, topic_str: str, payload: str, topic_cfg: TopicConfig, store: Store,
) -> None:
    for val in topic_cfg.values:
        value_str = decode(payload, "json", val.json_key)
        float_val, is_non_finite = _classify(value_str)
        if float_val is not None:
            logger.debug("WRITE [%s] %s %s=%s", broker_id, topic_str, val.json_key, float_val)
            store.write_value(broker_id, topic_str, val.json_key, float_val, datetime.now(timezone.utc))
        elif not is_non_finite and value_str and value_str != "?":
            value_str = value_str[:MAX_STRING_VALUE_LEN]
            logger.debug("WRITE_STR [%s] %s %s=%r", broker_id, topic_str, val.json_key, value_str)
            store.write_string_value(broker_id, topic_str, val.json_key, value_str, datetime.now(timezone.utc))
        else:
            logger.debug("SKIP [%s] %s key=%r — not storable: %r", broker_id, topic_str, val.json_key, value_str)


def _notify(q: asyncio.Queue[tuple[str, str]], item: tuple[str, str]) -> None:
    """Enqueue a refresh notification, dropping the oldest entry when full.

    Queues are bounded so a message flood (or a stalled client) cannot grow
    memory without limit — for a "latest value" dashboard, dropping stale
    notifications is harmless.
    """
    try:
        q.put_nowait(item)
    except asyncio.QueueFull:
        try:
            q.get_nowait()
        except asyncio.QueueEmpty:
            pass
        q.put_nowait(item)


async def _run_message_loop(
    broker: BrokerConfig,
    topic_map: dict[str, TopicConfig],
    client: aiomqtt.Client,
    store: Store,
    subscribers: list[asyncio.Queue[tuple[str, str]]],
    current_topics: Callable[[], dict[str, TopicConfig]] | None = None,
    ends: Sequence[float] = (),
) -> None:
    """Subscribe and store what arrives.

    ends are the times at which a series source stops ('until'). After each of
    them topic_map is replaced by current_topics(), so that the source is no
    longer subscribed, exactly as after a restart.
    """
    if current_topics is not None:  # an 'until' may have passed while disconnected
        _replace(topic_map, current_topics())
    for topic in topic_map:
        await client.subscribe(topic)
    next_end = _next_end(ends)

    async for message in client.messages:
        if current_topics is not None and next_end is not None and time.time() >= next_end:
            current = current_topics()
            for topic in topic_map.keys() - current.keys():
                logger.info("Broker '%s': a series source has ended, unsubscribing %s", broker.name, topic)
                await client.unsubscribe(topic)
            _replace(topic_map, current)
            next_end = _next_end(ends)
        topic_str = str(message.topic)
        payload = (
            message.payload.decode(errors="replace")
            if isinstance(message.payload, (bytes, bytearray))
            else str(message.payload)
        )
        logger.debug("MSG  [%s] %s = %r", broker.id, topic_str, payload)

        topic_cfg = topic_map.get(topic_str)
        if topic_cfg is None:
            logger.debug("SKIP [%s] %s — not in topic_map", broker.id, topic_str)
            continue

        if topic_cfg.decoder == "plain":
            _process_plain(broker.id, topic_str, payload, store)
        elif topic_cfg.decoder == "json":
            _process_json(broker.id, topic_str, payload, topic_cfg, store)

        for q in subscribers:
            _notify(q, (broker.id, topic_str))


def _replace(topic_map: dict[str, TopicConfig], current: dict[str, TopicConfig]) -> None:
    topic_map.clear()
    topic_map.update(current)


def _next_end(ends: Sequence[float]) -> float | None:
    now_ts = time.time()
    return min((end for end in ends if end > now_ts), default=None)


async def run_broker(
    broker: BrokerConfig,
    topic_map: dict[str, TopicConfig],
    store: Store,
    subscribers: list[asyncio.Queue[tuple[str, str]]],
    current_topics: Callable[[], dict[str, TopicConfig]] | None = None,
    ends: Sequence[float] = (),
) -> None:
    if not topic_map:
        logger.warning("Broker '%s' has no subscribed topics — task will not run", broker.name)
        return

    reconnect_interval = 5

    while True:
        kwargs = _build_client_kwargs(broker)
        t0 = asyncio.get_event_loop().time()
        client = await _attempt_connect(broker, kwargs, t0, reconnect_interval)
        if client is None:
            continue

        logger.info("Connected to broker '%s' (%s:%d)", broker.name, broker.host, broker.port)
        try:
            await _run_message_loop(broker, topic_map, client, store, subscribers, current_topics, ends)
        except aiomqtt.MqttError as e:
            logger.warning("Broker '%s' connection error: %s — reconnecting in %ds", broker.name, e, reconnect_interval)
        except Exception:
            logger.exception("Unexpected error for broker '%s' — reconnecting in %ds", broker.name, reconnect_interval)
        finally:
            await _disconnect(client)

        await asyncio.sleep(reconnect_interval)


_broker_tasks: list[asyncio.Task] = []


async def stop_all() -> None:
    """Cancel all broker tasks and clear the task list."""
    for task in _broker_tasks:
        task.cancel()
    await asyncio.gather(*_broker_tasks, return_exceptions=True)
    _broker_tasks.clear()


def _merge_topic(
    broker_topic_maps: dict[str, dict[str, TopicConfig]],
    topic: TopicConfig,
    tab_name: str,
) -> None:
    existing = broker_topic_maps[topic.broker_id].get(topic.topic)
    if existing is None:
        broker_topic_maps[topic.broker_id][topic.topic] = topic
        return
    if existing.decoder != topic.decoder:
        logger.warning(
            "Topic %r for broker %r has conflicting decoder across tabs/areas "
            "— keeping first definition, ignoring tab %r",
            topic.topic, topic.broker_id, tab_name,
        )
        return
    if topic.decoder == "json":
        existing_keys = {v.json_key for v in existing.values}
        new_values = [v for v in topic.values if v.json_key not in existing_keys]
        if new_values:
            broker_topic_maps[topic.broker_id][topic.topic] = replace(
                existing, values=existing.values + new_values
            )


def _source_topics(series: SeriesConfig) -> list[TopicConfig]:
    """The topics to subscribe for a series.

    Replaced sensors are left out: a retained message would otherwise be
    recorded as a fresh value at each reconnect.
    """
    now_ts = time.time()
    return [
        TopicConfig(
            broker_id=source.broker_id,
            topic=source.topic,
            decoder=source.decoder,
            values=[ValueConfig(json_key=source.json_key, label="")] if source.json_key else [],
        )
        for source in series.sources if not source.ended(now_ts)
    ]


def _build_broker_topic_maps(
    brokers: list[BrokerConfig],
    tabs: list[TabConfig],
    no_display: Sequence[TopicConfig] = (),
) -> dict[str, dict[str, TopicConfig]]:
    broker_topic_maps: dict[str, dict[str, TopicConfig]] = {b.id: {} for b in brokers}
    for tab in tabs:
        for area in tab.areas:
            for card in area.topics:
                for topic in _source_topics(card.series) if card.series else [card]:
                    _merge_topic(broker_topic_maps, topic, tab.name)
    # Stored without a card. Merged, since a series may read other keys of the same topic.
    for topic in no_display:
        _merge_topic(broker_topic_maps, topic, "no_display")

    return broker_topic_maps


def start_all(
    brokers: list[BrokerConfig],
    tabs: list[TabConfig],
    store: Store,
    subscribers: list[asyncio.Queue[tuple[str, str]]],
    no_display: Sequence[TopicConfig] = (),
) -> None:
    broker_topic_maps = _build_broker_topic_maps(brokers, tabs, no_display)
    # When the 'until' of a series source passes, its broker task builds its topics again.
    ends = sorted({
        source.until
        for tab in tabs for area in tab.areas for card in area.topics if card.series
        for source in card.series.sources if source.until is not None
    })

    def current_topics(broker_id: str) -> dict[str, TopicConfig]:
        return _build_broker_topic_maps(brokers, tabs, no_display)[broker_id]

    for broker in brokers:
        task = asyncio.create_task(
            run_broker(
                broker, broker_topic_maps[broker.id], store, subscribers,
                current_topics=partial(current_topics, broker.id) if ends else None, ends=ends,
            ),
            name=f"mqtt-{broker.id}",
        )
        _broker_tasks.append(task)
        logger.info("Started MQTT task for broker '%s'", broker.name)
