from __future__ import annotations

import json
import math
from datetime import date, datetime, timedelta

from nicegui import ui

from config import FontConfig
from store import DayStats, Store
from ui.dashboard import (
    CHART_AXIS_LABEL, CHART_COLOR, CHART_SPLIT_LINE, CHART_Y_MAX, CHART_Y_MIN, CHART_ZERO_LINE,
    HistoryTarget, _format,
)

RANGES = {"1 month": 30, "3 months": 91, "6 months": 182, "12 months": 365}
DEFAULT_RANGE = "1 month"

DAY_FORMAT = "%d.%m.%y"  # how a day is written on the chart and in the date field
_DAY_MASK = "DD.MM.YY"   # the same format for the Quasar date picker
_Y_STEP = 10  # the y-axis grows in steps of this size when values do not fit

# Indexes of the chart series.
_LINE, _BAND_BASE, _BAND, _LONE = 0, 1, 2, 3

AVERAGE = "avg"
HOUR_STEP = 4  # the line can show the value at every 4th hour of the day
_LINE_MODES: dict[str | int, str] = {AVERAGE: "Daily average"} | {
    h: f"{h:02d}:00" for h in range(0, 24, HOUR_STEP)
}


def value_around_hour(days: dict[date, DayStats], day: date, hour: int) -> float | None:
    """Return the mean of the hour before and the hour after `hour` on `day`.

    For 08:00 that is 07:00 to 09:00. For 00:00 the hour before is the last
    hour of the previous day. It is the mean of the two hourly means; if only
    one of the two hours has data, that one is used.
    """
    if hour == 0:
        before = days.get(day - timedelta(days=1))
        before_hour = 23
    else:
        before = days.get(day)
        before_hour = hour - 1
    after = days.get(day)
    means = [
        stats.hours[h]
        for stats, h in ((before, before_hour), (after, hour))
        if stats is not None and h in stats.hours
    ]
    return sum(means) / len(means) if means else None


def build_chart_data(
    days: dict[date, DayStats],
    first_day: date,
    last_day: date,
    mode: str | int,
) -> tuple[list[str], list[float | None], list[float | None], list[float | None]]:
    """Return (dates, min, max, line) with one entry per day, None where no data.

    Dates are written as dd.mm.yy. mode is AVERAGE for the daily average, or a
    local hour (0-23) for the mean of the hour before and the hour after it;
    for hour 0, days should also hold the day before first_day.
    """
    dates: list[str] = []
    mins: list[float | None] = []
    maxs: list[float | None] = []
    line: list[float | None] = []
    day = first_day
    while day <= last_day:
        stats = days.get(day)
        dates.append(day.strftime(DAY_FORMAT))
        mins.append(stats.min if stats else None)
        maxs.append(stats.max if stats else None)
        if stats is None:
            line.append(None)
        elif mode == AVERAGE:
            line.append(stats.avg)
        else:
            line.append(value_around_hour(days, day, mode))
        day += timedelta(days=1)
    return dates, mins, maxs, line


def y_axis_range(*series: list[float | None]) -> tuple[int, int]:
    """Return the (min, max) of the y-axis.

    It is the range of the sparkline card, so both charts read the same way.
    Values outside that range would not be drawn, so the axis is then widened
    in steps of 10 until they fit.
    """
    values = [v for data in series for v in data if v is not None]
    if not values:
        return CHART_Y_MIN, CHART_Y_MAX
    low = min(CHART_Y_MIN, math.floor(min(values) / _Y_STEP) * _Y_STEP)
    high = max(CHART_Y_MAX, math.ceil(max(values) / _Y_STEP) * _Y_STEP)
    return low, high


def _parse_day(text: str | None) -> date | None:
    """Return the day written as dd.mm.yy, or None if it is not one."""
    try:
        return datetime.strptime(text or "", DAY_FORMAT).date()
    except (TypeError, ValueError):
        return None


def _rounded(values: list[float | None], decimals: int | None) -> list[float | None]:
    digits = 2 if decimals is None else decimals
    return [None if v is None else round(v, digits) for v in values]


def band_data(mins: list[float | None], maxs: list[float | None]) -> list[dict | None]:
    """Return the data of the min-max band.

    The band is stacked on the (invisible) min line, so its value is the
    height max - min. The real max rides along for the tooltip.
    """
    return [
        None if low is None or high is None else {"value": high - low, "max": high}
        for low, high in zip(mins, maxs)
    ]


def lone_points(line: list[float | None]) -> list[float | None]:
    """Return only the values that have no neighbour on either side.

    A line needs two points, so a day between two gaps would not be drawn.
    These values are drawn as dots instead.
    """
    padded = [None, *line, None]
    return [
        value if padded[i] is None and padded[i + 2] is None else None
        for i, value in enumerate(line)
    ]


def replacement_marks(replaced_on: list[date], first_day: date, last_day: date) -> list[dict]:
    """Return the chart marks for the days a sensor was replaced: thin vertical lines."""
    return [
        {"xAxis": day.strftime(DAY_FORMAT), "lineStyle": {"color": "#999", "type": "dashed", "width": 1}}
        for day in replaced_on if first_day <= day <= last_day
    ]


def day_mark(day: date | None, first_day: date, last_day: date) -> list[dict]:
    """Return the chart mark for the chosen day: a solid vertical line in the
    chart colour. Empty when no day is chosen or it is outside the chart."""
    if day is None or not first_day <= day <= last_day:
        return []
    return [{"xAxis": day.strftime(DAY_FORMAT), "lineStyle": {"color": CHART_COLOR, "type": "solid", "width": 1}}]


def tooltip_formatter(unit: str | None, decimals: int | None) -> str:
    """Return the JavaScript tooltip formatter: the day, then max, line and min."""
    number = "String(v)" if decimals is None else f"v.toFixed({decimals})"
    suffix = json.dumps(f" {unit}" if unit else "")
    return f"""(params) => {{
        const at = (i) => params.find((p) => p.seriesIndex === i) || {{}};
        const fmt = (v) => (typeof v === 'number' ? {number} + {suffix} : '—');
        const row = (name, v) =>
            `<div style="display:flex;justify-content:space-between;gap:16px">` +
            `<span style="color:#999">${{name}}</span><b>${{fmt(v)}}</b></div>`;
        const line = at({_LINE}), low = at({_BAND_BASE}), band = at({_BAND});
        return `<div style="color:#999;font-size:11px">${{params[0].name}}</div>` +
            row('max', band.data ? band.data.max : null) +
            row(line.seriesName, line.value) +
            row('min', low.value);
    }}"""


class HistoryDialog:
    """Look-back view of one series: daily min-max band and a line over 1-12
    months, plus the figures of a single chosen day. One instance per browser client."""

    def __init__(self, store: Store, fonts: FontConfig) -> None:
        self._store = store
        self._fonts = fonts
        self._target: HistoryTarget | None = None
        self._day: date | None = None  # the day marked on the chart, with its figures below

        with ui.dialog() as self._dialog, ui.card().style("width: 900px; max-width: 95vw"):
            with ui.row().classes("w-full items-center justify-between no-wrap"):
                with ui.row().classes("items-baseline gap-2").style(f"font-size: {fonts.area}px"):
                    self._area = ui.label().classes("text-weight-medium text-grey-8")
                    self._title = ui.label().classes("text-weight-medium text-grey-6")
                    self._unit = ui.label().classes("text-weight-medium text-grey-5")
                ui.button(icon="close", on_click=self._dialog.close).props("flat round dense color=grey-7")

            with ui.row().classes("w-full items-center gap-4"):
                # Wrap on a narrow screen; a toggle would otherwise be cut off.
                wrap = "flex-wrap: wrap; max-width: 100%"
                self._range = ui.toggle(list(RANGES), value=DEFAULT_RANGE, on_change=self._refresh_chart).style(wrap)
                self._mode = ui.toggle(_LINE_MODES, value=AVERAGE, on_change=self._refresh_chart).style(wrap)

            # Series order must match _LINE, _BAND_BASE, _BAND, _LONE.
            self._chart = ui.echart({
                "animation": False,
                "tooltip": {
                    "trigger": "axis",
                    "axisPointer": {"lineStyle": {"color": "#bbb"}},
                },
                "grid": {"left": 36, "right": 8, "top": 8, "bottom": 18},
                "xAxis": {
                    "type": "category",
                    "data": [],
                    "boundaryGap": False,
                    "axisLabel": CHART_AXIS_LABEL,
                    "axisLine": {"show": False},
                    "axisTick": {"show": False},
                    "splitLine": CHART_SPLIT_LINE,
                },
                "yAxis": {
                    "type": "value",
                    "min": CHART_Y_MIN,
                    "max": CHART_Y_MAX,
                    "axisLabel": CHART_AXIS_LABEL,
                    "splitLine": CHART_SPLIT_LINE,
                },
                "series": [
                    {
                        "name": "Average",
                        "type": "line",
                        "data": [],
                        "smooth": True,
                        "connectNulls": False,
                        # No point symbols, as on the sparkline card. The point
                        # under the pointer is still drawn, and can be clicked.
                        "showSymbol": False,
                        "symbol": "circle",
                        "symbolSize": 8,
                        "z": 3,
                        "lineStyle": {"color": CHART_COLOR, "width": 2},
                        "itemStyle": {"color": CHART_COLOR},
                        "markLine": CHART_ZERO_LINE,
                    },
                    self._band_series({}),
                    self._band_series({"color": CHART_COLOR, "opacity": 0.2}),
                    {
                        "type": "scatter",
                        "data": [],
                        "symbolSize": 4,
                        "z": 3,
                        "itemStyle": {"color": CHART_COLOR, "opacity": 0.5},
                    },
                ],
            }, on_point_click=lambda e: self._set_day(_parse_day(e.name))).classes("w-full").style("height: 320px")
            self._empty = ui.label("No history recorded yet for this value.").classes("text-grey-6")

            # The chosen day: its own panel, so it does not read as a control of the chart.
            with ui.row().classes("w-full items-center gap-6 bg-grey-2 rounded-borders q-pa-sm"):
                with ui.row().classes("items-center gap-0 no-wrap"):
                    step = "flat round dense color=grey-7"
                    ui.button(icon="chevron_left", on_click=lambda: self._step_day(-1)).props(step)
                    with ui.button(icon="event").props("flat dense no-caps color=grey-8") as self._day_button:
                        with ui.menu() as menu:
                            self._picker = ui.date(mask=_DAY_MASK, on_change=self._on_pick) \
                                .props("first-day-of-week=1")
                            self._picker.on_value_change(menu.close)
                    self._next = ui.button(icon="chevron_right", on_click=lambda: self._step_day(1)).props(step)
                with ui.row().classes("items-center gap-6") as self._day_figures:
                    self._day_min = self._figure("min")
                    self._day_max = self._figure("max")
                    self._day_avg = self._figure("average")
                self._day_empty = ui.label("No data for this day").classes("text-grey-6") \
                    .style(f"font-size: {fonts.label}px")

    @staticmethod
    def _band_series(area_style: dict) -> dict:
        """One of the two stacked series that draw the min-max band: an
        invisible line at min, and on top of it the filled height up to max."""
        series = {
            "type": "line",
            "data": [],
            "stack": "band",
            "stackStrategy": "all",  # also stack when min is negative
            "smooth": True,
            "connectNulls": False,
            "symbol": "none",
            "silent": True,
            "lineStyle": {"opacity": 0},
        }
        if area_style:
            series["areaStyle"] = area_style
        return series

    def _figure(self, name: str) -> ui.label:
        """A name over a value, as on the minmax card. Returns the value label."""
        f = self._fonts
        with ui.column().classes("items-center gap-0"):
            ui.label(name).classes("text-grey-5").style(f"font-size: {f.label}px")
            return ui.label("—").classes("text-grey-7 text-weight-medium").style(f"font-size: {f.timestamp}px")

    def open(self, target: HistoryTarget) -> None:
        self._target = target
        self._area.set_text(target.area)
        self._title.set_text(target.label)
        self._unit.set_text(target.unit or "")
        self._set_day(date.today() - timedelta(days=1))
        self._dialog.open()

    def _set_day(self, day: date | None) -> None:
        """Choose the day that is marked on the chart and detailed below it."""
        if day is None:
            return
        self._day = min(day, date.today())
        text = self._day.strftime(DAY_FORMAT)
        self._day_button.set_text(text)
        self._picker.set_value(text)
        self._next.set_enabled(self._day < date.today())
        self._refresh_chart()
        self._refresh_day()

    def _step_day(self, days: int) -> None:
        if self._day is not None:
            self._set_day(self._day + timedelta(days=days))

    def _on_pick(self, e) -> None:
        day = _parse_day(e.value)
        if day != self._day:  # also called when _set_day updates the picker
            self._set_day(day)

    def _refresh_chart(self) -> None:
        if self._target is None:
            return
        last_day = date.today()
        first_day = last_day - timedelta(days=RANGES[self._range.value] - 1)
        # One day more: the value at 00:00 includes the last hour of the day before.
        days = self._store.daily_stats(*self._target.key, first_day - timedelta(days=1), last_day)
        mode = self._mode.value
        dates, mins, maxs, line = build_chart_data(days, first_day, last_day, mode)
        has_data = any(day >= first_day for day in days)

        decimals = self._target.decimals
        mins, maxs, line = (_rounded(values, decimals) for values in (mins, maxs, line))
        options = self._chart.options
        options["tooltip"][":formatter"] = tooltip_formatter(self._target.unit, decimals)
        options["xAxis"]["data"] = dates
        options["yAxis"]["min"], options["yAxis"]["max"] = y_axis_range(mins, maxs, line)
        series = options["series"]
        series[_LINE]["data"] = line
        series[_LINE]["name"] = "average" if mode == AVERAGE else f"at {mode:02d}:00"
        marks = replacement_marks(self._store.replacement_days(*self._target.key), first_day, last_day)
        marks += day_mark(self._day, first_day, last_day)
        series[_LINE]["markLine"] = {**CHART_ZERO_LINE, "data": [*CHART_ZERO_LINE["data"], *marks]}
        series[_BAND_BASE]["data"] = mins
        series[_BAND]["data"] = band_data(mins, maxs)
        series[_LONE]["data"] = lone_points(line)
        self._chart.update()
        self._chart.set_visibility(has_data)
        self._empty.set_visibility(not has_data)

    def _refresh_day(self) -> None:
        if self._target is None or self._day is None:
            return
        stats = self._store.daily_stats(*self._target.key, self._day, self._day).get(self._day)
        self._day_figures.set_visibility(stats is not None)
        self._day_empty.set_visibility(stats is None)
        if stats is None:
            return
        decimals = self._target.decimals
        unit = f" {self._target.unit}" if self._target.unit else ""
        for label, value in ((self._day_min, stats.min), (self._day_max, stats.max), (self._day_avg, stats.avg)):
            label.set_text(f"{_format(round(value, 2), decimals)}{unit}")
