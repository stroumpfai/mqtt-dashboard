from __future__ import annotations

import logging
import os

from datetime import datetime

from nicegui import app, ui

from config import load_config
from history import HistoryStore
from mqtt_manager import MessageStore, start_all
from ui.dashboard import build_dashboard, update_label, update_minmax_label

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

config = load_config(os.getenv("CONFIG_PATH", "/config/config.json"))
store: MessageStore = {}
history_store: HistoryStore = {}


async def _startup() -> None:
    await start_all(config.brokers, store)


app.on_startup(_startup)


@ui.page("/")
def index() -> None:
    label_map, minmax_label_map = build_dashboard(config)
    last_received: dict[tuple[str, str, str], datetime] = {}

    def refresh() -> None:
        now = datetime.now()
        for (broker_id, topic, slot_key) in label_map:
            if (broker_id, topic) in store:
                payload, received_at = store[(broker_id, topic)]
                update_label(label_map, broker_id, topic, slot_key, payload, received_at, now)
        for (broker_id, topic, slot_key) in minmax_label_map:
            if (broker_id, topic) in store:
                payload, received_at = store[(broker_id, topic)]
                key = (broker_id, topic, slot_key)
                changed = received_at != last_received.get(key)
                update_minmax_label(
                    minmax_label_map, history_store,
                    broker_id, topic, slot_key,
                    payload, received_at, now,
                    skip_history=not changed,
                )
                if changed:
                    last_received[key] = received_at

    ui.timer(1.0, refresh)


ui.run(host="0.0.0.0", port=8080, title="MQTT Dashboard", reload=False)
