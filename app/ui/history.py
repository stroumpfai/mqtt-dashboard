from __future__ import annotations

from datetime import date, timedelta

from nicegui import ui

from store import DayStats, Store
from ui.dashboard import HistoryTarget, _format

RANGES = {"1 month": 30, "3 months": 91, "6 months": 182, "12 months": 365}
DEFAULT_RANGE = "1 month"

AVERAGE = "avg"
_LINE_MODES: dict[str | int, str] = {AVERAGE: "Daily average"} | {
    h: f"Value at {h:02d}:00" for h in range(24)
}


def build_chart_data(
    days: dict[date, DayStats],
    first_day: date,
    last_day: date,
    mode: str | int,
) -> tuple[list[str], list[float | None], list[float | None], list[float | None]]:
    """Return (dates, min, max, line) with one entry per day, None where no data.

    mode is AVERAGE for the daily average, or a local hour (0-23) for the
    mean of the values received during that hour.
    """
    dates: list[str] = []
    mins: list[float | None] = []
    maxs: list[float | None] = []
    line: list[float | None] = []
    day = first_day
    while day <= last_day:
        stats = days.get(day)
        dates.append(day.isoformat())
        mins.append(stats.min if stats else None)
        maxs.append(stats.max if stats else None)
        if stats is None:
            line.append(None)
        elif mode == AVERAGE:
            line.append(stats.avg)
        else:
            line.append(stats.hours.get(mode))
        day += timedelta(days=1)
    return dates, mins, maxs, line


def _rounded(values: list[float | None], decimals: int | None) -> list[float | None]:
    digits = 2 if decimals is None else decimals
    return [None if v is None else round(v, digits) for v in values]


class HistoryDialog:
    """Look-back view of one series: daily min / max / line over 1-12 months,
    plus the figures of a single chosen day. One instance per browser client."""

    def __init__(self, store: Store) -> None:
        self._store = store
        self._target: HistoryTarget | None = None

        with ui.dialog() as self._dialog, ui.card().style("width: 900px; max-width: 95vw"):
            with ui.row().classes("w-full items-center justify-between"):
                self._title = ui.label().classes("text-h6")
                ui.button(icon="close", on_click=self._dialog.close).props("flat round dense")

            with ui.row().classes("w-full items-center gap-4"):
                self._range = ui.toggle(list(RANGES), value=DEFAULT_RANGE, on_change=self._refresh_chart)
                self._mode = ui.select(_LINE_MODES, value=AVERAGE, on_change=self._refresh_chart).props("dense outlined")

            self._chart = ui.echart({
                "animation": False,
                "tooltip": {"trigger": "axis"},
                "legend": {"bottom": 0},
                "grid": {"left": 48, "right": 16, "top": 16, "bottom": 56},
                "xAxis": {"type": "category", "data": [], "boundaryGap": False},
                "yAxis": {"type": "value", "scale": True},
                "series": [
                    self._series("Max", "#e57373", 1),
                    self._series("Average", "#1976d2", 2),
                    self._series("Min", "#64b5f6", 1),
                ],
            }, on_point_click=lambda e: self._show_day(e.name)).classes("w-full").style("height: 320px")
            self._empty = ui.label("No history recorded yet for this value.").classes("text-grey-6")

            ui.separator()
            with ui.row().classes("w-full items-center gap-4"):
                self._date = ui.input("Date", on_change=self._refresh_day).props("type=date dense outlined stack-label")
                self._day_result = ui.label().classes("text-body1")

    @staticmethod
    def _series(name: str, color: str, width: int) -> dict:
        return {
            "name": name,
            "type": "line",
            "data": [],
            "symbol": "circle",
            "symbolSize": 3,
            "connectNulls": False,
            "lineStyle": {"width": width, "color": color},
            "itemStyle": {"color": color},
        }

    def open(self, target: HistoryTarget) -> None:
        self._target = target
        self._title.set_text(f"{target.label} ({target.unit})" if target.unit else target.label)
        self._refresh_chart()
        self._date.set_value((date.today() - timedelta(days=1)).isoformat())
        self._refresh_day()
        self._dialog.open()

    def _show_day(self, day: str) -> None:
        self._date.set_value(day)

    def _refresh_chart(self) -> None:
        if self._target is None:
            return
        last_day = date.today()
        first_day = last_day - timedelta(days=RANGES[self._range.value] - 1)
        days = self._store.daily_stats(*self._target.key, first_day, last_day)
        mode = self._mode.value
        dates, mins, maxs, line = build_chart_data(days, first_day, last_day, mode)

        decimals = self._target.decimals
        options = self._chart.options
        options["xAxis"]["data"] = dates
        options["series"][0]["data"] = _rounded(maxs, decimals)
        options["series"][1]["data"] = _rounded(line, decimals)
        options["series"][1]["name"] = "Average" if mode == AVERAGE else f"At {mode:02d}:00"
        options["series"][2]["data"] = _rounded(mins, decimals)
        self._chart.update()
        self._chart.set_visibility(bool(days))
        self._empty.set_visibility(not days)

    def _refresh_day(self) -> None:
        if self._target is None:
            return
        try:
            day = date.fromisoformat(self._date.value or "")
        except ValueError:
            self._day_result.set_text("")
            return
        stats = self._store.daily_stats(*self._target.key, day, day).get(day)
        if stats is None:
            self._day_result.set_text("No data for this day")
            return
        decimals = self._target.decimals
        unit = f" {self._target.unit}" if self._target.unit else ""
        self._day_result.set_text(
            f"min {_format(round(stats.min, 2), decimals)}{unit} · "
            f"max {_format(round(stats.max, 2), decimals)}{unit} · "
            f"average {_format(round(stats.avg, 2), decimals)}{unit}"
        )
