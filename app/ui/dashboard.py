from __future__ import annotations

from datetime import datetime, timedelta
from typing import Optional

from nicegui import ui

from config import AppConfig, FontConfig
from decoders import decode
from history import HistoryStore, record as history_record, get_stats as history_get_stats

# label_map[(broker_id, topic, slot_key)] = (value_label, time_label, suffix, stale_after, decoder, decimals)
# slot_key is "" for plain topics, or the dot-notation json_key for JSON value entries.
LabelMap = dict[tuple[str, str, str], tuple[ui.label, ui.label, str, Optional[int], str, Optional[int]]]

# minmax_label_map[(broker_id, topic, slot_key)] = (value_label, time_label, ago_label, min_label, max_label,
#                                                    suffix, stale_after, decoder, decimals)
MinMaxLabelMap = dict[
    tuple[str, str, str],
    tuple[ui.label, ui.label, ui.label, ui.label, ui.label, str, Optional[int], str, Optional[int]],
]


def build_dashboard(config: AppConfig) -> tuple[LabelMap, MinMaxLabelMap]:
    label_map: LabelMap = {}
    minmax_label_map: MinMaxLabelMap = {}

    ui.query("body").style("background-color: #f5f5f5")

    f = config.fonts

    with ui.column().classes("w-full q-pa-md gap-0"):
        ui.label(config.title).classes("text-weight-medium q-mb-md").style(f"font-size: {f.title}px")

        with ui.tabs().classes("w-full bg-white rounded shadow-1") as tabs:
            broker_tabs = {b.id: ui.tab(b.name) for b in config.brokers}

        with ui.tab_panels(tabs, value=broker_tabs[config.brokers[0].id] if config.brokers else None).classes("w-full bg-transparent q-mt-md"):
            for broker in config.brokers:
                with ui.tab_panel(broker_tabs[broker.id]).classes("q-pa-none"):
                    for area in broker.areas:
                        ui.label(area.name).classes("text-weight-medium text-grey-8 q-mb-none q-mt-md").style(f"font-size: {f.area}px")
                        with ui.element("div").classes("flex flex-wrap gap-4 w-full"):
                            for topic_cfg in area.topics:
                                if topic_cfg.decoder == "json" and topic_cfg.values:
                                    for val in topic_cfg.values:
                                        suffix = f" {val.unit}" if val.unit else ""
                                        if val.card == "minmax":
                                            labels = _build_minmax_card(val.label, val.unit, f)
                                            minmax_label_map[(broker.id, topic_cfg.topic, val.json_key)] = (
                                                *labels, suffix, val.stale_after, topic_cfg.decoder, val.decimals
                                            )
                                        else:
                                            with ui.card().classes("bg-white items-center").style("min-width: 160px; flex: 1 1 160px"):
                                                ui.label(val.label).classes("text-grey-6 q-mb-xs").style(f"font-size: {f.label}px")
                                                with ui.row().classes("items-baseline gap-1 justify-center"):
                                                    value_label = ui.label("—").classes("text-weight-bold text-grey-9").style(f"font-size: {f.value}px")
                                                    ui.label(val.unit or "").classes("text-weight-bold text-grey-5").style(f"font-size: {f.unit}px")
                                                time_label = ui.label("no data").classes("text-grey-4 q-mt-xs").style(f"font-size: {f.timestamp}px")
                                            label_map[(broker.id, topic_cfg.topic, val.json_key)] = (
                                                value_label, time_label, suffix, val.stale_after, topic_cfg.decoder, val.decimals
                                            )
                                else:
                                    suffix = f" {topic_cfg.unit}" if topic_cfg.unit else ""
                                    if topic_cfg.card == "minmax":
                                        labels = _build_minmax_card(topic_cfg.label, topic_cfg.unit, f)
                                        minmax_label_map[(broker.id, topic_cfg.topic, "")] = (
                                            *labels, suffix, topic_cfg.stale_after, topic_cfg.decoder, topic_cfg.decimals
                                        )
                                    else:
                                        with ui.card().classes("bg-white items-center").style("min-width: 160px; flex: 1 1 160px"):
                                            ui.label(topic_cfg.label).classes("text-grey-6 q-mb-xs").style(f"font-size: {f.label}px")
                                            with ui.row().classes("items-baseline gap-1 justify-center"):
                                                value_label = ui.label("—").classes("text-weight-bold text-grey-9").style(f"font-size: {f.value}px")
                                                ui.label(topic_cfg.unit or "").classes("text-weight-bold text-grey-5").style(f"font-size: {f.unit}px")
                                            time_label = ui.label("no data").classes("text-grey-4 q-mt-xs").style(f"font-size: {f.timestamp}px")
                                        label_map[(broker.id, topic_cfg.topic, "")] = (
                                            value_label, time_label, suffix, topic_cfg.stale_after, topic_cfg.decoder, topic_cfg.decimals
                                        )

    return label_map, minmax_label_map


def _build_minmax_card(
    label_text: str,
    unit: Optional[str],
    f: FontConfig,
) -> tuple[ui.label, ui.label, ui.label, ui.label, ui.label]:
    """Build the minmax card layout and return (value_label, time_label, ago_label, min_label, max_label)."""
    with ui.card().classes("bg-white").style("min-width: 220px; flex: 1 1 220px"):
        ui.label(label_text).classes("text-grey-6 q-mb-xs").style(f"font-size: {f.label}px")
        with ui.row().classes("w-full items-center gap-0"):
            with ui.column().classes("items-center flex-1"):
                with ui.row().classes("items-baseline gap-1 justify-center"):
                    value_label = ui.label("—").classes("text-weight-bold text-grey-9").style(f"font-size: {f.value}px")
                    ui.label(unit or "").classes("text-weight-bold text-grey-5").style(f"font-size: {f.unit}px")
                time_label = ui.label("no data").classes("text-grey-4 q-mt-xs").style(f"font-size: {f.timestamp}px")
            ui.separator().props("vertical").classes("q-mx-sm")
            with ui.column().classes("items-center justify-around gap-2 flex-1"):
                with ui.column().classes("items-center gap-0"):
                    ui.label("24h ago").classes("text-grey-5").style(f"font-size: {f.label}px")
                    ago_label = ui.label("—").classes("text-grey-7 text-weight-medium").style(f"font-size: {f.timestamp}px")
                with ui.column().classes("items-center gap-0"):
                    ui.label("min").classes("text-grey-5").style(f"font-size: {f.label}px")
                    min_label = ui.label("—").classes("text-grey-7 text-weight-medium").style(f"font-size: {f.timestamp}px")
                with ui.column().classes("items-center gap-0"):
                    ui.label("max").classes("text-grey-5").style(f"font-size: {f.label}px")
                    max_label = ui.label("—").classes("text-grey-7 text-weight-medium").style(f"font-size: {f.timestamp}px")
    return value_label, time_label, ago_label, min_label, max_label


def update_label(
    label_map: LabelMap,
    broker_id: str,
    topic: str,
    slot_key: str,
    payload: str,
    received_at: datetime,
    now: Optional[datetime] = None,
) -> None:
    key = (broker_id, topic, slot_key)
    if key not in label_map:
        return

    value_label, time_label, suffix, stale_after, decoder, decimals = label_map[key]

    value_label.set_text(decode(payload, decoder, slot_key, decimals))
    time_label.set_text(received_at.strftime("%H:%M:%S"))

    # Staleness: grey out if no update within stale_after seconds
    if stale_after and now:
        stale = (now - received_at) > timedelta(seconds=stale_after)
        if stale:
            value_label.classes(add="text-grey-4", remove="text-grey-9")
            time_label.classes(add="text-negative", remove="text-grey-4")
        else:
            value_label.classes(add="text-grey-9", remove="text-grey-4")
            time_label.classes(add="text-grey-4", remove="text-negative")


def update_minmax_label(
    minmax_label_map: MinMaxLabelMap,
    history_store: HistoryStore,
    broker_id: str,
    topic: str,
    slot_key: str,
    payload: str,
    received_at: datetime,
    now: Optional[datetime] = None,
    skip_history: bool = False,
) -> None:
    key = (broker_id, topic, slot_key)
    if key not in minmax_label_map:
        return

    value_label, time_label, ago_label, min_label, max_label, suffix, stale_after, decoder, decimals = minmax_label_map[key]

    decoded = decode(payload, decoder, slot_key, decimals)
    value_label.set_text(decoded)
    time_label.set_text(received_at.strftime("%H:%M:%S"))

    if stale_after and now:
        stale = (now - received_at) > timedelta(seconds=stale_after)
        if stale:
            value_label.classes(add="text-grey-4", remove="text-grey-9")
            time_label.classes(add="text-negative", remove="text-grey-4")
        else:
            value_label.classes(add="text-grey-9", remove="text-grey-4")
            time_label.classes(add="text-grey-4", remove="text-negative")

    if not skip_history:
        history_record(history_store, broker_id, topic, slot_key, decode(payload, decoder, slot_key), received_at, now=now)

        _now = now or datetime.now()
        ago_str, min_str, max_str = history_get_stats(history_store, broker_id, topic, slot_key, _now, decimals)

        ago_label.set_text(ago_str)
        min_label.set_text(min_str)
        max_label.set_text(max_str)
