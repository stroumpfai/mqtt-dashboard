from __future__ import annotations

import asyncio
import logging
import os
from datetime import datetime

from nicegui import app, ui
from nicegui.client import Client

from config import load_config
from influx import load_influxdb_config, open_writer, create_writer, close_writer, InfluxWriter
from mqtt_manager import start_all
from ui.dashboard import build_dashboard, update_label, update_minmax_label, update_sparkline_label, slots_for_topic

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logger = logging.getLogger(__name__)

config = load_config(os.getenv("CONFIG_PATH", "/config/config.json"))
influxdb_cfg = load_influxdb_config(os.getenv("INFLUXDB_CONFIG_PATH", "/config/influxdb.json"))

# Fan-out: each connected browser client appends its queue here
subscribers: list[asyncio.Queue[tuple[str, str]]] = []

# Shared write client kept open for the app's lifetime
_write_client: InfluxWriter | None = None


async def _startup() -> None:
    global _write_client
    _write_client = await create_writer(influxdb_cfg)
    app.on_shutdown(lambda: asyncio.create_task(close_writer(_write_client)))

    if not await _write_client.health_check():
        logger.error("InfluxDB unreachable at %s — shutting down", influxdb_cfg.url)
        app.shutdown()

    await start_all(config.brokers, _write_client, subscribers)


app.on_startup(_startup)


@ui.page("/")
async def index(client: Client) -> None:
    label_map, minmax_label_map, sparkline_map = build_dashboard(config)
    q: asyncio.Queue[tuple[str, str]] = asyncio.Queue()
    subscribers.append(q)

    async def _watch() -> None:
        while True:
            broker_id, topic = await q.get()
            now = datetime.now()
            # Open a short-lived query client per refresh cycle
            async with open_writer(influxdb_cfg) as reader:
                for slot_key in slots_for_topic(label_map, broker_id, topic):
                    await update_label(label_map, reader, broker_id, topic, slot_key, now)
                for slot_key in slots_for_topic(minmax_label_map, broker_id, topic):
                    await update_minmax_label(minmax_label_map, reader, broker_id, topic, slot_key, now)
                for slot_key in slots_for_topic(sparkline_map, broker_id, topic):
                    await update_sparkline_label(sparkline_map, reader, broker_id, topic, slot_key, now)

    task = asyncio.create_task(_watch())

    def _on_disconnect() -> None:
        task.cancel()
        try:
            subscribers.remove(q)
        except ValueError:
            pass

    client.on_disconnect(_on_disconnect)


ui.run(host="0.0.0.0", port=8080, title="MQTT Dashboard", reload=False)
