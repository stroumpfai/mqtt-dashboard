from __future__ import annotations

import asyncio
import logging
import math
from datetime import datetime, timezone

import aiomqtt

from config import BrokerConfig, TopicConfig
from decoders import decode
from influx import InfluxWriter

logger = logging.getLogger(__name__)


def _to_float(s: str) -> float | None:
    try:
        v = float(s)
    except (ValueError, TypeError):
        return None
    if not math.isfinite(v):
        return None
    return v


async def run_broker(
    broker: BrokerConfig,
    writer: InfluxWriter,
    subscribers: list[asyncio.Queue[tuple[str, str]]],
) -> None:
    topic_map: dict[str, TopicConfig] = {
        t.topic: t
        for area in broker.areas
        for t in area.topics
    }
    topics = list(topic_map)
    if not topics:
        return

    reconnect_interval = 5

    while True:
        try:
            kwargs: dict = dict(hostname=broker.host, port=broker.port)
            if broker.username:
                kwargs["username"] = broker.username
            if broker.password:
                kwargs["password"] = broker.password

            async with aiomqtt.Client(**kwargs) as client:
                logger.info("Connected to broker '%s' (%s:%d)", broker.name, broker.host, broker.port)
                for topic in topics:
                    await client.subscribe(topic)

                async for message in client.messages:
                    topic_str = str(message.topic)
                    payload = message.payload.decode(errors="replace") if isinstance(message.payload, (bytes, bytearray)) else str(message.payload)
                    logger.debug("MSG  [%s] %s = %r", broker.id, topic_str, payload)

                    topic_cfg = topic_map.get(topic_str)
                    if topic_cfg is None:
                        logger.debug("SKIP [%s] %s — not in topic_map", broker.id, topic_str)
                        continue

                    if topic_cfg.decoder == "plain":
                        value_str = decode(payload, "plain", "plain")
                        float_val = _to_float(value_str)
                        if float_val is not None:
                            logger.debug("WRITE [%s] %s plain=%s", broker.id, topic_str, float_val)
                            await writer.write_value(broker.id, topic_str, "plain", float_val, datetime.now(timezone.utc))
                        else:
                            logger.debug("SKIP [%s] %s — not numeric: %r", broker.id, topic_str, value_str)
                    elif topic_cfg.decoder == "json":
                        for val in topic_cfg.values:
                            value_str = decode(payload, "json", val.json_key)
                            float_val = _to_float(value_str)
                            if float_val is not None:
                                logger.debug("WRITE [%s] %s %s=%s", broker.id, topic_str, val.json_key, float_val)
                                await writer.write_value(broker.id, topic_str, val.json_key, float_val, datetime.now(timezone.utc))
                            else:
                                logger.debug("SKIP [%s] %s key=%r — not numeric: %r", broker.id, topic_str, val.json_key, value_str)

                    for q in list(subscribers):
                        q.put_nowait((broker.id, topic_str))

        except aiomqtt.MqttError as e:
            logger.warning("Broker '%s' connection error: %s — reconnecting in %ds", broker.name, e, reconnect_interval)
            await asyncio.sleep(reconnect_interval)
        except Exception:
            logger.exception("Unexpected error for broker '%s' — reconnecting in %ds", broker.name, reconnect_interval)
            await asyncio.sleep(reconnect_interval)


_broker_tasks: list[asyncio.Task] = []


async def start_all(
    brokers: list[BrokerConfig],
    writer: InfluxWriter,
    subscribers: list[asyncio.Queue[tuple[str, str]]],
) -> None:
    for broker in brokers:
        task = asyncio.create_task(run_broker(broker, writer, subscribers), name=f"mqtt-{broker.id}")
        _broker_tasks.append(task)
        logger.info("Started MQTT task for broker '%s'", broker.name)
