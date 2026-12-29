from __future__ import annotations

import asyncio
import html
import logging
import os
from datetime import datetime, timezone

from fastapi import Response
from nicegui import app, ui
from nicegui.client import Client

from config import load_config
from mqtt_manager import start_all, stop_all
from page_limit import PageLimit
from store import Store
from ui.dashboard import (
    LabelMap, MinMaxLabelMap, SparklineLabelMap,
    build_dashboard, update_label, update_minmax_label, update_sparkline_label, slots_for_topic,
    refresh_staleness,
)
from ui.history import HistoryDialog


config = load_config(os.getenv("CONFIG_PATH", "/config/config.json"))

logging.basicConfig(level=config.log_level, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logging.getLogger("nicegui").setLevel(logging.WARNING)
logging.getLogger("asyncio").setLevel(logging.WARNING)
logging.getLogger("hpack").setLevel(logging.WARNING)
logger = logging.getLogger(__name__)
logger.info("MQTT Dashboard version=%s build=%s", os.getenv("VERSION", "dev"), os.getenv("BUILD_TIME", "unknown"))

DATA_PATH = os.getenv("DATA_PATH", "/data/mqtt-dashboard.db")
store = Store(DATA_PATH, config.series)

FLUSH_INTERVAL = 5.0      # seconds between writes of queued values to SQLite
PRUNE_INTERVAL = 3600.0   # seconds between retention clean-ups
STALE_CHECK_INTERVAL = 5.0  # seconds between staleness checks per browser client

# Fan-out: each connected browser client appends its queue here.
# Bounded — mqtt_manager drops the oldest notification when a queue is full,
# so a message flood or stalled client cannot grow memory without limit.
QUEUE_MAXSIZE = 100
subscribers: list[asyncio.Queue[tuple[str, str]]] = []

# Open pages at once. A closed or reloaded page keeps its place until
# RECONNECT_TIMEOUT has passed, and one that never connects for about a minute.
MAX_PAGES = 50
MAX_PAGES_PER_VISITOR = 10
RECONNECT_TIMEOUT = 30.0  # seconds
REFUSED_RETRY = 30        # seconds until a refused page tries again

# Addresses or networks of the reverse proxy, separated by commas. Only requests
# from there may name the visitor's address in X-Forwarded-For.
TRUSTED_PROXY = os.getenv("TRUSTED_PROXY", "").strip()
page_limit = PageLimit(MAX_PAGES, MAX_PAGES_PER_VISITOR if TRUSTED_PROXY else None)

_persist_task: asyncio.Task | None = None


async def _persist_loop() -> None:
    since_prune = 0.0
    while True:
        await asyncio.sleep(FLUSH_INTERVAL)
        try:
            store.flush()
            since_prune += FLUSH_INTERVAL
            if since_prune >= PRUNE_INTERVAL:
                since_prune = 0.0
                store.prune()
        except Exception:
            logger.exception("Store maintenance failed")


async def _shutdown() -> None:
    await stop_all()
    if _persist_task is not None:
        _persist_task.cancel()
    store.close()


async def _startup() -> None:
    global _persist_task
    if not TRUSTED_PROXY:
        logger.warning(
            "TRUSTED_PROXY is not set: the number of open pages is limited in total (%d), "
            "but not per visitor. Behind a reverse proxy, set it to the proxy's address",
            MAX_PAGES,
        )
    try:
        store.open()
    except Exception:
        # Usual cause: Docker created the mounted host folder, which then belongs to root.
        logger.exception(
            "Cannot open the data store %s — shutting down. Its folder must exist and be "
            "writable by UID %d, GID %d: create it on the host before the first start, "
            "or change its owner",
            DATA_PATH, os.getuid(), os.getgid(),
        )
        app.shutdown()
        return
    _persist_task = asyncio.create_task(_persist_loop(), name="store-persist")
    start_all(config.brokers, config.tabs, store, subscribers, config.no_display)


async def _watch(
    q: asyncio.Queue[tuple[str, str]],
    label_map: LabelMap,
    minmax_label_map: MinMaxLabelMap,
    sparkline_map: SparklineLabelMap,
) -> None:
    try:
        while True:
            message_topic = await q.get()
            now = datetime.now(timezone.utc)
            # The cards of the topic itself, and of every series it is part of.
            for broker_id, topic in (message_topic, *store.series_of(*message_topic)):
                for slot_key in slots_for_topic(label_map, broker_id, topic):
                    update_label(label_map, store, broker_id, topic, slot_key, now)
                for slot_key in slots_for_topic(minmax_label_map, broker_id, topic):
                    update_minmax_label(minmax_label_map, store, broker_id, topic, slot_key, now)
                for slot_key in slots_for_topic(sparkline_map, broker_id, topic):
                    update_sparkline_label(sparkline_map, store, broker_id, topic, slot_key, now)
    except Exception:
        logger.exception("_watch() crashed")


app.on_startup(_startup)
app.on_shutdown(_shutdown)


def _refused_page() -> Response:
    return Response(
        f'''<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="light dark">
<meta http-equiv="refresh" content="{REFUSED_RETRY}">
<title>{html.escape(config.title)}</title>
</head>
<body style="font-family: sans-serif; text-align: center; margin: 20vh 1rem">
<h1>Too many open pages</h1>
<p>Close a dashboard page you no longer need. This page tries again every {REFUSED_RETRY} seconds.</p>
</body>
</html>''',
        status_code=503,
        media_type="text/html",
        headers={"Retry-After": str(REFUSED_RETRY), "Cache-Control": "no-store"},
    )


@ui.page("/")
async def index(client: Client) -> Response | None:
    place = page_limit.acquire(client.ip)
    if place is None:
        client.delete()  # otherwise NiceGUI keeps it for about a minute
        return _refused_page()
    # Registered before anything can fail, so that the place is always freed.
    client.on_delete(lambda: page_limit.release(place))

    history: HistoryDialog | None = None
    label_map, minmax_label_map, sparkline_map = build_dashboard(
        config, on_history=lambda target: history.open(target),
    )
    history = HistoryDialog(store, config.fonts)

    now = datetime.now(timezone.utc)
    for broker_id, topic, slot_key in label_map:
        update_label(label_map, store, broker_id, topic, slot_key, now)
    for broker_id, topic, slot_key in minmax_label_map:
        update_minmax_label(minmax_label_map, store, broker_id, topic, slot_key, now)
    for broker_id, topic, slot_key in sparkline_map:
        update_sparkline_label(sparkline_map, store, broker_id, topic, slot_key, now)

    # A silent sensor sends nothing to trigger an update, so check on a timer.
    ui.timer(
        STALE_CHECK_INTERVAL,
        lambda: refresh_staleness(label_map, minmax_label_map, store, datetime.now(timezone.utc)),
    )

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
    return None


# reconnect_timeout: keep a page's client alive across short network drops so
# the browser reconnects in place instead of reloading back to the first tab.
ui.run(
    host="0.0.0.0", port=8080, title="MQTT Dashboard", reload=False,
    reconnect_timeout=RECONNECT_TIMEOUT,
    forwarded_allow_ips=TRUSTED_PROXY or None,
)
