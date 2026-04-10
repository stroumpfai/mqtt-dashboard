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
    """Shorthand: record with now=received_at so pruning is relative to each sample's
    own time. This means no samples are pruned when calling rec() alone. Use
    record(..., now=T0) directly when testing pruning behaviour."""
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

    def test_whitespace_string_ignored(self):
        s = _store()
        rec(s, "  ", T0)
        assert ("b", "t", "") not in s

    def test_inf_ignored(self):
        s = _store()
        rec(s, "inf", T0)
        assert ("b", "t", "") not in s

    def test_negative_inf_ignored(self):
        s = _store()
        rec(s, "-inf", T0)
        assert ("b", "t", "") not in s

    def test_nan_ignored(self):
        s = _store()
        rec(s, "nan", T0)
        assert ("b", "t", "") not in s

    def test_negative_value_stored(self):
        s = _store()
        rec(s, "-5.2", T0)
        assert s[("b", "t", "")][0][1] == -5.2

    def test_zero_value_stored(self):
        s = _store()
        rec(s, "0", T0)
        assert s[("b", "t", "")][0][1] == 0.0

    def test_slot_key_used_in_key(self):
        s = _store()
        record(s, "b", "t", "sensors.temp", "21.0", T0, now=T0)
        assert ("b", "t", "sensors.temp") in s
        assert ("b", "t", "") not in s

    def test_different_brokers_isolated(self):
        s = _store()
        record(s, "broker1", "t", "", "10.0", T0, now=T0)
        record(s, "broker2", "t", "", "20.0", T0, now=T0)
        assert s[("broker1", "t", "")][0][1] == 10.0
        assert s[("broker2", "t", "")][0][1] == 20.0

    def test_different_topics_isolated(self):
        s = _store()
        record(s, "b", "topic/a", "", "10.0", T0, now=T0)
        record(s, "b", "topic/b", "", "20.0", T0, now=T0)
        assert s[("b", "topic/a", "")][0][1] == 10.0
        assert s[("b", "topic/b", "")][0][1] == 20.0

    def test_samples_pruned_beyond_window_plus_tolerance(self):
        s = _store()
        # A sample older than WINDOW + TOLERANCE is pruned when a newer sample arrives
        very_old = T0 - timedelta(seconds=WINDOW_SECONDS + TOLERANCE_SECONDS + 1)
        rec(s, "10.0", very_old)
        record(s, "b", "t", "", "20.0", T0, now=T0)
        timestamps = [ts for ts, _ in s[("b", "t", "")]]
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

    def test_samples_ordered_oldest_first(self):
        s = _store()
        t1, t2, t3 = T0, T0 + timedelta(minutes=1), T0 + timedelta(minutes=2)
        rec(s, "1.0", t1)
        rec(s, "2.0", t2)
        rec(s, "3.0", t3)
        timestamps = [ts for ts, _ in s[("b", "t", "")]]
        assert timestamps == [t1, t2, t3]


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
        _, mn, mx = get_stats(s, "b", "t", "", T0 + timedelta(minutes=5))
        assert mn == "1"
        assert mx == "9"

    def test_negative_min_max(self):
        s = _store()
        for i, v in enumerate([-10.0, -5.0, -20.0, -1.0]):
            rec(s, str(v), T0 + timedelta(minutes=i))
        _, mn, mx = get_stats(s, "b", "t", "", T0 + timedelta(minutes=5))
        assert mn == "-20"
        assert mx == "-1"

    def test_zero_is_valid_min(self):
        s = _store()
        rec(s, "0.0", T0)
        rec(s, "5.0", T0 + timedelta(minutes=1))
        _, mn, mx = get_stats(s, "b", "t", "", T0 + timedelta(minutes=2))
        assert mn == "0"
        assert mx == "5"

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

    def test_24h_ago_at_tolerance_boundary_accepted(self):
        s = _store()
        # Exactly at the ±30min boundary — should be accepted (<=)
        past = T0 - timedelta(seconds=WINDOW_SECONDS) - timedelta(seconds=TOLERANCE_SECONDS)
        rec(s, "7.0", past)
        record(s, "b", "t", "", "20.0", T0, now=T0)
        ago, _, _ = get_stats(s, "b", "t", "", T0)
        assert ago == "7"

    def test_24h_ago_just_outside_tolerance_rejected(self):
        s = _store()
        # 31 minutes before the 24h target — outside ±30min, pruned on arrival of T0 sample
        past = T0 - timedelta(seconds=WINDOW_SECONDS) - timedelta(minutes=31)
        rec(s, "12.0", past)
        record(s, "b", "t", "", "20.0", T0, now=T0)
        ago, _, _ = get_stats(s, "b", "t", "", T0)
        assert ago == "-"

    def test_24h_ago_outside_tolerance_not_pruned_but_rejected(self):
        """get_stats itself rejects samples outside tolerance, independent of pruning."""
        s = _store()
        # 31 min before target; use now=past so pruning does not remove the sample
        past = T0 - timedelta(seconds=WINDOW_SECONDS) - timedelta(minutes=31)
        record(s, "b", "t", "", "12.0", past, now=past)
        # Sample is still in the store (not pruned) but 31min outside tolerance
        assert ("b", "t", "") in s
        ago, _, _ = get_stats(s, "b", "t", "", T0)
        assert ago == "-"

    def test_24h_ago_picks_closest_of_two_candidates(self):
        s = _store()
        # One sample 15min before target, another 5min after — should pick the 5min one
        earlier = T0 - timedelta(seconds=WINDOW_SECONDS) - timedelta(minutes=15)
        later = T0 - timedelta(seconds=WINDOW_SECONDS) + timedelta(minutes=5)
        rec(s, "10.0", earlier)
        rec(s, "20.0", later)
        ago, _, _ = get_stats(s, "b", "t", "", T0)
        assert ago == "20"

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

    def test_decimals_zero_rounds_to_integer_string(self):
        s = _store()
        rec(s, "23.7", T0)
        _, mn, mx = get_stats(s, "b", "t", "", T0, decimals=0)
        assert mn == "24"
        assert mx == "24"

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
