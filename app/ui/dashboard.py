from __future__ import annotations

from datetime import datetime, timedelta
from typing import Optional

from nicegui import ui

from config import AppConfig
from decoders import decode

# label_map[(broker_id, topic, slot_key)] = (value_label, time_label, suffix, stale_after, decoder, decimals)
# slot_key is "" for plain topics, or the dot-notation json_key for JSON value entries.
LabelMap = dict[tuple[str, str, str], tuple[ui.label, ui.label, str, Optional[int], str, Optional[int]]]


def build_dashboard(config: AppConfig) -> LabelMap:
    label_map: LabelMap = {}

    ui.query("body").style("background-color: #f5f5f5")

    f = config.fonts

    with ui.column().classes("w-full q-pa-md gap-0"):
        ui.label("MQTT Dashboard").classes("text-weight-medium q-mb-md").style(f"font-size: {f.title}px")

        with ui.tabs().classes("w-full bg-white rounded shadow-1") as tabs:
            broker_tabs = {b.id: ui.tab(b.name) for b in config.brokers}

        with ui.tab_panels(tabs, value=broker_tabs[config.brokers[0].id] if config.brokers else None).classes("w-full bg-transparent q-mt-md"):
            for broker in config.brokers:
                with ui.tab_panel(broker_tabs[broker.id]).classes("q-pa-none"):
                    for area in broker.areas:
                        ui.label(area.name).classes("text-weight-medium text-grey-7 q-mb-sm q-mt-md").style(f"font-size: {f.area}px")
                        with ui.element("div").classes("flex flex-wrap gap-4 w-full"):
                            for topic_cfg in area.topics:
                                if topic_cfg.decoder == "json" and topic_cfg.values:
                                    for val in topic_cfg.values:
                                        suffix = f" {val.unit}" if val.unit else ""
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
                                    with ui.card().classes("bg-white items-center").style("min-width: 160px; flex: 1 1 160px"):
                                        ui.label(topic_cfg.label).classes("text-grey-6 q-mb-xs").style(f"font-size: {f.label}px")
                                        with ui.row().classes("items-baseline gap-1 justify-center"):
                                            value_label = ui.label("—").classes("text-weight-bold text-grey-9").style(f"font-size: {f.value}px")
                                            ui.label(topic_cfg.unit or "").classes("text-weight-bold text-grey-5").style(f"font-size: {f.unit}px")
                                        time_label = ui.label("no data").classes("text-grey-4 q-mt-xs").style(f"font-size: {f.timestamp}px")
                                    label_map[(broker.id, topic_cfg.topic, "")] = (
                                        value_label, time_label, suffix, topic_cfg.stale_after, topic_cfg.decoder, topic_cfg.decimals
                                    )

    return label_map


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
