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
from ui.history import AVERAGE, build_chart_data, _rounded  # noqa: E402

D1, D2, D3 = date(2026, 3, 1), date(2026, 3, 2), date(2026, 3, 3)


class TestBuildChartData:
    def test_one_entry_per_day_in_range(self):
        dates, mins, maxs, line = build_chart_data({}, D1, D3, AVERAGE)
        assert dates == ["2026-03-01", "2026-03-02", "2026-03-03"]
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

    def test_hour_mode_uses_that_hours_value(self):
        days = {D1: DayStats(min=1.0, max=9.0, avg=5.0, hours={8: 4.0, 14: 7.0})}
        _, _, _, line = build_chart_data(days, D1, D1, 14)
        assert line == [7.0]

    def test_hour_mode_gap_when_nothing_received_in_that_hour(self):
        days = {D1: DayStats(min=1.0, max=9.0, avg=5.0, hours={8: 4.0})}
        _, mins, _, line = build_chart_data(days, D1, D1, 14)
        assert line == [None]
        assert mins == [1.0]  # min/max still shown


class TestRounded:
    def test_uses_configured_decimals(self):
        assert _rounded([1.2345, None], 1) == [1.2, None]

    def test_defaults_to_two_decimals(self):
        assert _rounded([1.2345], None) == [1.23]
