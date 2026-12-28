from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import ANY, MagicMock, patch

import pytest

# ---------------------------------------------------------------------------
# Mock nicegui before importing anything that depends on it.
# ---------------------------------------------------------------------------
_nicegui_mock = MagicMock()
sys.modules["nicegui"] = _nicegui_mock
sys.modules["nicegui.ui"] = _nicegui_mock.ui

sys.path.insert(0, str(Path(__file__).parent.parent / "app"))

from ui.dashboard import (  # noqa: E402
    SlotEntry,
    MinMaxEntry,
    SparklineEntry,
    update_label,
    update_minmax_label,
    update_sparkline_label,
    refresh_staleness,
    build_dashboard,
    slots_for_topic,
    _build_sparkline_data,
)

T0 = datetime(2026, 1, 1, 12, 0, 0)


# ---------------------------------------------------------------------------
# Minimal label / echart stand-ins
# ---------------------------------------------------------------------------

class MockLabel:
    """Minimal stand-in for nicegui ui.label, tracking text and CSS classes."""

    def __init__(self):
        self.text = ""
        self._classes: set[str] = set()

    def set_text(self, text: str) -> "MockLabel":
        self.text = text
        return self

    def classes(self, add: str | None = None, remove: str | None = None) -> "MockLabel":
        if add:
            self._classes.add(add)
        if remove:
            self._classes.discard(remove)
        return self

    def style(self, *args, **kwargs) -> "MockLabel":
        return self

    def props(self, *args, **kwargs) -> "MockLabel":
        return self


class MockChart:
    """Minimal stand-in for nicegui ui.echart."""

    def __init__(self):
        self.options = {"series": [{"data": []}], "xAxis": {}}
        self._updated = False

    def update(self):
        self._updated = True

    def classes(self, *args, **kwargs):
        return self

    def style(self, *args, **kwargs):
        return self


# ---------------------------------------------------------------------------
# Entry helper factories
# ---------------------------------------------------------------------------

def _basic_entry(stale_after=None, decimals=None):
    vl, tl = MockLabel(), MockLabel()
    return vl, tl, SlotEntry(vl, tl, stale_after, decimals)


def _minmax_entry(stale_after=None, decimals=None):
    vl, tl, agl, mnl, mxl = MockLabel(), MockLabel(), MockLabel(), MockLabel(), MockLabel()
    return vl, tl, agl, mnl, mxl, MinMaxEntry(vl, tl, agl, mnl, mxl, stale_after, decimals)


def _sparkline_entry(stale_after=None, decimals=None):
    chart = MockChart()
    return chart, SparklineEntry(chart, stale_after, decimals)


# ---------------------------------------------------------------------------
# Store mock factory
# ---------------------------------------------------------------------------

def _make_writer(last=None, minmax=(None, None, None), sparkline=None):
    writer = MagicMock()
    writer.query_last = MagicMock(return_value=last)
    writer.query_minmax = MagicMock(return_value=minmax)
    writer.query_sparkline = MagicMock(return_value=sparkline or [])
    return writer


KEY = ("b", "t", "plain")


# ---------------------------------------------------------------------------
# Tests: update_label
# ---------------------------------------------------------------------------

class TestUpdateLabel:
    def test_sets_value_and_time(self):
        vl, tl, entry = _basic_entry()
        writer = _make_writer(last=(23.5, T0))
        update_label({KEY: entry}, writer, "b", "t", "plain")
        assert vl.text == "23.5"
        assert tl.text == T0.strftime("%H:%M:%S")

    def test_unknown_key_is_noop(self):
        writer = _make_writer()
        update_label({}, writer, "b", "t", "plain")  # must not raise

    def test_query_last_none_is_noop(self):
        vl, tl, entry = _basic_entry()
        writer = _make_writer(last=None)
        update_label({KEY: entry}, writer, "b", "t", "plain")
        assert vl.text == ""  # unchanged default

    def test_decimals_applied(self):
        vl, tl, entry = _basic_entry(decimals=1)
        writer = _make_writer(last=(23.456, T0))
        update_label({KEY: entry}, writer, "b", "t", "plain")
        assert vl.text == "23.5"

    def test_decimals_none_integer_value(self):
        vl, tl, entry = _basic_entry(decimals=None)
        writer = _make_writer(last=(42.0, T0))
        update_label({KEY: entry}, writer, "b", "t", "plain")
        assert vl.text == "42"

    def test_not_stale_sets_normal_classes(self):
        vl, tl, entry = _basic_entry(stale_after=60)
        now = T0 + timedelta(seconds=30)
        writer = _make_writer(last=(23.5, T0))
        update_label({KEY: entry}, writer, "b", "t", "plain", now=now)
        assert "text-grey-9" in vl._classes
        assert "text-grey-4" not in vl._classes
        assert "text-grey-4" in tl._classes
        assert "text-negative" not in tl._classes

    def test_stale_sets_stale_classes(self):
        vl, tl, entry = _basic_entry(stale_after=60)
        now = T0 + timedelta(seconds=90)
        writer = _make_writer(last=(23.5, T0))
        update_label({KEY: entry}, writer, "b", "t", "plain", now=now)
        assert "text-grey-4" in vl._classes
        assert "text-grey-9" not in vl._classes
        assert "text-negative" in tl._classes
        assert "text-grey-4" not in tl._classes

    def test_stale_classes_cleared_on_recovery(self):
        vl, tl, entry = _basic_entry(stale_after=60)
        # Mark stale first
        writer = _make_writer(last=(23.5, T0))
        update_label({KEY: entry}, writer, "b", "t", "plain", now=T0 + timedelta(seconds=90))
        assert "text-grey-4" in vl._classes
        # Fresh update arrives
        t1 = T0 + timedelta(seconds=91)
        writer2 = _make_writer(last=(24.0, t1))
        update_label({KEY: entry}, writer2, "b", "t", "plain", now=t1 + timedelta(seconds=1))
        assert "text-grey-9" in vl._classes
        assert "text-grey-4" not in vl._classes
        assert "text-negative" not in tl._classes

    def test_staleness_skipped_without_now(self):
        vl, tl, entry = _basic_entry(stale_after=60)
        writer = _make_writer(last=(23.5, T0))
        update_label({KEY: entry}, writer, "b", "t", "plain")  # no now
        assert "text-grey-4" not in vl._classes
        assert "text-grey-9" not in vl._classes

    def test_staleness_skipped_without_stale_after(self):
        vl, tl, entry = _basic_entry(stale_after=None)
        now = T0 + timedelta(hours=999)
        writer = _make_writer(last=(23.5, T0))
        update_label({KEY: entry}, writer, "b", "t", "plain", now=now)
        assert "text-grey-4" not in vl._classes

    def test_stale_at_exact_threshold_is_not_stale(self):
        # Exactly at the threshold is not stale (uses >, not >=)
        vl, tl, entry = _basic_entry(stale_after=60)
        now = T0 + timedelta(seconds=60)
        writer = _make_writer(last=(23.5, T0))
        update_label({KEY: entry}, writer, "b", "t", "plain", now=now)
        assert "text-grey-9" in vl._classes
        assert "text-grey-4" not in vl._classes

    def test_query_last_called_with_correct_args(self):
        vl, tl, entry = _basic_entry()
        writer = _make_writer(last=(1.0, T0))
        update_label({KEY: entry}, writer, "b", "t", "plain")
        writer.query_last.assert_called_once_with("b", "t", "plain")

    def test_string_value_displayed_as_is(self):
        vl, tl, entry = _basic_entry()
        writer = _make_writer(last=("80-100%", T0))
        update_label({KEY: entry}, writer, "b", "t", "plain")
        assert vl.text == "80-100%"
        assert tl.text == T0.strftime("%H:%M:%S")


# ---------------------------------------------------------------------------
# Tests: refresh_staleness
# ---------------------------------------------------------------------------

class TestRefreshStaleness:
    def test_silent_sensor_turns_stale_without_new_message(self):
        vl, tl, entry = _basic_entry(stale_after=60)
        writer = _make_writer(last=(23.5, T0))
        update_label({KEY: entry}, writer, "b", "t", "plain", now=T0 + timedelta(seconds=10))
        assert "text-grey-9" in vl._classes

        refresh_staleness({KEY: entry}, {}, writer, T0 + timedelta(seconds=90))
        assert "text-grey-4" in vl._classes
        assert "text-grey-9" not in vl._classes
        assert "text-negative" in tl._classes
        assert vl.text == "23.5"  # value itself is kept

    def test_minmax_card_turns_stale(self):
        vl, tl, _, _, _, entry = _minmax_entry(stale_after=60)
        writer = _make_writer(last=(10.0, T0))
        refresh_staleness({}, {KEY: entry}, writer, T0 + timedelta(seconds=90))
        assert "text-grey-4" in vl._classes
        assert "text-negative" in tl._classes

    def test_fresh_value_stays_normal(self):
        vl, tl, entry = _basic_entry(stale_after=60)
        writer = _make_writer(last=(23.5, T0))
        refresh_staleness({KEY: entry}, {}, writer, T0 + timedelta(seconds=30))
        assert "text-grey-9" in vl._classes
        assert "text-negative" not in tl._classes

    def test_no_stale_after_is_untouched(self):
        vl, tl, entry = _basic_entry(stale_after=None)
        writer = _make_writer(last=(23.5, T0))
        refresh_staleness({KEY: entry}, {}, writer, T0 + timedelta(days=9))
        assert vl._classes == set() and tl._classes == set()

    def test_series_without_data_is_skipped(self):
        vl, tl, entry = _basic_entry(stale_after=60)
        refresh_staleness({KEY: entry}, {}, _make_writer(last=None), T0)  # must not raise
        assert vl._classes == set()


# ---------------------------------------------------------------------------
# Tests: update_minmax_label
# ---------------------------------------------------------------------------

class TestUpdateMinmaxLabel:
    def test_sets_current_value_and_time(self):
        vl, tl, agl, mnl, mxl, entry = _minmax_entry()
        writer = _make_writer(last=(42.0, T0))
        update_minmax_label({KEY: entry}, writer, "b", "t", "plain", now=T0)
        assert vl.text == "42"
        assert tl.text == T0.strftime("%H:%M:%S")

    def test_unknown_key_is_noop(self):
        writer = _make_writer()
        update_minmax_label({}, writer, "b", "t", "plain", now=T0)  # must not raise

    def test_query_last_none_is_noop(self):
        vl, tl, agl, mnl, mxl, entry = _minmax_entry()
        writer = _make_writer(last=None)
        update_minmax_label({KEY: entry}, writer, "b", "t", "plain")
        assert vl.text == ""  # unchanged

    def test_minmax_labels_updated(self):
        vl, tl, agl, mnl, mxl, entry = _minmax_entry()
        writer = _make_writer(last=(10.0, T0), minmax=(3.0, 7.0, 5.0))
        update_minmax_label({KEY: entry}, writer, "b", "t", "plain", now=T0)
        assert mnl.text == "3"
        assert mxl.text == "7"
        assert agl.text == "5"

    def test_minmax_none_shows_dash(self):
        vl, tl, agl, mnl, mxl, entry = _minmax_entry()
        writer = _make_writer(last=(10.0, T0), minmax=(None, None, None))
        update_minmax_label({KEY: entry}, writer, "b", "t", "plain", now=T0)
        assert agl.text == "—"
        assert mnl.text == "—"
        assert mxl.text == "—"

    def test_decimals_applied_to_display(self):
        vl, tl, agl, mnl, mxl, entry = _minmax_entry(decimals=1)
        writer = _make_writer(last=(3.14159, T0), minmax=(1.111, 9.999, 5.555))
        update_minmax_label({KEY: entry}, writer, "b", "t", "plain", now=T0)
        assert vl.text == "3.1"
        assert mnl.text == "1.1"
        assert mxl.text == "10.0"
        assert agl.text == "5.6"

    def test_stale_sets_stale_classes(self):
        vl, tl, agl, mnl, mxl, entry = _minmax_entry(stale_after=60)
        now = T0 + timedelta(seconds=90)
        writer = _make_writer(last=(10.0, T0))
        update_minmax_label({KEY: entry}, writer, "b", "t", "plain", now=now)
        assert "text-grey-4" in vl._classes
        assert "text-negative" in tl._classes

    def test_not_stale_sets_normal_classes(self):
        vl, tl, agl, mnl, mxl, entry = _minmax_entry(stale_after=60)
        now = T0 + timedelta(seconds=10)
        writer = _make_writer(last=(10.0, T0))
        update_minmax_label({KEY: entry}, writer, "b", "t", "plain", now=now)
        assert "text-grey-9" in vl._classes
        assert "text-grey-4" not in vl._classes

    def test_both_queries_called(self):
        vl, tl, agl, mnl, mxl, entry = _minmax_entry()
        writer = _make_writer(last=(1.0, T0))
        update_minmax_label({KEY: entry}, writer, "b", "t", "plain")
        writer.query_last.assert_called_once_with("b", "t", "plain")
        writer.query_minmax.assert_called_once_with("b", "t", "plain", None)


# ---------------------------------------------------------------------------
# Tests: update_sparkline_label
# ---------------------------------------------------------------------------

class TestUpdateSparklineLabel:
    def test_unknown_key_is_noop(self):
        writer = _make_writer()
        update_sparkline_label({}, writer, "b", "t", "plain")  # must not raise

    def test_chart_data_populated(self):
        chart, entry = _sparkline_entry()
        t1 = datetime(2026, 1, 1, 10, 0, 0)
        t2 = datetime(2026, 1, 1, 11, 0, 0)
        points = [(t1, 1.5), (t2, 2.5)]
        writer = _make_writer(sparkline=points)
        update_sparkline_label({KEY: entry}, writer, "b", "t", "plain")
        data = chart.options["series"][0]["data"]
        assert len(data) == 2
        assert data[0] == [int(t1.timestamp() * 1000), 1.5]
        assert data[1] == [int(t2.timestamp() * 1000), 2.5]

    def test_chart_update_called(self):
        chart, entry = _sparkline_entry()
        writer = _make_writer()
        update_sparkline_label({KEY: entry}, writer, "b", "t", "plain")
        assert chart._updated

    def test_only_sparkline_query_called(self):
        chart, entry = _sparkline_entry()
        writer = _make_writer()
        slot_key = KEY[2]  # "plain"
        update_sparkline_label({KEY: entry}, writer, "b", "t", slot_key)
        writer.query_sparkline.assert_called_once_with("b", "t", slot_key, ANY)
        writer.query_last.assert_not_called()
        writer.query_minmax.assert_not_called()


# ---------------------------------------------------------------------------
# Tests: build_dashboard
# ---------------------------------------------------------------------------

class TestBuildDashboard:
    """Tests for build_dashboard using mocked NiceGUI."""

    def _make_config(self, card_types, decoder="plain", use_values=False):
        """Create a minimal AppConfig with one broker, one area, one topic."""
        from config import AppConfig, BrokerConfig, AreaConfig, TopicConfig, ValueConfig, FontConfig, TabConfig

        if use_values:
            topic = TopicConfig(
                broker_id="b1",
                topic="t/test",
                decoder="json",
                values=[ValueConfig(
                    json_key="temp",
                    label="Temp",
                    unit="°C",
                    card=card_types,
                )],
            )
        else:
            topic = TopicConfig(
                broker_id="b1",
                topic="t/test",
                label="Test",
                decoder=decoder,
                card=card_types,
            )
        area = AreaConfig(name="Area", topics=[topic])
        tab = TabConfig(name="Tab1", areas=[area])
        broker = BrokerConfig(id="b1", name="Broker 1", host="localhost")
        return AppConfig(brokers=[broker], tabs=[tab], fonts=FontConfig())

    def _patch_ui(self):
        """Return a context manager that patches nicegui ui calls used by build_dashboard."""
        import contextlib

        @contextlib.contextmanager
        def _ctx():
            label_mock = MagicMock(return_value=MockLabel())
            chart_mock = MagicMock()

            def make_chart(options):
                m = MockChart()
                m.options = options
                wrapper = MagicMock()
                wrapper.classes = MagicMock(return_value=wrapper)
                wrapper.style = MagicMock(return_value=wrapper)
                # Expose the chart data via options
                wrapper.options = m.options
                wrapper.update = m.update
                return wrapper

            chart_mock.side_effect = make_chart

            ctx_mock = MagicMock()
            ctx_mock.__enter__ = MagicMock(return_value=ctx_mock)
            ctx_mock.__exit__ = MagicMock(return_value=False)

            lbl = MockLabel()
            label_mock.return_value = lbl

            with patch("ui.dashboard.ui") as mock_ui:
                mock_ui.query.return_value = MagicMock()
                mock_ui.column.return_value = ctx_mock
                mock_ui.row.return_value = ctx_mock
                mock_ui.card.return_value = ctx_mock
                mock_ui.tab_panel.return_value = ctx_mock
                mock_ui.tab_panels.return_value = ctx_mock
                mock_ui.tabs.return_value = ctx_mock
                mock_ui.element.return_value = ctx_mock
                mock_ui.separator.return_value = MagicMock()
                mock_ui.label = label_mock
                mock_ui.tab = MagicMock(return_value=MagicMock())
                mock_ui.echart = chart_mock
                yield mock_ui

        return _ctx()

    def test_basic_card_creates_label_map_entry(self):
        config = self._make_config(["basic"])
        with self._patch_ui():
            label_map, minmax_map, sparkline_map = build_dashboard(config)
        assert ("b1", "t/test", "plain") in label_map
        assert ("b1", "t/test", "plain") not in minmax_map
        assert ("b1", "t/test", "plain") not in sparkline_map

    def test_minmax_card_creates_minmax_map_entry(self):
        config = self._make_config(["minmax"])
        with self._patch_ui():
            label_map, minmax_map, sparkline_map = build_dashboard(config)
        assert ("b1", "t/test", "plain") not in label_map
        assert ("b1", "t/test", "plain") in minmax_map
        assert ("b1", "t/test", "plain") not in sparkline_map

    def test_sparkline_card_creates_sparkline_map_entry(self):
        config = self._make_config(["sparkline"])
        with self._patch_ui():
            label_map, minmax_map, sparkline_map = build_dashboard(config)
        assert ("b1", "t/test", "plain") not in label_map
        assert ("b1", "t/test", "plain") not in minmax_map
        assert ("b1", "t/test", "plain") in sparkline_map

    def test_multiple_card_types_create_entries_in_both_maps(self):
        config = self._make_config(["basic", "sparkline"])
        with self._patch_ui():
            label_map, minmax_map, sparkline_map = build_dashboard(config)
        assert ("b1", "t/test", "plain") in label_map
        assert ("b1", "t/test", "plain") in sparkline_map
        assert ("b1", "t/test", "plain") not in minmax_map

    def test_returns_three_tuple(self):
        config = self._make_config(["basic"])
        with self._patch_ui():
            result = build_dashboard(config)
        assert len(result) == 3

    def test_json_values_use_json_key(self):
        config = self._make_config(["basic"], use_values=True)
        with self._patch_ui():
            label_map, minmax_map, sparkline_map = build_dashboard(config)
        assert ("b1", "t/test", "temp") in label_map

    def test_json_sparkline_uses_json_key(self):
        config = self._make_config(["sparkline"], use_values=True)
        with self._patch_ui():
            label_map, minmax_map, sparkline_map = build_dashboard(config)
        assert ("b1", "t/test", "temp") in sparkline_map


# ---------------------------------------------------------------------------
# Tests: slots_for_topic
# ---------------------------------------------------------------------------

class TestSlotsForTopic:
    def test_returns_matching_slot_keys(self):
        vl, tl, entry = _basic_entry()
        label_map = {
            ("b1", "home/temp", "temperature"): entry,
            ("b1", "home/temp", "humidity"): entry,
            ("b2", "home/temp", "temperature"): entry,
        }
        result = slots_for_topic(label_map, "b1", "home/temp")
        assert sorted(result) == ["humidity", "temperature"]

    def test_no_match_returns_empty(self):
        vl, tl, entry = _basic_entry()
        label_map = {("b1", "home/temp", "val"): entry}
        result = slots_for_topic(label_map, "b2", "home/temp")
        assert result == []

    def test_empty_map_returns_empty(self):
        assert slots_for_topic({}, "b1", "t") == []


# ---------------------------------------------------------------------------
# Tests: _format helper (tested indirectly, but expose directly for clarity)
# ---------------------------------------------------------------------------

class TestFormat:
    def test_integer_value_no_decimals(self):
        from ui.dashboard import _format
        assert _format(42.0, None) == "42"

    def test_float_value_no_decimals(self):
        from ui.dashboard import _format
        assert _format(3.14, None) == "3.14"

    def test_decimals_zero(self):
        from ui.dashboard import _format
        assert _format(23.7, 0) == "24"

    def test_decimals_two(self):
        from ui.dashboard import _format
        assert _format(3.14159, 2) == "3.14"

    def test_negative_value(self):
        from ui.dashboard import _format
        assert _format(-5.5, 1) == "-5.5"

    def test_string_value_returned_as_is(self):
        from ui.dashboard import _format
        assert _format("80-100%", None) == "80-100%"

    def test_string_value_ignores_decimals(self):
        from ui.dashboard import _format
        assert _format("on", 2) == "on"


# ---------------------------------------------------------------------------
# Tests: _build_sparkline_data
# ---------------------------------------------------------------------------

class TestBuildSparklineData:
    def test_empty_points_returns_empty_list(self):
        assert _build_sparkline_data([]) == []

    def test_single_point_no_null_inserted(self):
        t1 = datetime(2026, 1, 1, 10, 0, 0, tzinfo=timezone.utc)
        data = _build_sparkline_data([(t1, 5.0)])
        assert data == [[int(t1.timestamp() * 1000), 5.0]]

    def test_gap_under_threshold_no_null(self):
        t1 = datetime(2026, 1, 1, 10, 0, 0, tzinfo=timezone.utc)
        t2 = datetime(2026, 1, 1, 10, 30, 0, tzinfo=timezone.utc)  # 30 min < 1 h
        data = _build_sparkline_data([(t1, 1.0), (t2, 2.0)])
        assert len(data) == 2

    def test_gap_over_threshold_inserts_null(self):
        t1 = datetime(2026, 1, 1, 10, 0, 0, tzinfo=timezone.utc)
        t2 = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)  # 2 h > 1 h
        data = _build_sparkline_data([(t1, 1.0), (t2, 2.0)])
        assert len(data) == 3
        assert data[1][1] is None

    def test_exact_threshold_no_null(self):
        # Gap exactly = 3600 s = 1 h; threshold is >, not >=
        t1 = datetime(2026, 1, 1, 10, 0, 0, tzinfo=timezone.utc)
        t2 = datetime(2026, 1, 1, 11, 0, 0, tzinfo=timezone.utc)
        data = _build_sparkline_data([(t1, 1.0), (t2, 2.0)])
        assert len(data) == 2

    def test_null_marker_placed_at_prev_ms_plus_one(self):
        t1 = datetime(2026, 1, 1, 10, 0, 0, tzinfo=timezone.utc)
        t2 = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)
        data = _build_sparkline_data([(t1, 1.0), (t2, 2.0)])
        t1_ms = int(t1.timestamp() * 1000)
        assert data[1] == [t1_ms + 1, None]

    def test_multiple_gaps(self):
        t1 = datetime(2026, 1, 1, 10, 0, 0, tzinfo=timezone.utc)
        t2 = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)
        t3 = datetime(2026, 1, 1, 14, 30, 0, tzinfo=timezone.utc)
        data = _build_sparkline_data([(t1, 1.0), (t2, 2.0), (t3, 3.0)])
        # Two gaps > 1h → two null markers
        null_count = sum(1 for entry in data if entry[1] is None)
        assert null_count == 2
        assert len(data) == 5


# ---------------------------------------------------------------------------
# Tests: update_sparkline_label extras
# ---------------------------------------------------------------------------

class TestUpdateSparklineLabelExtras:
    def test_xaxis_min_and_max_are_set(self):
        chart, entry = _sparkline_entry()
        writer = _make_writer()
        update_sparkline_label({KEY: entry}, writer, "b", "t", "plain")
        x_min = chart.options["xAxis"]["min"]
        x_max = chart.options["xAxis"]["max"]
        assert isinstance(x_min, int) and x_min > 0
        assert isinstance(x_max, int) and x_max > x_min
        # Span should be exactly 72 hours in milliseconds
        assert x_max - x_min == 72 * 3600 * 1000


# ---------------------------------------------------------------------------
# Tests: _apply_staleness edge cases
# ---------------------------------------------------------------------------

class TestApplyStalenessEdgeCases:
    def test_stale_after_zero_treated_as_falsy_no_classes_changed(self):
        # stale_after=0 is falsy → _apply_staleness skips check entirely
        vl, tl, entry = _basic_entry(stale_after=0)
        now = T0 + timedelta(hours=999)
        writer = _make_writer(last=(23.5, T0))
        update_label({KEY: entry}, writer, "b", "t", "plain", now=now)
        assert "text-grey-4" not in vl._classes
        assert "text-negative" not in tl._classes

    def test_refresh_updates_the_value(self):
        # The mean of a series changes when one of its sensors goes silent.
        vl, tl, entry = _basic_entry(stale_after=60)
        refresh_staleness({KEY: entry}, {}, _make_writer(last=(22.0, T0)), T0)
        assert vl.text == "22"
