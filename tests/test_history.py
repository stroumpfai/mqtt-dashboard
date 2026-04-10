from __future__ import annotations

import sys
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "app"))

from history import HistoryStore, record, get_stats, WINDOW_SECONDS, TOLERANCE_SECONDS

T0 = datetime(2026, 1, 1, 12, 0, 0)


def _store() -> HistoryStore:
    return {}


def rec(s, value_str, received_at, slot_key=""):
    """Shorthand: record with now=received_at so pruning is relative to the sample time."""
    record(s, "b", "t", slot_key, value_str, received_at, now=received_at)


class TestRecord:
    def test_first_sample_stored(self):
        s = _store()
        rec(s, "23.5", T0)
        assert len(s[("b", "t", "")]) == 1
        assert s[("b", "t", "")][0] == (T0, 23.5)

    def test_duplicate_received_at_not_added(self):
        s = _store()
        rec(s, "23.5", T0)
        rec(s, "23.5", T0)
        assert len(s[("b", "t", "")]) == 1

    def test_different_received_at_added(self):
        s = _store()
        rec(s, "23.5", T0)
        rec(s, "24.0", T0 + timedelta(minutes=1))
        assert len(s[("b", "t", "")]) == 2

    def test_non_numeric_payload_ignored(self):
        s = _store()
        rec(s, "on", T0)
        assert ("b", "t", "") not in s

    def test_question_mark_ignored(self):
        s = _store()
        rec(s, "?", T0)
        assert ("b", "t", "") not in s

    def test_empty_string_ignored(self):
        s = _store()
        rec(s, "", T0)
        assert ("b", "t", "") not in s

    def test_slot_key_used_in_key(self):
        s = _store()
        record(s, "b", "t", "sensors.temp", "21.0", T0, now=T0)
        assert ("b", "t", "sensors.temp") in s
        assert ("b", "t", "") not in s

    def test_samples_pruned_beyond_window_plus_tolerance(self):
        s = _store()
        # A sample older than WINDOW + TOLERANCE is pruned when a newer sample arrives
        very_old = T0 - timedelta(seconds=WINDOW_SECONDS + TOLERANCE_SECONDS + 1)
        rec(s, "10.0", very_old)
        record(s, "b", "t", "", "20.0", T0, now=T0)
        samples = s[("b", "t", "")]
        timestamps = [ts for ts, _ in samples]
        assert very_old not in timestamps

    def test_samples_within_24h_retained(self):
        s = _store()
        recent = T0 - timedelta(hours=23)
        rec(s, "10.0", recent)
        record(s, "b", "t", "", "20.0", T0, now=T0)
        assert len(s[("b", "t", "")]) == 2

    def test_integer_string_stored_as_float(self):
        s = _store()
        rec(s, "42", T0)
        assert s[("b", "t", "")][0][1] == 42.0


class TestGetStats:
    def test_no_samples_returns_dashes(self):
        s = _store()
        assert get_stats(s, "b", "t", "", T0) == ("-", "-", "-")

    def test_single_sample_min_max_equal(self):
        s = _store()
        rec(s, "5.0", T0)
        ago, mn, mx = get_stats(s, "b", "t", "", T0)
        assert mn == mx == "5"

    def test_min_max_over_multiple_samples(self):
        s = _store()
        for i, v in enumerate([3.0, 1.0, 4.0, 1.5, 9.0]):
            rec(s, str(v), T0 + timedelta(minutes=i))
        ago, mn, mx = get_stats(s, "b", "t", "", T0 + timedelta(minutes=5))
        assert mn == "1"
        assert mx == "9"

    def test_24h_ago_exact_match(self):
        s = _store()
        past = T0 - timedelta(seconds=WINDOW_SECONDS)
        rec(s, "15.0", past)
        record(s, "b", "t", "", "20.0", T0, now=T0)
        ago, _, _ = get_stats(s, "b", "t", "", T0)
        assert ago == "15"

    def test_24h_ago_within_tolerance_earlier(self):
        s = _store()
        # 29 minutes before the 24h target — within ±30min
        past = T0 - timedelta(seconds=WINDOW_SECONDS) - timedelta(minutes=29)
        rec(s, "12.0", past)
        record(s, "b", "t", "", "20.0", T0, now=T0)
        ago, _, _ = get_stats(s, "b", "t", "", T0)
        assert ago == "12"

    def test_24h_ago_within_tolerance_later(self):
        s = _store()
        # 29 minutes after the 24h target — within ±30min
        past = T0 - timedelta(seconds=WINDOW_SECONDS) + timedelta(minutes=29)
        rec(s, "12.0", past)
        record(s, "b", "t", "", "20.0", T0, now=T0)
        ago, _, _ = get_stats(s, "b", "t", "", T0)
        assert ago == "12"

    def test_24h_ago_just_outside_tolerance_rejected(self):
        s = _store()
        # 31 minutes before the 24h target — outside ±30min, pruned on arrival of T0 sample
        past = T0 - timedelta(seconds=WINDOW_SECONDS) - timedelta(minutes=31)
        rec(s, "12.0", past)
        record(s, "b", "t", "", "20.0", T0, now=T0)
        ago, _, _ = get_stats(s, "b", "t", "", T0)
        assert ago == "-"

    def test_24h_ago_app_running_less_than_24h(self):
        s = _store()
        rec(s, "10.0", T0 - timedelta(hours=1))
        record(s, "b", "t", "", "11.0", T0, now=T0)
        ago, _, _ = get_stats(s, "b", "t", "", T0)
        assert ago == "-"

    def test_decimals_applied_to_min_max(self):
        s = _store()
        rec(s, "3.14159", T0)
        _, mn, mx = get_stats(s, "b", "t", "", T0, decimals=2)
        assert mn == "3.14"
        assert mx == "3.14"

    def test_decimals_applied_to_24h_ago(self):
        s = _store()
        past = T0 - timedelta(seconds=WINDOW_SECONDS)
        rec(s, "2.71828", past)
        ago, _, _ = get_stats(s, "b", "t", "", T0, decimals=1)
        assert ago == "2.7"

    def test_integer_value_formatted_without_decimal(self):
        s = _store()
        rec(s, "42", T0)
        _, mn, mx = get_stats(s, "b", "t", "", T0)
        assert mn == "42"
        assert mx == "42"

    def test_slot_key_isolated(self):
        s = _store()
        record(s, "b", "t", "a", "1.0", T0, now=T0)
        record(s, "b", "t", "b", "99.0", T0, now=T0)
        _, mn_a, _ = get_stats(s, "b", "t", "a", T0)
        _, mn_b, _ = get_stats(s, "b", "t", "b", T0)
        assert mn_a == "1"
        assert mn_b == "99"
