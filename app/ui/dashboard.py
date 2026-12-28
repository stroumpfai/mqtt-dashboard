from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

from nicegui import ui

from config import AppConfig, FontConfig, TabConfig
from store import SeriesKey, Store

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
    chart: ui.echart
    stale_after: int | None
    decimals: int | None


@dataclass(slots=True)
class HistoryTarget:
    """What a card shows — passed to the look-back view when a card is clicked."""
    key: SeriesKey
    area: str  # name of the area the card is in, e.g. the sensor or the room
    label: str
    unit: str | None
    decimals: int | None


LabelMap = dict[SeriesKey, SlotEntry]
MinMaxLabelMap = dict[SeriesKey, MinMaxEntry]
SparklineLabelMap = dict[SeriesKey, SparklineEntry]


def _format(value: float | str, decimals: int | None) -> str:
    if isinstance(value, str):
        return value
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


def update_label(
    label_map: LabelMap,
    store: Store,
    broker_id: str,
    topic: str,
    slot_key: str,
    now: datetime | None = None,
) -> None:
    key = (broker_id, topic, slot_key)
    if key not in label_map:
        return
    entry = label_map[key]
    result = store.query_last(broker_id, topic, slot_key)
    logger.debug("update_label %s result=%s", key, result)
    if result is None:
        return
    value, received_at = result
    text = _format(value, entry.decimals)
    entry.value_label.set_text(text)
    entry.time_label.set_text(received_at.astimezone().strftime("%H:%M:%S"))
    logger.debug("update_label %s set_text=%r", key, text)
    _apply_staleness(entry.value_label, entry.time_label, received_at, entry.stale_after, now)


def update_minmax_label(
    minmax_label_map: MinMaxLabelMap,
    store: Store,
    broker_id: str,
    topic: str,
    slot_key: str,
    now: datetime | None = None,
) -> None:
    key = (broker_id, topic, slot_key)
    if key not in minmax_label_map:
        return
    entry = minmax_label_map[key]
    result = store.query_last(broker_id, topic, slot_key)
    min_val, max_val, ago_val = store.query_minmax(broker_id, topic, slot_key, now)
    logger.debug("update_minmax_label %s result=%s minmax=(%s, %s, %s)", key, result, min_val, max_val, ago_val)
    if result is None:
        return
    value, received_at = result
    entry.value_label.set_text(_format(value, entry.decimals))
    entry.time_label.set_text(received_at.astimezone().strftime("%H:%M:%S"))
    _apply_staleness(entry.value_label, entry.time_label, received_at, entry.stale_after, now)
    entry.ago_label.set_text(_format(ago_val, entry.decimals) if ago_val is not None else "—")
    entry.min_label.set_text(_format(min_val, entry.decimals) if min_val is not None else "—")
    entry.max_label.set_text(_format(max_val, entry.decimals) if max_val is not None else "—")


def refresh_staleness(
    label_map: LabelMap,
    minmax_label_map: MinMaxLabelMap,
    store: Store,
    now: datetime,
) -> None:
    """Re-evaluate staleness of every value card.

    Called periodically, so a sensor that goes silent turns grey even though
    no message arrives to trigger an update. The value is set again too: the
    mean of a series changes when one of its sensors goes silent.
    """
    for entries in (label_map, minmax_label_map):
        for key, entry in entries.items():
            result = store.query_last(*key)
            if result is not None:
                entry.value_label.set_text(_format(result[0], entry.decimals))
                _apply_staleness(entry.value_label, entry.time_label, result[1], entry.stale_after, now)


_SPARKLINE_GAP_MS = 3600 * 1000  # gaps wider than 1 h break the line

# Y-axis range of the sparkline card; the look-back chart starts from the same one.
CHART_Y_MIN = -10
CHART_Y_MAX = 30

# Chart styling shared by the sparkline card and the look-back chart.
CHART_COLOR = "#5070dd"  # first colour of the ECharts 6 palette
CHART_AXIS_LABEL = {"fontSize": 9, "color": "#bbb"}
CHART_SPLIT_LINE = {"show": True, "lineStyle": {"color": "#eee"}}
CHART_ZERO_LINE = {
    "silent": True,
    "symbol": "none",
    "data": [{"yAxis": 0}],
    "lineStyle": {"color": "#aaa", "type": "solid", "width": 1},
    "label": {"show": False},
}


def _build_sparkline_data(
    points: list[tuple[datetime, float]],
) -> list[list]:
    data: list[list] = []
    prev_ms: int | None = None
    for ts, v in points:
        ms = int(ts.timestamp() * 1000)
        if prev_ms is not None and ms - prev_ms > _SPARKLINE_GAP_MS:
            data.append([prev_ms + 1, None])
        data.append([ms, v])
        prev_ms = ms
    return data


def update_sparkline_label(
    sparkline_map: SparklineLabelMap,
    store: Store,
    broker_id: str,
    topic: str,
    slot_key: str,
    now: datetime | None = None,
) -> None:
    key = (broker_id, topic, slot_key)
    if key not in sparkline_map:
        return
    entry = sparkline_map[key]
    today_midnight = datetime.now().astimezone().replace(hour=0, minute=0, second=0, microsecond=0)
    x_min = today_midnight - timedelta(days=2)
    x_max = today_midnight + timedelta(days=1)
    points = store.query_sparkline(broker_id, topic, slot_key, x_min)
    entry.chart.options["series"][0]["data"] = _build_sparkline_data(points)
    entry.chart.options["xAxis"]["min"] = int(x_min.timestamp() * 1000)
    entry.chart.options["xAxis"]["max"] = int(x_max.timestamp() * 1000)

    entry.chart.update()


def slots_for_topic(
    label_map: LabelMap | MinMaxLabelMap | SparklineLabelMap,
    broker_id: str,
    topic: str,
) -> list[str]:
    return [slot_key for (bid, t, slot_key) in label_map if bid == broker_id and t == topic]


def build_dashboard(
    config: AppConfig,
    on_history: Callable[[HistoryTarget], None] | None = None,
) -> tuple[LabelMap, MinMaxLabelMap, SparklineLabelMap]:
    """Build the page. Clicking a card calls on_history with what the card shows."""
    label_map: LabelMap = {}
    minmax_label_map: MinMaxLabelMap = {}
    sparkline_map: SparklineLabelMap = {}

    ui.query("body").style("background-color: #f5f5f5")

    f = config.fonts

    with ui.column().classes("w-full q-pa-md gap-0"):
        ui.label(config.title).classes("text-weight-medium q-mb-md").style(f"font-size: {f.title}px")

        with ui.tabs().classes("w-full bg-white rounded shadow-1") as tabs:
            tab_widgets = [ui.tab(tab.name) for tab in config.tabs]

        with ui.tab_panels(tabs, value=tab_widgets[0] if tab_widgets else None).classes("w-full bg-transparent q-mt-md"):
            for tab_cfg, tab_widget in zip(config.tabs, tab_widgets):
                # Inline style: NiceGUI 3+ puts Quasar classes in a CSS layer, so
                # q-pa-none loses to NiceGUI's own .nicegui-tab-panel padding.
                with ui.tab_panel(tab_widget).style("padding: 0"):
                    for area in tab_cfg.areas:
                        ui.label(area.name).classes("text-weight-medium text-grey-8 q-mb-none q-mt-md").style(f"font-size: {f.area}px")
                        with ui.element("div").classes("flex flex-wrap gap-4 w-full"):
                            for topic_cfg in area.topics:
                                # A JSON topic shows one slot per value, a plain topic a single slot.
                                slots = topic_cfg.values if topic_cfg.decoder == "json" else [topic_cfg]
                                for slot in slots:
                                    json_key = slot.json_key if topic_cfg.decoder == "json" else "plain"
                                    key = (topic_cfg.broker_id, topic_cfg.topic, json_key)
                                    on_click = None
                                    if on_history is not None:
                                        target = HistoryTarget(key, area.name, slot.label, slot.unit, slot.decimals)
                                        on_click = lambda target=target: on_history(target)
                                    for card_type in slot.card:
                                        if card_type == "basic":
                                            value_label, time_label = _build_basic_card(slot.label, slot.unit, f, on_click)
                                            label_map[key] = SlotEntry(value_label, time_label, slot.stale_after, slot.decimals)
                                        elif card_type == "minmax":
                                            labels = _build_minmax_card(slot.label, slot.unit, f, on_click)
                                            minmax_label_map[key] = MinMaxEntry(*labels, slot.stale_after, slot.decimals)
                                        elif card_type == "sparkline":
                                            chart = _build_sparkline_card(slot.label, slot.unit, f, on_click)
                                            sparkline_map[key] = SparklineEntry(chart, slot.stale_after, slot.decimals)

    return label_map, minmax_label_map, sparkline_map


def _make_clickable(card: ui.card, on_click: Callable[[], None] | None) -> None:
    if on_click is not None:
        card.classes("cursor-pointer").on("click", on_click)


def _build_basic_card(
    label_text: str,
    unit: str | None,
    f: FontConfig,
    on_click: Callable[[], None] | None = None,
) -> tuple[ui.label, ui.label]:
    with ui.card().classes("bg-white items-center").style("min-width: 160px; flex: 1 1 160px") as card:
        _make_clickable(card, on_click)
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
    on_click: Callable[[], None] | None = None,
) -> tuple[ui.label, ui.label, ui.label, ui.label, ui.label]:
    """Build the minmax card layout and return (value_label, time_label, ago_label, min_label, max_label)."""
    with ui.card().classes("bg-white").style("min-width: 220px; flex: 1 1 220px") as card:
        _make_clickable(card, on_click)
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
    on_click: Callable[[], None] | None = None,
) -> ui.echart:
    with ui.card().classes("bg-white").style("min-width: 320px; flex: 1 1 320px") as card:
        _make_clickable(card, on_click)
        ui.label(label_text).classes("text-grey-6 q-mb-xs").style(f"font-size: {f.label}px")
        chart = ui.echart({
            "animation": False,
            "xAxis": {
                "type": "time",
                "show": True,
                "minInterval": 86400000,
                "maxInterval": 86400000,
                "axisLabel": {"formatter": "{dd}.{MM}", **CHART_AXIS_LABEL},
                "axisLine": {"show": False},
                "axisTick": {"show": False},
                "splitLine": CHART_SPLIT_LINE,
            },
            "yAxis": {
                "type": "value",
                "show": True,
                "min": CHART_Y_MIN,
                "max": CHART_Y_MAX,
                "axisLabel": {"show": True, **CHART_AXIS_LABEL},
                "splitLine": CHART_SPLIT_LINE,
            },
            "series": [{
                "type": "line",
                "data": [],
                "smooth": True,
                "symbol": "none",
                "connectNulls": False,
                "lineStyle": {"color": CHART_COLOR},
                "itemStyle": {"color": CHART_COLOR},
                "areaStyle": {"color": CHART_COLOR, "opacity": 0.3},
                "markLine": CHART_ZERO_LINE,
            }],
            "grid": {"left": 36, "right": 8, "top": 4, "bottom": 18},
        }).classes("w-full").style("height: 120px")
    return chart
