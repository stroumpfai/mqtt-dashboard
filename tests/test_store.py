from __future__ import annotations

import sqlite3
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent / "app"))

from store import HOURLY_RETENTION, RAW_RETENTION, Store  # noqa: E402

KEY = ("b", "t", "plain")
NOW = datetime(2026, 6, 15, 12, 0, 0, tzinfo=timezone.utc)


@pytest.fixture
def db_path(tmp_path):
    return str(tmp_path / "test.db")


@pytest.fixture
def store(db_path):
    s = Store(db_path)
    s.open()
    yield s
    s.close()


def _reopen(db_path: str) -> Store:
    s = Store(db_path)
    s.open()
    return s


# ── latest value ──────────────────────────────────────────────────────────────

class TestLatest:
    def test_unknown_series_returns_none(self, store):
        assert store.query_last(*KEY) is None

    def test_numeric_value(self, store):
        store.write_value(*KEY, 21.5, NOW)
        assert store.query_last(*KEY) == (21.5, NOW)

    def test_string_value(self, store):
        store.write_string_value(*KEY, "online", NOW)
        assert store.query_last(*KEY) == ("online", NOW)

    def test_newer_write_wins_across_types(self, store):
        store.write_value(*KEY, 1.0, NOW)
        store.write_string_value(*KEY, "off", NOW + timedelta(seconds=1))
        assert store.query_last(*KEY)[0] == "off"

    def test_series_are_independent(self, store):
        store.write_value("b", "t", "temp", 1.0, NOW)
        store.write_value("b", "t", "hum", 2.0, NOW)
        assert store.query_last("b", "t", "temp")[0] == 1.0
        assert store.query_last("b", "t", "hum")[0] == 2.0


# ── 24 h statistics ───────────────────────────────────────────────────────────

class TestMinMax:
    def test_no_data(self, store):
        assert store.query_minmax(*KEY, NOW) == (None, None, None)

    def test_min_max_over_last_24h_only(self, store):
        store.write_value(*KEY, 100.0, NOW - timedelta(hours=30))  # outside
        store.write_value(*KEY, 5.0, NOW - timedelta(hours=20))
        store.write_value(*KEY, -3.0, NOW - timedelta(hours=10))
        store.write_value(*KEY, 9.0, NOW - timedelta(hours=1))
        min_val, max_val, _ = store.query_minmax(*KEY, NOW)
        assert (min_val, max_val) == (-3.0, 9.0)

    def test_ago_is_last_value_in_window_around_24h_back(self, store):
        store.write_value(*KEY, 1.0, NOW - timedelta(hours=24, minutes=20))
        store.write_value(*KEY, 2.0, NOW - timedelta(hours=23, minutes=40))
        store.write_value(*KEY, 3.0, NOW - timedelta(hours=23))  # after the window
        assert store.query_minmax(*KEY, NOW)[2] == 2.0

    def test_ago_none_when_window_empty(self, store):
        store.write_value(*KEY, 1.0, NOW - timedelta(hours=26))
        store.write_value(*KEY, 2.0, NOW - timedelta(hours=1))
        assert store.query_minmax(*KEY, NOW)[2] is None


# ── sparkline window ──────────────────────────────────────────────────────────

class TestSparkline:
    def test_returns_points_since_in_order(self, store):
        store.write_value(*KEY, 1.0, NOW - timedelta(hours=80))
        store.write_value(*KEY, 2.0, NOW - timedelta(hours=50))
        store.write_value(*KEY, 3.0, NOW)
        points = store.query_sparkline(*KEY, NOW - timedelta(hours=72))
        assert [v for _, v in points] == [2.0, 3.0]
        assert points[1][0] == NOW

    def test_memory_window_drops_points_past_retention(self, store):
        store.write_value(*KEY, 1.0, NOW - RAW_RETENTION - timedelta(hours=1))
        store.write_value(*KEY, 2.0, NOW)
        assert [v for _, v in store.query_sparkline(*KEY, NOW - timedelta(days=30))] == [2.0]


# ── persistence ───────────────────────────────────────────────────────────────

class TestPersistence:
    def test_state_survives_restart(self, db_path):
        now = datetime.now(timezone.utc).replace(microsecond=0)
        s = _reopen(db_path)
        s.write_value(*KEY, 4.0, now - timedelta(hours=2))
        s.write_value(*KEY, 6.0, now)
        s.write_string_value("b", "status", "plain", "online", now)
        s.close()

        s = _reopen(db_path)
        assert s.query_last(*KEY) == (6.0, now)
        assert s.query_last("b", "status", "plain") == ("online", now)
        assert s.query_minmax(*KEY, now)[:2] == (4.0, 6.0)
        assert len(s.query_sparkline(*KEY, now - timedelta(days=3))) == 2
        s.close()

    def test_unflushed_writes_are_not_on_disk(self, db_path):
        s = _reopen(db_path)
        s.write_value(*KEY, 1.0, datetime.now(timezone.utc))
        other = sqlite3.connect(db_path)
        assert other.execute("SELECT count(*) FROM raw").fetchone()[0] == 0
        s.flush()
        assert other.execute("SELECT count(*) FROM raw").fetchone()[0] == 1
        other.close()
        s.close()

    def test_old_raw_points_pruned_on_open(self, db_path):
        now = datetime.now(timezone.utc)
        s = _reopen(db_path)
        s.write_value(*KEY, 1.0, now - RAW_RETENTION - timedelta(hours=1))
        s.write_value(*KEY, 2.0, now)
        s.close()
        s = _reopen(db_path)
        assert [v for _, v in s.query_sparkline(*KEY, now - timedelta(days=30))] == [2.0]
        s.close()

    def test_prune_removes_hourly_past_retention(self, store):
        day = date(2026, 6, 10)
        old = NOW - HOURLY_RETENTION - timedelta(days=2)
        store.write_value(*KEY, 1.0, old)
        store.write_value(*KEY, 2.0, datetime(2026, 6, 10, 12, tzinfo=timezone.utc).astimezone())
        store.flush()
        store.prune(NOW)
        assert store.daily_stats(*KEY, old.date() - timedelta(days=1), old.date() + timedelta(days=1)) == {}
        assert day in store.daily_stats(*KEY, day, day)

    def test_flush_failure_keeps_data_for_retry(self, db_path):
        s = _reopen(db_path)
        s.write_value(*KEY, 1.0, datetime.now(timezone.utc))
        s._db.execute("ALTER TABLE raw RENAME TO raw_broken")
        s.flush()  # must not raise
        s._db.execute("ALTER TABLE raw_broken RENAME TO raw")
        s.flush()
        assert s._db.execute("SELECT count(*) FROM raw").fetchone()[0] == 1
        assert s._db.execute("SELECT count FROM hourly").fetchall() == [(1,)]
        s.close()


# ── look-back ─────────────────────────────────────────────────────────────────

def _local(day: date, hour: int, minute: int = 0) -> datetime:
    return datetime(day.year, day.month, day.day, hour, minute).astimezone()


class TestDailyStats:
    DAY = date(2026, 3, 10)

    def test_unknown_series_returns_empty(self, store):
        assert store.daily_stats(*KEY, self.DAY, self.DAY) == {}

    def test_min_max_and_average(self, store):
        store.write_value(*KEY, 2.0, _local(self.DAY, 3))
        store.write_value(*KEY, 10.0, _local(self.DAY, 14))
        store.write_value(*KEY, 6.0, _local(self.DAY, 22))
        stats = store.daily_stats(*KEY, self.DAY, self.DAY)[self.DAY]
        assert (stats.min, stats.max) == (2.0, 10.0)
        assert stats.avg == pytest.approx(6.0)

    def test_average_is_mean_of_hourly_means(self, store):
        """A burst of messages in one hour must not dominate the day's average."""
        for minute in range(10):
            store.write_value(*KEY, 20.0, _local(self.DAY, 8, minute))
        store.write_value(*KEY, 10.0, _local(self.DAY, 20))
        stats = store.daily_stats(*KEY, self.DAY, self.DAY)[self.DAY]
        assert stats.avg == pytest.approx(15.0)

    def test_hours_hold_hourly_means_by_local_hour(self, store):
        store.write_value(*KEY, 4.0, _local(self.DAY, 14, 5))
        store.write_value(*KEY, 6.0, _local(self.DAY, 14, 50))
        stats = store.daily_stats(*KEY, self.DAY, self.DAY)[self.DAY]
        assert stats.hours == {14: pytest.approx(5.0)}

    def test_days_split_at_local_midnight(self, store):
        next_day = self.DAY + timedelta(days=1)
        store.write_value(*KEY, 1.0, _local(self.DAY, 23, 59))
        store.write_value(*KEY, 9.0, _local(next_day, 0, 1))
        days = store.daily_stats(*KEY, self.DAY, next_day)
        assert days[self.DAY].max == 1.0
        assert days[next_day].min == 9.0

    def test_range_is_inclusive_and_excludes_neighbours(self, store):
        for offset in (-1, 0, 1, 2):
            store.write_value(*KEY, 1.0, _local(self.DAY + timedelta(days=offset), 12))
        days = store.daily_stats(*KEY, self.DAY, self.DAY + timedelta(days=1))
        assert sorted(days) == [self.DAY, self.DAY + timedelta(days=1)]

    def test_flushes_accumulate_within_the_same_hour(self, store):
        store.write_value(*KEY, 2.0, _local(self.DAY, 9, 0))
        store.flush()
        store.write_value(*KEY, 8.0, _local(self.DAY, 9, 30))
        stats = store.daily_stats(*KEY, self.DAY, self.DAY)[self.DAY]
        assert (stats.min, stats.max, stats.avg) == (2.0, 8.0, pytest.approx(5.0))

    def test_string_values_have_no_history(self, store):
        store.write_string_value(*KEY, "on", _local(self.DAY, 9))
        assert store.daily_stats(*KEY, self.DAY, self.DAY) == {}

    def test_history_survives_restart(self, db_path):
        s = _reopen(db_path)
        s.write_value(*KEY, 7.0, _local(self.DAY, 9))
        s.close()
        s = _reopen(db_path)
        assert s.daily_stats(*KEY, self.DAY, self.DAY)[self.DAY].avg == 7.0
        s.close()
