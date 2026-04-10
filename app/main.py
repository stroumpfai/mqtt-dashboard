from __future__ import annotations

import logging
import os

from datetime import datetime

from nicegui import app, ui

from config import load_config
from mqtt_manager import MessageStore, start_all
from ui.dashboard import build_dashboard, update_label

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

config = load_config(os.getenv("CONFIG_PATH", "/config/config.json"))
store: MessageStore = {}


async def _startup() -> None:
    await start_all(config.brokers, store)


app.on_startup(_startup)


@ui.page("/")
def index() -> None:
    label_map = build_dashboard(config)

    def refresh() -> None:
        now = datetime.now()
        for (broker_id, topic, slot_key) in label_map:
            if (broker_id, topic) in store:
                payload, received_at = store[(broker_id, topic)]
                update_label(label_map, broker_id, topic, slot_key, payload, received_at, now)

    ui.timer(1.0, refresh)


ui.run(host="0.0.0.0", port=8080, title="MQTT Dashboard", reload=False)
