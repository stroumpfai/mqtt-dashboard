from __future__ import annotations

import asyncio
import logging
import os
from datetime import datetime, timezone

from influxdb_client import Point
from nicegui import app, ui
from nicegui.client import Client

from config import load_config
from influx import load_influxdb_config, open_writer, create_writer, close_writer, InfluxWriter, MEASUREMENT
from mqtt_manager import start_all, stop_all
from ui.dashboard import (
    LabelMap, MinMaxLabelMap, SparklineLabelMap,
    build_dashboard, update_label, update_minmax_label, update_sparkline_label, slots_for_topic,
)


config = load_config(os.getenv("CONFIG_PATH", "/config/config.json"))

logging.basicConfig(level=config.log_level, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logging.getLogger("nicegui").setLevel(logging.WARNING)
logging.getLogger("asyncio").setLevel(logging.WARNING)
logging.getLogger("hpack").setLevel(logging.WARNING)
logger = logging.getLogger(__name__)
logger.info("MQTT Dashboard version=%s build=%s", os.getenv("VERSION", "dev"), os.getenv("BUILD_TIME", "unknown"))
influxdb_cfg = load_influxdb_config(os.getenv("INFLUXDB_CONFIG_PATH", "/config/influxdb.json"))

# Fan-out: each connected browser client appends its queue here.
# Bounded — mqtt_manager drops the oldest notification when a queue is full,
# so a message flood or stalled client cannot grow memory without limit.
QUEUE_MAXSIZE = 100
subscribers: list[asyncio.Queue[tuple[str, str]]] = []

# Shared write client kept open for the app's lifetime
_write_client: InfluxWriter | None = None


async def _shutdown() -> None:
    await stop_all()
    if _write_client is not None:
        await close_writer(_write_client)


async def _startup() -> None:
    global _write_client
    _write_client = await create_writer(influxdb_cfg)

    if not await _write_client.health_check():
        logger.error("InfluxDB unreachable or unauthorized at %s — shutting down", influxdb_cfg.url)
        app.shutdown()
        return

    # Record dashboard boot time in InfluxDB (visible in Grafana as boot events)
    boot_time = datetime.now(timezone.utc)
    boot_point = (
        Point(MEASUREMENT)
        .tag("broker_id", "_dashboard")
        .tag("topic", "_boot")
        .tag("json_key", "boot")
        .field("value", 1.0)
        .time(boot_time)
    )
    try:
        api = _write_client._client.write_api()
        await api.write(bucket=influxdb_cfg.bucket, org=influxdb_cfg.org, record=boot_point)
        logger.info("Dashboard boot recorded at %s", boot_time.isoformat())
    except Exception:
        logger.exception("Failed to record boot time — check token/bucket/org in influxdb.json")

    start_all(config.brokers, config.tabs, _write_client, subscribers, config.no_display)


async def _watch(
    q: asyncio.Queue[tuple[str, str]],
    label_map: LabelMap,
    minmax_label_map: MinMaxLabelMap,
    sparkline_map: SparklineLabelMap,
) -> None:
    async with open_writer(influxdb_cfg) as reader:
        try:
            while True:
                broker_id, topic = await q.get()
                logger.debug("WATCH got (%s, %s) — label_slots=%s minmax_slots=%s sparkline_slots=%s",
                             broker_id, topic,
                             slots_for_topic(label_map, broker_id, topic),
                             slots_for_topic(minmax_label_map, broker_id, topic),
                             slots_for_topic(sparkline_map, broker_id, topic))
                now = datetime.now(timezone.utc)
                for slot_key in slots_for_topic(label_map, broker_id, topic):
                    await update_label(label_map, reader, broker_id, topic, slot_key, now)
                for slot_key in slots_for_topic(minmax_label_map, broker_id, topic):
                    await update_minmax_label(minmax_label_map, reader, broker_id, topic, slot_key, now)
                for slot_key in slots_for_topic(sparkline_map, broker_id, topic):
                    await update_sparkline_label(sparkline_map, reader, broker_id, topic, slot_key, now)
        except Exception:
            logger.exception("_watch() crashed")


app.on_startup(_startup)
app.on_shutdown(_shutdown)


@ui.page("/")
async def index(client: Client) -> None:
    label_map, minmax_label_map, sparkline_map = build_dashboard(config)

    now = datetime.now(timezone.utc)
    try:
        async with open_writer(influxdb_cfg) as reader:
            for broker_id, topic, slot_key in label_map:
                await update_label(label_map, reader, broker_id, topic, slot_key, now)
            for broker_id, topic, slot_key in minmax_label_map:
                await update_minmax_label(minmax_label_map, reader, broker_id, topic, slot_key, now)
            for broker_id, topic, slot_key in sparkline_map:
                await update_sparkline_label(sparkline_map, reader, broker_id, topic, slot_key, now)
    except Exception as exc:
        # Don't let an InfluxDB hiccup dump a full traceback per page load — the
        # page still renders (empty), and live updates arrive via _watch().
        logger.warning("Initial InfluxDB load failed, rendering empty: %s", exc)

    q: asyncio.Queue[tuple[str, str]] = asyncio.Queue(maxsize=QUEUE_MAXSIZE)
    subscribers.append(q)
    task = asyncio.create_task(_watch(q, label_map, minmax_label_map, sparkline_map))

    def _on_delete() -> None:
        task.cancel()
        try:
            subscribers.remove(q)
        except ValueError:
            pass

    # on_delete, not on_disconnect: since NiceGUI 3.0 on_disconnect fires on any
    # transient socket drop, and the client may reconnect to this same page.
    client.on_delete(_on_delete)


# reconnect_timeout: keep a page's client alive across short network drops so
# the browser reconnects in place instead of reloading back to the first tab.
ui.run(host="0.0.0.0", port=8080, title="MQTT Dashboard", reload=False, reconnect_timeout=30)
