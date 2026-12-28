from __future__ import annotations

import heapq
import logging
import sqlite3
from collections import deque
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone

from config import SeriesConfig, SourceConfig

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


def _mean(values: list[float]) -> float:
    """Mean of several sensors, rounded so that 21.349999999999998 is not displayed."""
    return values[0] if len(values) == 1 else round(sum(values) / len(values), 2)


class Store:
    """Value store: RAM for the live view, SQLite for durability and look-back.

    All reads for the normal view (latest, 24 h stats, 72 h window) are served
    from memory. Writes are queued and persisted by flush(), which the app
    calls every few seconds; open() reloads the in-memory state after a
    restart. Only the look-back methods read from SQLite.

    Values are always stored per sensor. The configured series combine several
    sensors when reading: the read methods accept the key of a series in place
    of the key of a sensor.
    """

    def __init__(self, path: str, series: list[SeriesConfig] | None = None) -> None:
        self._path = path
        self._combined: dict[SeriesKey, SeriesConfig] = {s.key: s for s in series or []}
        self._db: sqlite3.Connection | None = None
        self._series_ids: dict[SeriesKey, int] = {}
        self._latest: dict[SeriesKey, tuple[float | str, datetime]] = {}
        self._points: dict[SeriesKey, deque[tuple[float, float]]] = {}
        # Sources with a from / until limit, by the key of their sensor, and their last
        # reading within it once that is older than the window in memory.
        self._limited: dict[SeriesKey, list[SourceConfig]] = {}
        for s in series or []:
            for source in s.sources:
                if source.start is not None or source.until is not None:
                    self._limited.setdefault(source.key, []).append(source)
        self._older: dict[tuple[SeriesKey, float | None, float | None], tuple[float, datetime] | None] = {}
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
        for source in self._limited.get(key, ()):
            if source.includes(ts):
                self._older.pop((key, source.start, source.until), None)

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

    def series_of(self, broker_id: str, topic: str) -> list[tuple[str, str]]:
        """Return (broker_id, topic) of the keys of all series this topic is a source of."""
        return [
            key[:2] for key, series in self._combined.items()
            if any((s.broker_id, s.topic) == (broker_id, topic) for s in series.sources)
        ]

    def _series_for(self, key: SeriesKey) -> SeriesConfig:
        """The configured series of this key, or else the sensor of this key as
        a series of its own, so that both are read in the same way."""
        return self._combined.get(key) or SeriesConfig(key[1], [SourceConfig(*key)])

    def query_last(
        self, broker_id: str, topic: str, json_key: str, now: datetime | None = None,
    ) -> tuple[float | str, datetime] | None:
        """Return the latest value and its time; for a series, the mean of its
        sensors that are not stale and the time of the newest reading."""
        series = self._series_for((broker_id, topic, json_key))
        now = now or datetime.now(timezone.utc)
        active, ended = [], []
        for source in series.sources:
            reading = self._last_included(source)
            if reading is not None:
                (ended if source.ended(now.timestamp()) else active).append(reading)
        # A replaced sensor only counts until its successor has sent something.
        readings = active or ended
        if not readings:
            return None
        newest = max(readings, key=lambda r: r[1])
        if isinstance(newest[0], str) or not active:
            return newest
        fresh = [
            value for value, ts in active
            if not isinstance(value, str)
            and (series.stale_after is None or (now - ts).total_seconds() <= series.stale_after)
        ]
        return (_mean(fresh), newest[1]) if fresh else newest

    def _last_included(self, source: SourceConfig) -> tuple[float | str, datetime] | None:
        """The latest reading of a source within its from / until limits."""
        latest = self._latest.get(source.key)
        if latest is None or source.includes(latest[1].timestamp()):
            return latest
        for ts, value in reversed(self._points.get(source.key, ())):
            if source.includes(ts):
                return value, datetime.fromtimestamp(ts, timezone.utc)
        return self._last_included_hour(source)

    def _last_included_hour(self, source: SourceConfig) -> tuple[float, datetime] | None:
        """The mean and start of the last stored hour of a source within its limits.

        Only needed when the sensor kept sending after 'until' for longer than
        the window in memory: the single readings are gone by then. Read from
        SQLite once and kept until the source gets a new reading within its limits.
        """
        cache_key = (source.key, source.start, source.until)
        if cache_key in self._older or self._db is None:
            return self._older.get(cache_key)
        self.flush()
        row = self._db.execute(
            "SELECT hour, sum / count FROM hourly WHERE series_id = ? AND hour >= ? AND hour < ?"
            " ORDER BY hour DESC LIMIT 1",
            (self._series_ids.get(source.key),
             -1 if source.start is None else source.start // 3600,
             float("inf") if source.until is None else source.until // 3600),
        ).fetchone()
        reading = row and (round(row[1], 2), datetime.fromtimestamp(row[0] * 3600, timezone.utc))
        self._older[cache_key] = reading
        return reading

    def _combined_points(
        self, series: SeriesConfig, since_ts: float, now_ts: float,
    ) -> Iterator[tuple[float, float]]:
        """The curve of a series: at each reading of any sensor, the mean of the
        last reading of every sensor that is not stale at that moment."""
        stale_after = series.stale_after
        first_ts = since_ts - (stale_after or 0)  # readings that still count at since_ts
        points = [
            [(ts, i, value) for ts, value in self._points.get(source.key, ())
             if ts >= first_ts and source.includes(ts)]
            for i, source in enumerate(series.sources)
        ]
        # An ended sensor stops counting right after its last reading.
        end_ts = {
            i: points[i][-1][0] for i, source in enumerate(series.sources)
            if points[i] and source.ended(now_ts)
        }
        can_drop_out = stale_after is not None or bool(end_ts)
        last: dict[int, tuple[float, float]] = {}
        for ts, i, value in heapq.merge(*points):
            last[i] = (ts, value)
            if can_drop_out:
                last = {
                    j: reading for j, reading in last.items()
                    if ts <= end_ts.get(j, ts) and (stale_after is None or ts - reading[0] <= stale_after)
                }
            if ts >= since_ts:
                yield ts, _mean([v for _, v in last.values()])

    def query_minmax(
        self, broker_id: str, topic: str, json_key: str, now: datetime | None = None,
    ) -> tuple[float | None, float | None, float | None]:
        """Return (min_24h, max_24h, ago_24h). Any value is None if no data.

        ago_24h is the last value in the ±30 min window around 24 h back. For a
        series, min and max are the extremes over the readings of all sensors.
        """
        now_ts = (now or datetime.now(timezone.utc)).timestamp()
        day_start = now_ts - 24 * 3600
        ago_start, ago_stop = day_start - 1800, day_start + 1800
        # The only read that treats a single sensor on its own: it runs for every
        # card on every message, and the loop below stops after 25 hours where
        # the series path walks the whole window in memory.
        series = self._combined.get((broker_id, topic, json_key))
        if series is not None:
            values = [
                value for source in series.sources
                for ts, value in self._points.get(source.key, ())
                if day_start <= ts <= now_ts and source.includes(ts)
            ]
            ago = [v for ts, v in self._combined_points(series, ago_start, now_ts) if ts < ago_stop]
            return (min(values, default=None), max(values, default=None), ago[-1] if ago else None)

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
        series = self._series_for((broker_id, topic, json_key))
        points = self._combined_points(series, since.timestamp(), datetime.now(timezone.utc).timestamp())
        return [(datetime.fromtimestamp(ts, timezone.utc), value) for ts, value in points]

    # ── look-back (SQLite) ───────────────────────────────────────────────────

    def daily_stats(
        self, broker_id: str, topic: str, json_key: str, first_day: date, last_day: date,
    ) -> dict[date, DayStats]:
        """Per local calendar day aggregates for first_day..last_day inclusive.

        Hourly rollups are stored in UTC and grouped into days here, so the
        day boundaries follow the local timezone including DST changes. For a
        series, the mean of an hour is the mean of the sensors' hourly means,
        so a sensor that sends more often does not weigh more.
        """
        if self._db is None:
            return {}
        self.flush()
        sources = self._series_for((broker_id, topic, json_key)).sources
        start = datetime.combine(first_day, datetime.min.time()).astimezone()
        stop = datetime.combine(last_day + timedelta(days=1), datetime.min.time()).astimezone()
        # UTC hour -> (min, max, mean) of each source that has data for it
        hours: dict[int, list[tuple[float, float, float]]] = {}
        for source in sources:
            for hour, h_min, h_max, h_sum, h_count in self._db.execute(
                "SELECT hour, min, max, sum, count FROM hourly"
                " WHERE series_id = ? AND hour >= ? AND hour < ?",
                (self._series_ids.get(source.key), int(start.timestamp() // 3600),
                 -(-int(stop.timestamp()) // 3600)),
            ):
                if source.includes(hour * 3600):
                    hours.setdefault(hour, []).append((h_min, h_max, h_sum / h_count))
        days: dict[date, DayStats] = {}
        for hour, parts in sorted(hours.items()):
            local = datetime.fromtimestamp(hour * 3600, timezone.utc).astimezone()
            day = local.date()
            if not first_day <= day <= last_day:
                continue
            h_min = min(p[0] for p in parts)
            h_max = max(p[1] for p in parts)
            mean = sum(p[2] for p in parts) / len(parts)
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

    def replacement_days(
        self, broker_id: str, topic: str, json_key: str, now: datetime | None = None,
    ) -> list[date]:
        """Local days on which a sensor of this series was replaced: the day of
        'until', or else of the last stored value. Empty if it is not a series."""
        series = self._series_for((broker_id, topic, json_key))
        if self._db is None:
            return []
        self.flush()
        now_ts = (now or datetime.now(timezone.utc)).timestamp()
        days = set()
        for source in series.sources:
            if not source.ended(now_ts):
                continue
            hours = [
                hour for (hour,) in self._db.execute(
                    "SELECT hour FROM hourly WHERE series_id = ?", (self._series_ids.get(source.key),)
                ) if source.includes(hour * 3600)
            ]
            if hours:
                ts = source.until if source.until is not None else max(hours) * 3600
                days.add(datetime.fromtimestamp(ts).date())
        return sorted(days)
