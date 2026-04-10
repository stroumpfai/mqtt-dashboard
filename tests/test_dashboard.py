from __future__ import annotations

import sys
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import MagicMock

import pytest

# Mock nicegui before importing anything that depends on it.
_nicegui_mock = MagicMock()
sys.modules["nicegui"] = _nicegui_mock
sys.modules["nicegui.ui"] = _nicegui_mock.ui

sys.path.insert(0, str(Path(__file__).parent.parent / "app"))

from history import HistoryStore
from ui.dashboard import update_label, update_minmax_label, SlotEntry, MinMaxEntry

T0 = datetime(2026, 1, 1, 12, 0, 0)


class MockLabel:
    """Minimal stand-in for nicegui ui.label, tracking text and CSS classes."""

    def __init__(self):
        self.text = ""
        self._classes: set[str] = set()

    def set_text(self, text: str) -> "MockLabel":
        self.text = text
        return self

    def classes(self, add: str = None, remove: str = None) -> "MockLabel":
        if add:
            self._classes.add(add)
        if remove:
            self._classes.discard(remove)
        return self


def _basic_entry(suffix="", stale_after=None, decoder="plain", decimals=None):
    vl, tl = MockLabel(), MockLabel()
    return vl, tl, SlotEntry(vl, tl, suffix, stale_after, decoder, decimals)


def _minmax_entry(suffix="", stale_after=None, decoder="plain", decimals=None):
    vl, tl, agl, mnl, mxl = MockLabel(), MockLabel(), MockLabel(), MockLabel(), MockLabel()
    return vl, tl, agl, mnl, mxl, MinMaxEntry(vl, tl, agl, mnl, mxl, suffix, stale_after, decoder, decimals)


KEY = ("b", "t", "")


class TestUpdateLabel:
    def test_sets_value_and_time(self):
        vl, tl, entry = _basic_entry()
        update_label({KEY: entry}, "b", "t", "", "23.5", T0)
        assert vl.text == "23.5"
        assert tl.text == T0.strftime("%H:%M:%S")

    def test_unknown_key_is_noop(self):
        update_label({}, "b", "t", "", "23.5", T0)  # must not raise

    def test_suffix_appended_to_value(self):
        vl, tl, entry = _basic_entry(suffix=" °C")
        # suffix is not applied by update_label itself — value comes from decode()
        # but we verify the decoded value is set correctly
        update_label({KEY: entry}, "b", "t", "", "21.0", T0)
        assert vl.text == "21.0"

    def test_decimals_applied(self):
        vl, tl, entry = _basic_entry(decimals=1)
        update_label({KEY: entry}, "b", "t", "", "23.456", T0)
        assert vl.text == "23.5"

    def test_not_stale_sets_normal_classes(self):
        vl, tl, entry = _basic_entry(stale_after=60)
        now = T0 + timedelta(seconds=30)
        update_label({KEY: entry}, "b", "t", "", "23.5", T0, now=now)
        assert "text-grey-9" in vl._classes
        assert "text-grey-4" not in vl._classes
        assert "text-grey-4" in tl._classes
        assert "text-negative" not in tl._classes

    def test_stale_sets_stale_classes(self):
        vl, tl, entry = _basic_entry(stale_after=60)
        now = T0 + timedelta(seconds=90)
        update_label({KEY: entry}, "b", "t", "", "23.5", T0, now=now)
        assert "text-grey-4" in vl._classes
        assert "text-grey-9" not in vl._classes
        assert "text-negative" in tl._classes
        assert "text-grey-4" not in tl._classes

    def test_stale_classes_cleared_on_recovery(self):
        vl, tl, entry = _basic_entry(stale_after=60)
        # Mark stale first
        update_label({KEY: entry}, "b", "t", "", "23.5", T0, now=T0 + timedelta(seconds=90))
        assert "text-grey-4" in vl._classes
        # Fresh update arrives
        t1 = T0 + timedelta(seconds=91)
        update_label({KEY: entry}, "b", "t", "", "24.0", t1, now=t1 + timedelta(seconds=1))
        assert "text-grey-9" in vl._classes
        assert "text-grey-4" not in vl._classes
        assert "text-negative" not in tl._classes

    def test_staleness_skipped_without_now(self):
        vl, tl, entry = _basic_entry(stale_after=60)
        update_label({KEY: entry}, "b", "t", "", "23.5", T0)  # no now
        assert "text-grey-4" not in vl._classes
        assert "text-grey-9" not in vl._classes

    def test_staleness_skipped_without_stale_after(self):
        vl, tl, entry = _basic_entry(stale_after=None)
        now = T0 + timedelta(hours=999)
        update_label({KEY: entry}, "b", "t", "", "23.5", T0, now=now)
        assert "text-grey-4" not in vl._classes

    def test_json_decoder_extracts_key(self):
        key = ("b", "t", "temp")
        vl, tl, entry = _basic_entry(decoder="json")
        update_label({key: entry}, "b", "t", "temp", '{"temp": 19.5}', T0)
        assert vl.text == "19.5"

    def test_stale_at_exact_threshold_is_not_stale(self):
        # Exactly at the threshold is not stale (uses >, not >=)
        vl, tl, entry = _basic_entry(stale_after=60)
        now = T0 + timedelta(seconds=60)
        update_label({KEY: entry}, "b", "t", "", "23.5", T0, now=now)
        assert "text-grey-9" in vl._classes
        assert "text-grey-4" not in vl._classes


class TestUpdateMinmaxLabel:
    def test_sets_current_value_and_time(self):
        vl, tl, agl, mnl, mxl, entry = _minmax_entry()
        update_minmax_label({KEY: entry}, {}, "b", "t", "", "42.0", T0, now=T0)
        assert vl.text == "42.0"
        assert tl.text == T0.strftime("%H:%M:%S")

    def test_unknown_key_is_noop(self):
        update_minmax_label({}, {}, "b", "t", "", "42.0", T0, now=T0)  # must not raise

    def test_records_unrounded_value_to_history(self):
        """History stores the raw extracted value, not the decimals-rounded display string."""
        vl, tl, agl, mnl, mxl, entry = _minmax_entry(decimals=0)
        h: HistoryStore = {}
        update_minmax_label({KEY: entry}, h, "b", "t", "", "23.7", T0, now=T0)
        assert vl.text == "24"          # display is rounded
        assert h[("b", "t", "")][0][1] == pytest.approx(23.7)  # stored value is raw

    def test_min_max_updated_from_multiple_calls(self):
        vl, tl, agl, mnl, mxl, entry = _minmax_entry()
        h: HistoryStore = {}
        t1, t2, t3 = T0, T0 + timedelta(minutes=1), T0 + timedelta(minutes=2)
        update_minmax_label({KEY: entry}, h, "b", "t", "", "5.0", t1, now=t1)
        update_minmax_label({KEY: entry}, h, "b", "t", "", "3.0", t2, now=t2)
        update_minmax_label({KEY: entry}, h, "b", "t", "", "7.0", t3, now=t3)
        assert mnl.text == "3"
        assert mxl.text == "7"

    def test_stale_sets_stale_classes(self):
        vl, tl, agl, mnl, mxl, entry = _minmax_entry(stale_after=60)
        now = T0 + timedelta(seconds=90)
        update_minmax_label({KEY: entry}, {}, "b", "t", "", "10.0", T0, now=now)
        assert "text-grey-4" in vl._classes
        assert "text-negative" in tl._classes

    def test_not_stale_sets_normal_classes(self):
        vl, tl, agl, mnl, mxl, entry = _minmax_entry(stale_after=60)
        now = T0 + timedelta(seconds=10)
        update_minmax_label({KEY: entry}, {}, "b", "t", "", "10.0", T0, now=now)
        assert "text-grey-9" in vl._classes
        assert "text-grey-4" not in vl._classes

    def test_ago_label_shows_dash_when_no_24h_data(self):
        vl, tl, agl, mnl, mxl, entry = _minmax_entry()
        h: HistoryStore = {}
        update_minmax_label({KEY: entry}, h, "b", "t", "", "10.0", T0, now=T0)
        assert agl.text == "-"

    def test_decimals_applied_to_display_not_history(self):
        """decimals affects the display value but not what is stored in history."""
        vl, tl, agl, mnl, mxl, entry = _minmax_entry(decimals=1)
        h: HistoryStore = {}
        update_minmax_label({KEY: entry}, h, "b", "t", "", "3.14159", T0, now=T0)
        assert vl.text == "3.1"
        assert h[("b", "t", "")][0][1] == pytest.approx(3.14159)

    def test_skip_history_omits_record_and_stats(self):
        """skip_history=True skips history recording and stat label updates."""
        vl, tl, agl, mnl, mxl, entry = _minmax_entry()
        h: HistoryStore = {}
        # First call records and sets stat labels
        update_minmax_label({KEY: entry}, h, "b", "t", "", "5.0", T0, now=T0)
        assert mnl.text == "5"
        # Second call with skip_history: history and stat labels unchanged
        t1 = T0 + timedelta(minutes=1)
        update_minmax_label({KEY: entry}, h, "b", "t", "", "99.0", t1, now=t1, skip_history=True)
        assert vl.text == "99.0"          # display value still updates
        assert len(h[("b", "t", "")]) == 1  # no new sample added
        assert mnl.text == "5"             # stat labels unchanged
