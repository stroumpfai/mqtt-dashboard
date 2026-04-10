from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Optional

from nicegui import ui

from config import AppConfig, FontConfig
from decoders import decode
from history import HistoryStore, record as history_record, get_stats as history_get_stats


@dataclass(slots=True)
class SlotEntry:
    value_label: ui.label
    time_label: ui.label
    suffix: str
    stale_after: Optional[int]
    decoder: str
    decimals: Optional[int]


@dataclass(slots=True)
class MinMaxEntry:
    value_label: ui.label
    time_label: ui.label
    ago_label: ui.label
    min_label: ui.label
    max_label: ui.label
    suffix: str
    stale_after: Optional[int]
    decoder: str
    decimals: Optional[int]


LabelMap = dict[tuple[str, str, str], SlotEntry]
MinMaxLabelMap = dict[tuple[str, str, str], MinMaxEntry]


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
                                            minmax_label_map[(broker.id, topic_cfg.topic, val.json_key)] = MinMaxEntry(
                                                *labels, suffix, val.stale_after, topic_cfg.decoder, val.decimals
                                            )
                                        else:
                                            value_label, time_label = _build_basic_card(val.label, val.unit, f)
                                            label_map[(broker.id, topic_cfg.topic, val.json_key)] = SlotEntry(
                                                value_label, time_label, suffix, val.stale_after, topic_cfg.decoder, val.decimals
                                            )
                                else:
                                    suffix = f" {topic_cfg.unit}" if topic_cfg.unit else ""
                                    if topic_cfg.card == "minmax":
                                        labels = _build_minmax_card(topic_cfg.label, topic_cfg.unit, f)
                                        minmax_label_map[(broker.id, topic_cfg.topic, "")] = MinMaxEntry(
                                            *labels, suffix, topic_cfg.stale_after, topic_cfg.decoder, topic_cfg.decimals
                                        )
                                    else:
                                        value_label, time_label = _build_basic_card(topic_cfg.label, topic_cfg.unit, f)
                                        label_map[(broker.id, topic_cfg.topic, "")] = SlotEntry(
                                            value_label, time_label, suffix, topic_cfg.stale_after, topic_cfg.decoder, topic_cfg.decimals
                                        )

    return label_map, minmax_label_map


def _build_basic_card(
    label_text: str,
    unit: Optional[str],
    f: FontConfig,
) -> tuple[ui.label, ui.label]:
    with ui.card().classes("bg-white items-center").style("min-width: 160px; flex: 1 1 160px"):
        ui.label(label_text).classes("text-grey-6 q-mb-xs").style(f"font-size: {f.label}px")
        with ui.row().classes("items-baseline gap-1 justify-center"):
            value_label = ui.label("—").classes("text-weight-bold text-grey-9").style(f"font-size: {f.value}px")
            ui.label(unit or "").classes("text-weight-bold text-grey-5").style(f"font-size: {f.unit}px")
        time_label = ui.label("no data").classes("text-grey-4 q-mt-xs").style(f"font-size: {f.timestamp}px")
    return value_label, time_label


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


def _apply_staleness(
    value_label: ui.label,
    time_label: ui.label,
    received_at: datetime,
    stale_after: Optional[int],
    now: Optional[datetime],
) -> None:
    if not stale_after or not now:
        return
    stale = (now - received_at) > timedelta(seconds=stale_after)
    if stale:
        value_label.classes(add="text-grey-4", remove="text-grey-9")
        time_label.classes(add="text-negative", remove="text-grey-4")
    else:
        value_label.classes(add="text-grey-9", remove="text-grey-4")
        time_label.classes(add="text-grey-4", remove="text-negative")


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

    entry = label_map[key]
    entry.value_label.set_text(decode(payload, entry.decoder, slot_key, entry.decimals))
    entry.time_label.set_text(received_at.strftime("%H:%M:%S"))
    _apply_staleness(entry.value_label, entry.time_label, received_at, entry.stale_after, now)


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

    entry = minmax_label_map[key]

    raw_decoded = decode(payload, entry.decoder, slot_key)
    displayed = decode(payload, entry.decoder, slot_key, entry.decimals) if entry.decimals is not None else raw_decoded
    entry.value_label.set_text(displayed)
    entry.time_label.set_text(received_at.strftime("%H:%M:%S"))
    _apply_staleness(entry.value_label, entry.time_label, received_at, entry.stale_after, now)

    if not skip_history:
        history_record(history_store, broker_id, topic, slot_key, raw_decoded, received_at, now=now)

        _now = now or datetime.now()
        ago_str, min_str, max_str = history_get_stats(history_store, broker_id, topic, slot_key, _now, entry.decimals)

        entry.ago_label.set_text(ago_str)
        entry.min_label.set_text(min_str)
        entry.max_label.set_text(max_str)
