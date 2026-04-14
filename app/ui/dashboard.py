from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta

from nicegui import ui

from config import AppConfig, FontConfig
from influx import InfluxWriter

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class SlotEntry:
    value_label: ui.label
    time_label: ui.label
    stale_after: int | None
    decimals: int | None


@dataclass(slots=True)
class MinMaxEntry:
    value_label: ui.label
    time_label: ui.label
    ago_label: ui.label
    min_label: ui.label
    max_label: ui.label
    stale_after: int | None
    decimals: int | None


@dataclass(slots=True)
class SparklineEntry:
    value_label: ui.label
    time_label: ui.label
    ago_label: ui.label
    min_label: ui.label
    max_label: ui.label
    chart: ui.echart
    stale_after: int | None
    decimals: int | None


LabelMap = dict[tuple[str, str, str], SlotEntry]
MinMaxLabelMap = dict[tuple[str, str, str], MinMaxEntry]
SparklineLabelMap = dict[tuple[str, str, str], SparklineEntry]


def _format(value: float, decimals: int | None) -> str:
    if decimals is None:
        return str(int(value)) if value == int(value) else str(value)
    return f"{value:.{decimals}f}"


def _apply_staleness(
    value_label: ui.label,
    time_label: ui.label,
    received_at: datetime,
    stale_after: int | None,
    now: datetime | None,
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


async def update_label(
    label_map: LabelMap,
    writer: InfluxWriter,
    broker_id: str,
    topic: str,
    slot_key: str,
    now: datetime | None = None,
) -> None:
    key = (broker_id, topic, slot_key)
    if key not in label_map:
        return
    entry = label_map[key]
    result = await writer.query_last(broker_id, topic, slot_key)
    logger.debug("update_label %s result=%s", key, result)
    if result is None:
        return
    value, received_at = result
    text = _format(value, entry.decimals)
    entry.value_label.set_text(text)
    entry.time_label.set_text(received_at.astimezone().strftime("%H:%M:%S"))
    logger.debug("update_label %s set_text=%r", key, text)
    _apply_staleness(entry.value_label, entry.time_label, received_at, entry.stale_after, now)


async def update_minmax_label(
    minmax_label_map: MinMaxLabelMap,
    writer: InfluxWriter,
    broker_id: str,
    topic: str,
    slot_key: str,
    now: datetime | None = None,
) -> None:
    key = (broker_id, topic, slot_key)
    if key not in minmax_label_map:
        return
    entry = minmax_label_map[key]
    result = await writer.query_last(broker_id, topic, slot_key)
    logger.debug("update_minmax_label %s result=%s", key, result)
    if result is None:
        return
    value, received_at = result
    entry.value_label.set_text(_format(value, entry.decimals))
    entry.time_label.set_text(received_at.astimezone().strftime("%H:%M:%S"))
    _apply_staleness(entry.value_label, entry.time_label, received_at, entry.stale_after, now)

    min_val, max_val, ago_val = await writer.query_minmax(broker_id, topic, slot_key)
    logger.debug("update_minmax_label %s minmax=(%s, %s, %s)", key, min_val, max_val, ago_val)
    entry.ago_label.set_text(_format(ago_val, entry.decimals) if ago_val is not None else "—")
    entry.min_label.set_text(_format(min_val, entry.decimals) if min_val is not None else "—")
    entry.max_label.set_text(_format(max_val, entry.decimals) if max_val is not None else "—")


async def update_sparkline_label(
    sparkline_map: SparklineLabelMap,
    writer: InfluxWriter,
    broker_id: str,
    topic: str,
    slot_key: str,
    now: datetime | None = None,
) -> None:
    key = (broker_id, topic, slot_key)
    if key not in sparkline_map:
        return
    entry = sparkline_map[key]
    result = await writer.query_last(broker_id, topic, slot_key)
    if result is None:
        return
    value, received_at = result
    entry.value_label.set_text(_format(value, entry.decimals))
    entry.time_label.set_text(received_at.astimezone().strftime("%H:%M:%S"))
    _apply_staleness(entry.value_label, entry.time_label, received_at, entry.stale_after, now)

    min_val, max_val, ago_val = await writer.query_minmax(broker_id, topic, slot_key)
    entry.ago_label.set_text(_format(ago_val, entry.decimals) if ago_val is not None else "—")
    entry.min_label.set_text(_format(min_val, entry.decimals) if min_val is not None else "—")
    entry.max_label.set_text(_format(max_val, entry.decimals) if max_val is not None else "—")

    points = await writer.query_sparkline(broker_id, topic, slot_key)
    entry.chart.options["series"][0]["data"] = [
        [int(ts.timestamp() * 1000), v] for ts, v in points
    ]
    entry.chart.update()


def slots_for_topic(
    label_map: LabelMap | MinMaxLabelMap | SparklineLabelMap,
    broker_id: str,
    topic: str,
) -> list[str]:
    return [slot_key for (bid, t, slot_key) in label_map if bid == broker_id and t == topic]


def build_dashboard(config: AppConfig) -> tuple[LabelMap, MinMaxLabelMap, SparklineLabelMap]:
    label_map: LabelMap = {}
    minmax_label_map: MinMaxLabelMap = {}
    sparkline_map: SparklineLabelMap = {}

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
                                        key = (broker.id, topic_cfg.topic, val.json_key)
                                        label_text = val.label
                                        unit = val.unit
                                        stale_after = val.stale_after
                                        decimals = val.decimals
                                        for card_type in val.card:
                                            if card_type == "basic":
                                                value_label, time_label = _build_basic_card(label_text, unit, f)
                                                label_map[key] = SlotEntry(value_label, time_label, stale_after, decimals)
                                            elif card_type == "minmax":
                                                labels = _build_minmax_card(label_text, unit, f)
                                                minmax_label_map[key] = MinMaxEntry(*labels, stale_after, decimals)
                                            elif card_type == "sparkline":
                                                labels = _build_sparkline_card(label_text, unit, f)
                                                sparkline_map[key] = SparklineEntry(*labels, stale_after, decimals)
                                else:
                                    key = (broker.id, topic_cfg.topic, "plain")
                                    label_text = topic_cfg.label
                                    unit = topic_cfg.unit
                                    stale_after = topic_cfg.stale_after
                                    decimals = topic_cfg.decimals
                                    for card_type in topic_cfg.card:
                                        if card_type == "basic":
                                            value_label, time_label = _build_basic_card(label_text, unit, f)
                                            label_map[key] = SlotEntry(value_label, time_label, stale_after, decimals)
                                        elif card_type == "minmax":
                                            labels = _build_minmax_card(label_text, unit, f)
                                            minmax_label_map[key] = MinMaxEntry(*labels, stale_after, decimals)
                                        elif card_type == "sparkline":
                                            labels = _build_sparkline_card(label_text, unit, f)
                                            sparkline_map[key] = SparklineEntry(*labels, stale_after, decimals)

    return label_map, minmax_label_map, sparkline_map


def _build_basic_card(
    label_text: str,
    unit: str | None,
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
    unit: str | None,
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


def _build_sparkline_card(
    label_text: str,
    unit: str | None,
    f: FontConfig,
) -> tuple[ui.label, ui.label, ui.label, ui.label, ui.label, ui.echart]:
    with ui.card().classes("bg-white").style("min-width: 280px; flex: 1 1 280px"):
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
        chart = ui.echart({
            "xAxis": {"type": "time", "show": False},
            "yAxis": {"type": "value", "show": False},
            "series": [{"type": "line", "data": [], "smooth": True, "symbol": "none"}],
            "grid": {"left": 4, "right": 4, "top": 4, "bottom": 4},
        }).classes("w-full").style("height: 80px")
    return value_label, time_label, ago_label, min_label, max_label, chart
