from __future__ import annotations

import logging
import sqlite3
from collections import deque
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone

logger = logging.getLogger(__name__)

SeriesKey = tuple[str, str, str]  # (broker_id, topic, json_key)

RAW_RETENTION = timedelta(days=4)       # covers the 72 h sparkline window
HOURLY_RETENTION = timedelta(days=400)  # 12 months of look-back plus margin

# Bounds memory per series if a publisher floods a topic.
MAX_POINTS_PER_SERIES = 100_000
# If flushing keeps failing (disk full, …) drop queued raw points beyond this.
MAX_PENDING_RAW = 100_000

_SCHEMA = """
CREATE TABLE IF NOT EXISTS series (
    id        INTEGER PRIMARY KEY,
    broker_id TEXT NOT NULL,
    topic     TEXT NOT NULL,
    json_key  TEXT NOT NULL,
    UNIQUE (broker_id, topic, json_key)
);
CREATE TABLE IF NOT EXISTS latest (
    series_id INTEGER PRIMARY KEY,
    ts        REAL NOT NULL,
    num       REAL,
    str       TEXT
);
CREATE TABLE IF NOT EXISTS raw (
    series_id INTEGER NOT NULL,
    ts        REAL NOT NULL,
    value     REAL NOT NULL,
    PRIMARY KEY (series_id, ts)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS hourly (
    series_id INTEGER NOT NULL,
    hour      INTEGER NOT NULL,  -- UTC epoch seconds // 3600
    min       REAL NOT NULL,
    max       REAL NOT NULL,
    sum       REAL NOT NULL,
    count     INTEGER NOT NULL,
    PRIMARY KEY (series_id, hour)
) WITHOUT ROWID;
"""


@dataclass
class DayStats:
    """Aggregates of one local calendar day, derived from hourly rollups."""
    min: float
    max: float
    avg: float                     # mean of the hourly means
    hours: dict[int, float] = field(default_factory=dict)  # local hour -> hourly mean


class Store:
    """Value store: RAM for the live view, SQLite for durability and look-back.

    All reads for the normal view (latest, 24 h stats, 72 h window) are served
    from memory. Writes are queued and persisted by flush(), which the app
    calls every few seconds; open() reloads the in-memory state after a
    restart. Only daily_stats() reads from SQLite.
    """

    def __init__(self, path: str) -> None:
        self._path = path
        self._db: sqlite3.Connection | None = None
        self._series_ids: dict[SeriesKey, int] = {}
        self._latest: dict[SeriesKey, tuple[float | str, datetime]] = {}
        self._points: dict[SeriesKey, deque[tuple[float, float]]] = {}
        # Queued writes, persisted by flush()
        self._pending_raw: list[tuple[SeriesKey, float, float]] = []
        self._pending_hourly: dict[tuple[SeriesKey, int], list[float]] = {}
        self._pending_latest: set[SeriesKey] = set()

    # ── lifecycle ────────────────────────────────────────────────────────────

    def open(self) -> None:
        self._db = sqlite3.connect(self._path)
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute("PRAGMA synchronous=NORMAL")
        self._db.executescript(_SCHEMA)
        self.prune()
        self._load()

    def close(self) -> None:
        if self._db is None:
            return
        self.flush()
        self._db.close()
        self._db = None

    def _load(self) -> None:
        assert self._db is not None
        keys_by_id: dict[int, SeriesKey] = {}
        for sid, broker_id, topic, json_key in self._db.execute(
            "SELECT id, broker_id, topic, json_key FROM series"
        ):
            key = (broker_id, topic, json_key)
            self._series_ids[key] = sid
            keys_by_id[sid] = key
        for sid, ts, num, text in self._db.execute("SELECT series_id, ts, num, str FROM latest"):
            value = num if num is not None else text
            self._latest[keys_by_id[sid]] = (value, datetime.fromtimestamp(ts, timezone.utc))
        for sid, ts, value in self._db.execute(
            "SELECT series_id, ts, value FROM raw ORDER BY series_id, ts"
        ):
            self._series_points(keys_by_id[sid]).append((ts, value))
        logger.info("Store opened at %s: %d series, %d recent points",
                    self._path, len(self._series_ids), sum(len(p) for p in self._points.values()))

    def _series_points(self, key: SeriesKey) -> deque[tuple[float, float]]:
        points = self._points.get(key)
        if points is None:
            points = self._points[key] = deque(maxlen=MAX_POINTS_PER_SERIES)
        return points

    # ── writes ───────────────────────────────────────────────────────────────

    def write_value(
        self, broker_id: str, topic: str, json_key: str, value: float, timestamp: datetime,
    ) -> None:
        """Record a numeric value: latest, 72 h window and hourly rollup."""
        key = (broker_id, topic, json_key)
        value = float(value)
        ts = timestamp.timestamp()
        self._latest[key] = (value, timestamp)
        self._pending_latest.add(key)

        points = self._series_points(key)
        points.append((ts, value))
        cutoff = ts - RAW_RETENTION.total_seconds()
        while points and points[0][0] < cutoff:
            points.popleft()
        self._pending_raw.append((key, ts, value))

        bucket = self._pending_hourly.get((key, int(ts // 3600)))
        if bucket is None:
            self._pending_hourly[(key, int(ts // 3600))] = [value, value, value, 1]
        else:
            bucket[0] = min(bucket[0], value)
            bucket[1] = max(bucket[1], value)
            bucket[2] += value
            bucket[3] += 1

    def write_string_value(
        self, broker_id: str, topic: str, json_key: str, value: str, timestamp: datetime,
    ) -> None:
        """Record a non-numeric value. Only the latest one is kept."""
        key = (broker_id, topic, json_key)
        self._latest[key] = (value, timestamp)
        self._pending_latest.add(key)

    def _series_id(self, key: SeriesKey) -> int:
        sid = self._series_ids.get(key)
        if sid is None:
            assert self._db is not None
            self._db.execute(
                "INSERT OR IGNORE INTO series (broker_id, topic, json_key) VALUES (?, ?, ?)", key
            )
            sid = self._db.execute(
                "SELECT id FROM series WHERE broker_id = ? AND topic = ? AND json_key = ?", key
            ).fetchone()[0]
            self._series_ids[key] = sid
        return sid

    def flush(self) -> None:
        """Persist queued writes in a single transaction."""
        if self._db is None or not self._pending_latest:
            return
        try:
            with self._db:
                self._db.executemany(
                    "INSERT OR REPLACE INTO raw (series_id, ts, value) VALUES (?, ?, ?)",
                    [(self._series_id(key), ts, value) for key, ts, value in self._pending_raw],
                )
                self._db.executemany(
                    "INSERT INTO hourly (series_id, hour, min, max, sum, count)"
                    " VALUES (?, ?, ?, ?, ?, ?)"
                    " ON CONFLICT (series_id, hour) DO UPDATE SET"
                    " min = min(min, excluded.min), max = max(max, excluded.max),"
                    " sum = sum + excluded.sum, count = count + excluded.count",
                    [(self._series_id(key), hour, *bucket)
                     for (key, hour), bucket in self._pending_hourly.items()],
                )
                rows = []
                for key in self._pending_latest:
                    value, timestamp = self._latest[key]
                    is_str = isinstance(value, str)
                    rows.append((self._series_id(key), timestamp.timestamp(),
                                 None if is_str else value, value if is_str else None))
                self._db.executemany(
                    "INSERT OR REPLACE INTO latest (series_id, ts, num, str) VALUES (?, ?, ?, ?)",
                    rows,
                )
        except sqlite3.Error:
            # Transaction rolled back; ids cached for rolled-back series rows are gone.
            self._series_ids = {
                (b, t, k): sid for sid, b, t, k in
                self._db.execute("SELECT id, broker_id, topic, json_key FROM series")
            }
            logger.exception("Store flush failed — will retry")
            if len(self._pending_raw) > MAX_PENDING_RAW:
                logger.error("Dropping %d unsaved points", len(self._pending_raw))
                self._pending_raw.clear()
                self._pending_hourly.clear()
            return
        self._pending_raw.clear()
        self._pending_hourly.clear()
        self._pending_latest.clear()

    def prune(self, now: datetime | None = None) -> None:
        """Delete data older than the retention windows."""
        if self._db is None:
            return
        now_ts = (now or datetime.now(timezone.utc)).timestamp()
        with self._db:
            self._db.execute("DELETE FROM raw WHERE ts < ?",
                             (now_ts - RAW_RETENTION.total_seconds(),))
            self._db.execute("DELETE FROM hourly WHERE hour < ?",
                             (int((now_ts - HOURLY_RETENTION.total_seconds()) // 3600),))

    # ── reads for the normal view (memory only) ──────────────────────────────

    def query_last(
        self, broker_id: str, topic: str, json_key: str,
    ) -> tuple[float | str, datetime] | None:
        return self._latest.get((broker_id, topic, json_key))

    def query_minmax(
        self, broker_id: str, topic: str, json_key: str, now: datetime | None = None,
    ) -> tuple[float | None, float | None, float | None]:
        """Return (min_24h, max_24h, ago_24h). Any value is None if no data.

        ago_24h is the last value in the ±30 min window around 24 h back.
        """
        now_ts = (now or datetime.now(timezone.utc)).timestamp()
        day_start = now_ts - 24 * 3600
        ago_start, ago_stop = day_start - 1800, day_start + 1800
        min_val = max_val = ago_val = None
        for ts, value in reversed(self._points.get((broker_id, topic, json_key), ())):
            if ts < ago_start:
                break
            if ts > now_ts:
                continue
            if ts >= day_start:
                min_val = value if min_val is None else min(min_val, value)
                max_val = value if max_val is None else max(max_val, value)
            if ago_val is None and ts < ago_stop:
                ago_val = value
        return (min_val, max_val, ago_val)

    def query_sparkline(
        self, broker_id: str, topic: str, json_key: str, since: datetime,
    ) -> list[tuple[datetime, float]]:
        since_ts = since.timestamp()
        return [
            (datetime.fromtimestamp(ts, timezone.utc), value)
            for ts, value in self._points.get((broker_id, topic, json_key), ())
            if ts >= since_ts
        ]

    # ── look-back (SQLite) ───────────────────────────────────────────────────

    def daily_stats(
        self, broker_id: str, topic: str, json_key: str, first_day: date, last_day: date,
    ) -> dict[date, DayStats]:
        """Per local calendar day aggregates for first_day..last_day inclusive.

        Hourly rollups are stored in UTC and grouped into days here, so the
        day boundaries follow the local timezone including DST changes.
        """
        if self._db is None:
            return {}
        self.flush()
        sid = self._series_ids.get((broker_id, topic, json_key))
        if sid is None:
            return {}
        start = datetime.combine(first_day, datetime.min.time()).astimezone()
        stop = datetime.combine(last_day + timedelta(days=1), datetime.min.time()).astimezone()
        days: dict[date, DayStats] = {}
        for hour, h_min, h_max, h_sum, h_count in self._db.execute(
            "SELECT hour, min, max, sum, count FROM hourly"
            " WHERE series_id = ? AND hour >= ? AND hour < ? ORDER BY hour",
            (sid, int(start.timestamp() // 3600), -(-int(stop.timestamp()) // 3600)),
        ):
            local = datetime.fromtimestamp(hour * 3600, timezone.utc).astimezone()
            day = local.date()
            if not first_day <= day <= last_day:
                continue
            mean = h_sum / h_count
            stats = days.get(day)
            if stats is None:
                stats = days[day] = DayStats(min=h_min, max=h_max, avg=0.0)
            else:
                stats.min = min(stats.min, h_min)
                stats.max = max(stats.max, h_max)
            # On the autumn DST day one local hour occurs twice; keep the later one.
            stats.hours[local.hour] = mean
        for stats in days.values():
            stats.avg = sum(stats.hours.values()) / len(stats.hours)
        return days
