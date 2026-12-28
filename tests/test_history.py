from __future__ import annotations

import sys
from datetime import date
from pathlib import Path
from unittest.mock import MagicMock

# Mock nicegui before importing anything that depends on it.
if "nicegui" not in sys.modules:
    _nicegui_mock = MagicMock()
    sys.modules["nicegui"] = _nicegui_mock
    sys.modules["nicegui.ui"] = _nicegui_mock.ui

sys.path.insert(0, str(Path(__file__).parent.parent / "app"))

from store import DayStats  # noqa: E402
from ui.history import (  # noqa: E402
    AVERAGE, band_data, build_chart_data, day_mark, lone_points, tooltip_formatter, y_axis_range,
    _parse_day, _rounded,
)

D1, D2, D3 = date(2026, 3, 1), date(2026, 3, 2), date(2026, 3, 3)


class TestBuildChartData:
    def test_one_entry_per_day_in_range(self):
        dates, mins, maxs, line = build_chart_data({}, D1, D3, AVERAGE)
        assert dates == ["01.03.26", "02.03.26", "03.03.26"]
        assert mins == maxs == line == [None, None, None]

    def test_average_mode(self):
        days = {D1: DayStats(min=1.0, max=9.0, avg=5.0, hours={8: 4.0})}
        _, mins, maxs, line = build_chart_data(days, D1, D1, AVERAGE)
        assert (mins, maxs, line) == ([1.0], [9.0], [5.0])

    def test_missing_day_is_a_gap(self):
        days = {
            D1: DayStats(min=1.0, max=2.0, avg=1.5),
            D3: DayStats(min=3.0, max=4.0, avg=3.5),
        }
        _, mins, _, line = build_chart_data(days, D1, D3, AVERAGE)
        assert mins == [1.0, None, 3.0]
        assert line == [1.5, None, 3.5]

    def test_hour_mode_is_the_mean_of_the_hour_before_and_after(self):
        days = {D1: DayStats(min=1.0, max=9.0, avg=5.0, hours={7: 4.0, 8: 6.0, 9: 100.0})}
        _, _, _, line = build_chart_data(days, D1, D1, 8)
        assert line == [5.0]

    def test_hour_mode_uses_the_one_hour_that_has_data(self):
        days = {D1: DayStats(min=1.0, max=9.0, avg=5.0, hours={7: 4.0})}
        _, _, _, line = build_chart_data(days, D1, D1, 8)
        assert line == [4.0]

    def test_hour_mode_gap_when_nothing_received_around_that_hour(self):
        days = {D1: DayStats(min=1.0, max=9.0, avg=5.0, hours={8: 4.0})}
        _, mins, _, line = build_chart_data(days, D1, D1, 16)
        assert line == [None]
        assert mins == [1.0]  # min/max still shown

    def test_midnight_uses_the_last_hour_of_the_day_before(self):
        days = {
            D1: DayStats(min=1.0, max=9.0, avg=5.0, hours={23: 2.0}),
            D2: DayStats(min=1.0, max=9.0, avg=5.0, hours={0: 4.0, 23: 8.0}),
        }
        dates, _, _, line = build_chart_data(days, D2, D2, 0)
        assert dates == ["02.03.26"]
        assert line == [3.0]

    def test_midnight_without_the_day_before(self):
        days = {D1: DayStats(min=1.0, max=9.0, avg=5.0, hours={0: 4.0, 23: 8.0})}
        _, _, _, line = build_chart_data(days, D1, D1, 0)
        assert line == [4.0]

    def test_day_without_data_stays_a_gap_at_midnight(self):
        days = {D1: DayStats(min=1.0, max=9.0, avg=5.0, hours={23: 2.0})}
        _, mins, _, line = build_chart_data(days, D1, D2, 0)
        assert mins == [1.0, None]
        assert line == [None, None]


class TestYAxisRange:
    def test_same_range_as_the_sparkline_card(self):
        assert y_axis_range([5.0, None], [21.5]) == (-10, 30)

    def test_no_data_keeps_the_sparkline_range(self):
        assert y_axis_range([None], []) == (-10, 30)

    def test_widens_in_steps_of_ten_when_values_do_not_fit(self):
        assert y_axis_range([-12.5], [64.0]) == (-20, 70)

    def test_widens_only_the_side_that_overflows(self):
        assert y_axis_range([40.0], [55.0]) == (-10, 60)


class TestBandData:
    def test_height_is_max_minus_min_and_keeps_the_max(self):
        assert band_data([2.0], [9.5]) == [{"value": 7.5, "max": 9.5}]

    def test_negative_min(self):
        assert band_data([-4.0], [3.0]) == [{"value": 7.0, "max": 3.0}]

    def test_missing_day_is_a_gap(self):
        assert band_data([1.0, None], [2.0, None]) == [{"value": 1.0, "max": 2.0}, None]


class TestLonePoints:
    def test_keeps_only_values_without_a_neighbour(self):
        assert lone_points([1.0, None, 2.0, 3.0, None, 4.0]) == [1.0, None, None, None, None, 4.0]

    def test_single_day(self):
        assert lone_points([5.0]) == [5.0]

    def test_no_lone_point_in_a_run(self):
        assert lone_points([None, 1.0, 2.0, None]) == [None, None, None, None]


class TestDayMark:
    def test_marks_the_chosen_day_as_written_on_the_chart(self):
        marks = day_mark(D2, D1, D3)
        assert [m["xAxis"] for m in marks] == ["02.03.26"]
        assert marks[0]["lineStyle"]["type"] == "solid"

    def test_no_mark_outside_the_chart(self):
        assert day_mark(D1, D2, D3) == []
        assert day_mark(D3, D1, D2) == []

    def test_no_mark_without_a_chosen_day(self):
        assert day_mark(None, D1, D3) == []


class TestParseDay:
    def test_reads_dd_mm_yy(self):
        assert _parse_day("02.03.26") == D2

    def test_none_when_not_a_day(self):
        assert _parse_day("2026-03-02") is None
        assert _parse_day("") is None
        assert _parse_day(None) is None


class TestTooltipFormatter:
    def test_fixed_decimals_and_unit(self):
        js = tooltip_formatter("°C", 1)
        assert "v.toFixed(1)" in js
        assert '" \\u00b0C"' in js

    def test_no_decimals_and_no_unit(self):
        js = tooltip_formatter(None, None)
        assert "String(v)" in js
        assert '+ ""' in js

    def test_unit_cannot_break_out_of_the_string(self):
        assert '"; alert(1); "' not in tooltip_formatter('"; alert(1); "', None)


class TestRounded:
    def test_uses_configured_decimals(self):
        assert _rounded([1.2345, None], 1) == [1.2, None]

    def test_defaults_to_two_decimals(self):
        assert _rounded([1.2345], None) == [1.23]
