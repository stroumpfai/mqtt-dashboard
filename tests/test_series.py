"""Series: several sensors shown as one, successive (replacement) or parallel (merge)."""
from __future__ import annotations

import asyncio
import json
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

# Mock what is not needed before importing anything that depends on it.
for _name in ("nicegui", "aiomqtt"):
    if _name not in sys.modules:
        sys.modules[_name] = MagicMock()

sys.path.insert(0, str(Path(__file__).parent.parent / "app"))

from config import SERIES_BROKER_ID, SeriesConfig, SourceConfig, load_config  # noqa: E402
import mqtt_manager  # noqa: E402
from mqtt_manager import _build_broker_topic_maps  # noqa: E402
from store import Store  # noqa: E402
from ui.dashboard import HistoryTarget  # noqa: E402
from ui.history import AVERAGE, DAY_FORMAT, HistoryDialog, replacement_marks  # noqa: E402

NOW = datetime(2026, 6, 15, 12, 0, 0, tzinfo=timezone.utc)
OLD, NEW = ("b", "t/old", "plain"), ("b", "t/new", "plain")
A, B = ("b", "t/a", "plain"), ("b", "t/b", "plain")
KEY = (SERIES_BROKER_ID, "s", "plain")


def _ago(**kwargs) -> datetime:
    return NOW - timedelta(**kwargs)


@pytest.fixture
def make_store(tmp_path):
    stores = []

    def _make(*sources: SourceConfig, stale_after: int | None = None) -> Store:
        store = Store(str(tmp_path / "test.db"), [SeriesConfig("s", list(sources), stale_after)])
        store.open()
        stores.append(store)
        return store

    yield _make
    for store in stores:
        store.close()


@pytest.fixture
def replaced(make_store):
    return make_store(SourceConfig("b", "t/old", replaced=True), SourceConfig("b", "t/new"))


@pytest.fixture
def merged(make_store):
    return make_store(SourceConfig("b", "t/a"), SourceConfig("b", "t/b"), stale_after=1800)


# ── replacement ───────────────────────────────────────────────────────────────

class TestReplacementLive:
    def test_no_data(self, replaced):
        assert replaced.query_last(*KEY, NOW) is None
        assert replaced.query_minmax(*KEY, NOW) == (None, None, None)

    def test_old_value_shown_until_the_new_sensor_sends(self, replaced):
        replaced.write_value(*OLD, 10.0, _ago(hours=2))
        assert replaced.query_last(*KEY, NOW) == (10.0, _ago(hours=2))
        replaced.write_value(*NEW, 21.0, _ago(hours=1))
        assert replaced.query_last(*KEY, NOW) == (21.0, _ago(hours=1))

    def test_minmax_spans_both_sensors(self, replaced):
        replaced.write_value(*OLD, 5.0, _ago(hours=24))
        replaced.write_value(*OLD, 1.0, _ago(hours=20))
        replaced.write_value(*NEW, 9.0, _ago(hours=1))
        assert replaced.query_minmax(*KEY, NOW) == (1.0, 9.0, 5.0)

    def test_sparkline_continues_without_mixing_in_the_old_value(self, replaced):
        replaced.write_value(*OLD, 10.0, _ago(minutes=20))
        replaced.write_value(*NEW, 20.0, _ago(minutes=10))
        points = replaced.query_sparkline(*KEY, _ago(hours=1))
        assert points == [(_ago(minutes=20), 10.0), (_ago(minutes=10), 20.0)]

    def test_sparkline_is_the_mean_while_both_sensors_send(self, replaced):
        """The old sensor counts until its last reading, then drops out at once."""
        replaced.write_value(*OLD, 10.0, _ago(minutes=30))
        replaced.write_value(*NEW, 20.0, _ago(minutes=20))
        replaced.write_value(*OLD, 12.0, _ago(minutes=10))
        replaced.write_value(*NEW, 22.0, _ago(minutes=5))
        assert [v for _, v in replaced.query_sparkline(*KEY, _ago(hours=1))] == [10.0, 15.0, 16.0, 22.0]

    def test_sensor_and_a_series_of_only_that_sensor_read_the_same(self, make_store):
        store = make_store(SourceConfig("b", "t/a"))
        store.write_value(*A, 10.0, _ago(hours=30))
        store.write_value(*A, 12.5, _ago(hours=24))
        store.write_value(*A, 11.0, _ago(minutes=5))
        today = NOW.astimezone().date()
        for read, args in (
            (store.query_last, (NOW,)), (store.query_minmax, (NOW,)), (store.query_sparkline, (_ago(hours=72),)),
            (store.daily_stats, (today - timedelta(days=2), today)), (store.replacement_days, (NOW,)),
        ):
            assert read(*A, *args) == read(*KEY, *args), read.__name__
        assert store.query_last(*A, NOW) == (11.0, _ago(minutes=5))

    def test_sensors_stay_readable_on_their_own(self, replaced):
        replaced.write_value(*OLD, 10.0, _ago(hours=2))
        replaced.write_value(*NEW, 21.0, NOW)
        assert replaced.query_last(*OLD) == (10.0, _ago(hours=2))


class TestLimits:
    def test_moved_sensor_does_not_leak_into_the_series(self, make_store):
        cut = _ago(hours=5).timestamp()
        store = make_store(SourceConfig("b", "t/old", until=cut), SourceConfig("b", "t/new"))
        store.write_value(*OLD, 10.0, _ago(hours=6))
        store.write_value(*OLD, 99.0, _ago(hours=1))
        assert store.query_last(*KEY, NOW) == (10.0, _ago(hours=6))
        assert store.query_minmax(*KEY, NOW)[:2] == (10.0, 10.0)
        assert [v for _, v in store.query_sparkline(*KEY, _ago(days=1))] == [10.0]

    def test_old_value_survives_a_sensor_that_kept_sending_for_days(self, make_store):
        """The readings before 'until' have left the window in memory; the last hour is shown."""
        cut = _ago(days=6).replace(minute=0)
        store = make_store(SourceConfig("b", "t/old", until=cut.timestamp()), SourceConfig("b", "t/new"))
        hour = cut - timedelta(hours=1)
        store.write_value(*OLD, 10.0, hour + timedelta(minutes=10))
        store.write_value(*OLD, 11.0, hour + timedelta(minutes=40))
        store.write_value(*OLD, 99.0, _ago(hours=1))
        assert store.query_last(*KEY, NOW) == (10.5, hour)
        store.write_value(*OLD, 98.0, _ago(minutes=5))  # still outside: no new look-up needed
        assert store.query_last(*KEY, NOW) == (10.5, hour)
        store.write_value(*NEW, 21.0, _ago(minutes=1))
        assert store.query_last(*KEY, NOW) == (21.0, _ago(minutes=1))

    def test_last_hour_is_looked_up_again_after_a_reading_within_the_limits(self, make_store):
        cut = (NOW + timedelta(hours=2)).replace(minute=0).timestamp()
        start = _ago(days=3).replace(minute=0)
        store = make_store(SourceConfig("b", "t/a", start=start.timestamp(), until=cut))
        store.write_value(*A, 1.0, start - timedelta(hours=1))
        assert store.query_last(*KEY, NOW) is None
        store.write_value(*A, 2.0, start + timedelta(minutes=30))
        store.write_value(*A, 3.0, start + timedelta(days=9))  # past 'until'; pushes 2.0 out of memory
        assert store.query_last(*KEY, NOW) == (2.0, start)

    def test_from_is_inclusive_and_until_exclusive(self, make_store):
        start, until = _ago(hours=3), _ago(hours=1)
        store = make_store(SourceConfig("b", "t/a", start=start.timestamp(), until=until.timestamp()))
        for ts, value in ((start - timedelta(seconds=1), 1.0), (start, 2.0),
                          (until - timedelta(seconds=1), 3.0), (until, 4.0)):
            store.write_value(*A, value, ts)
        assert [v for _, v in store.query_sparkline(*KEY, _ago(days=1))] == [2.0, 3.0]
        local_day = start.astimezone().date()
        stats = store.daily_stats(*KEY, local_day, local_day)[local_day]
        assert (stats.min, stats.max) == (2.0, 3.0)


# ── merge ─────────────────────────────────────────────────────────────────────

class TestMergeLive:
    def test_mean_with_the_newest_time(self, merged):
        merged.write_value(*A, 20.0, _ago(minutes=10))
        merged.write_value(*B, 22.0, _ago(minutes=5))
        assert merged.query_last(*KEY, NOW) == (21.0, _ago(minutes=5))

    def test_mean_has_no_float_noise(self, merged):
        merged.write_value(*A, 21.1, NOW)
        merged.write_value(*B, 21.2, NOW)
        assert merged.query_last(*KEY, NOW)[0] == 21.15

    def test_silent_sensor_is_left_out(self, merged):
        merged.write_value(*A, 20.0, _ago(minutes=31))
        merged.write_value(*B, 22.0, _ago(minutes=5))
        assert merged.query_last(*KEY, NOW) == (22.0, _ago(minutes=5))

    def test_all_silent_shows_the_most_recent(self, merged):
        merged.write_value(*A, 20.0, _ago(hours=3))
        merged.write_value(*B, 22.0, _ago(hours=2))
        assert merged.query_last(*KEY, NOW) == (22.0, _ago(hours=2))

    def test_text_is_not_averaged(self, merged):
        merged.write_string_value(*A, "low", _ago(minutes=10))
        merged.write_string_value(*B, "good", _ago(minutes=5))
        assert merged.query_last(*KEY, NOW) == ("good", _ago(minutes=5))

    def test_minmax_are_extremes_over_all_sensors(self, merged):
        merged.write_value(*A, 10.0, _ago(minutes=10))
        merged.write_value(*B, 30.0, _ago(minutes=5))
        assert merged.query_minmax(*KEY, NOW)[:2] == (10.0, 30.0)

    def test_24h_ago_is_the_mean_at_that_time(self, merged):
        merged.write_value(*A, 10.0, _ago(hours=24, minutes=10))
        merged.write_value(*B, 20.0, _ago(hours=24, minutes=5))
        merged.write_value(*A, 30.0, _ago(hours=1))
        assert merged.query_minmax(*KEY, NOW)[2] == 15.0

    def test_24h_ago_leaves_out_a_sensor_that_was_silent_then(self, merged):
        merged.write_value(*A, 10.0, _ago(hours=25))
        merged.write_value(*B, 20.0, _ago(hours=24))
        assert merged.query_minmax(*KEY, NOW)[2] == 20.0

    def test_sensors_on_different_brokers(self, make_store):
        store = make_store(SourceConfig("b1", "t/a"), SourceConfig("b2", "t/a"), stale_after=1800)
        store.write_value("b1", "t/a", "plain", 20.0, _ago(minutes=10))
        store.write_value("b2", "t/a", "plain", 22.0, _ago(minutes=5))
        assert store.query_last(*KEY, NOW) == (21.0, _ago(minutes=5))
        assert store.series_of("b2", "t/a") == [KEY[:2]]
        assert store.series_of("b3", "t/a") == []

    def test_sparkline_is_the_running_mean(self, merged):
        merged.write_value(*A, 20.0, _ago(minutes=50))
        merged.write_value(*B, 22.0, _ago(minutes=40))
        merged.write_value(*B, 24.0, _ago(minutes=10))  # A is stale by now
        assert [v for _, v in merged.query_sparkline(*KEY, _ago(hours=1))] == [20.0, 21.0, 24.0]

    def test_sparkline_counts_readings_just_before_its_start(self, merged):
        merged.write_value(*A, 20.0, _ago(minutes=70))
        merged.write_value(*B, 22.0, _ago(minutes=50))
        assert merged.query_sparkline(*KEY, _ago(hours=1)) == [(_ago(minutes=50), 21.0)]


# ── look-back ─────────────────────────────────────────────────────────────────

DAY = date(2026, 3, 10)


def _local(day: date, hour: int, minute: int = 0) -> datetime:
    return datetime(day.year, day.month, day.day, hour, minute).astimezone()


class TestLookBack:
    def test_history_continues_across_the_replacement(self, replaced):
        next_day = DAY + timedelta(days=1)
        replaced.write_value(*OLD, 5.0, _local(DAY, 10))
        replaced.write_value(*NEW, 7.0, _local(next_day, 10))
        days = replaced.daily_stats(*KEY, DAY, next_day)
        assert (days[DAY].avg, days[next_day].avg) == (5.0, 7.0)

    def test_busy_sensor_does_not_weigh_more(self, merged):
        for minute in range(10):
            merged.write_value(*A, 20.0, _local(DAY, 8, minute))
        merged.write_value(*B, 10.0, _local(DAY, 8, 30))
        stats = merged.daily_stats(*KEY, DAY, DAY)[DAY]
        assert (stats.min, stats.max) == (10.0, 20.0)
        assert stats.avg == pytest.approx(15.0)
        assert stats.hours == {8: pytest.approx(15.0)}

    def test_replacement_day_is_the_last_day_with_data(self, replaced):
        replaced.write_value(*OLD, 5.0, _local(DAY - timedelta(days=1), 10))
        replaced.write_value(*OLD, 5.0, _local(DAY, 10))
        assert replaced.replacement_days(*KEY, NOW) == [DAY]

    def test_replacement_day_is_until_when_given(self, make_store):
        store = make_store(SourceConfig("b", "t/old", until=_local(DAY, 0).timestamp()))
        store.write_value(*OLD, 5.0, _local(DAY - timedelta(days=3), 10))
        assert store.replacement_days(*KEY, NOW) == [DAY]

    def test_no_replacement_day_without_data_or_series(self, replaced):
        assert replaced.replacement_days(*KEY, NOW) == []
        assert replaced.replacement_days(*OLD, NOW) == []

    def test_chart_gets_the_replacement_mark(self, replaced):
        yesterday = date.today() - timedelta(days=1)
        replaced.write_value(*OLD, 5.0, _local(yesterday, 10))
        dialog = HistoryDialog.__new__(HistoryDialog)  # without building the NiceGUI elements
        dialog._store, dialog._day, dialog._empty = replaced, None, MagicMock()
        dialog._target = HistoryTarget(KEY, "Area", "Temp", None, None)
        dialog._range, dialog._mode = MagicMock(value="1 month"), MagicMock(value=AVERAGE)
        options = {"tooltip": {}, "xAxis": {}, "yAxis": {}, "series": [{}, {}, {}, {}]}
        dialog._chart = MagicMock(options=options)
        dialog._refresh_chart()
        marks = options["series"][0]["markLine"]["data"]
        assert yesterday.strftime(DAY_FORMAT) in [mark.get("xAxis") for mark in marks]

    def test_marks_only_inside_the_chart(self):
        marks = replacement_marks([date(2026, 1, 1), DAY], date(2026, 3, 1), date(2026, 3, 31))
        assert [m["xAxis"] for m in marks] == ["10.03.26"]


# ── config ────────────────────────────────────────────────────────────────────

def _source(topic: str, **overrides) -> dict:
    return {"broker_id": "b", "topic": topic, **overrides}


@pytest.fixture
def load(tmp_path):
    def _load(sources: list, cards: list | None = None, series: list | None = None, **fields):
        path = tmp_path / "config.json"
        path.write_text(json.dumps({
            "brokers": [{"id": "b", "name": "B", "host": "localhost"}],
            "series": series or [{"id": "s", "sources": sources, **fields}],
            "tabs": [{"name": "T", "areas": [{"name": "A", "topics": (
                [{"series": "s", "label": "Temp"}] if cards is None else cards
            )}]}],
        }))
        return load_config(str(path))
    return _load


class TestConfig:
    def test_card_gets_the_key_and_stale_after_of_the_series(self, load):
        cfg = load([_source("t/a"), _source("t/b")], stale_after=60)
        card = cfg.tabs[0].areas[0].topics[0]
        assert (card.broker_id, card.topic, card.decoder) == (SERIES_BROKER_ID, "s", "plain")
        assert (card.series, card.stale_after, card.label) == (cfg.series[0], 60, "Temp")

    def test_limits_are_local_and_rounded_down_to_the_hour(self, load):
        source = load([_source("t/a", **{"from": "2026-02-10", "until": "2026-03-10 14:45"})]).series[0].sources[0]
        assert source.start == datetime(2026, 2, 10).astimezone().timestamp()
        assert source.until == datetime(2026, 3, 10, 14).astimezone().timestamp()

    @pytest.mark.parametrize("sources, match", [
        ([], "'sources'"),
        ([_source("t/a", broker_id="x")], "Unknown broker_id"),
        ([_source("t/a"), _source("t/a")], "listed twice"),
        ([_source("t/a"), _source("t/b")], "'stale_after' is required"),
        ([_source("t/a", until="10.02.2026")], "'until'"),
        ([_source("t/a", **{"from": "2026-03-10", "until": "2026-03-10 00:30"})], "'from' must be before"),
        ([_source("t/a", replaced="yes")], "'replaced'"),
        ([_source("t/a", json_key="")], "'json_key'"),
    ])
    def test_invalid_sources(self, load, sources, match):
        with pytest.raises(ValueError, match=match):
            load(sources)

    def test_replaced_source_needs_no_stale_after(self, load):
        load([_source("t/old", replaced=True), _source("t/new")])

    def test_source_with_a_past_until_needs_no_stale_after(self, load):
        load([_source("t/old", until="2026-01-10"), _source("t/new")])
        with pytest.raises(ValueError, match="'stale_after' is required"):
            load([_source("t/old", until="2999-01-10"), _source("t/new")])

    def test_sources_on_different_brokers_are_subscribed_on_each(self, tmp_path):
        path = tmp_path / "config.json"
        path.write_text(json.dumps({
            "brokers": [{"id": "b1", "name": "B1", "host": "h1"}, {"id": "b2", "name": "B2", "host": "h2"}],
            "series": [{"id": "s", "stale_after": 60, "sources": [
                {"broker_id": "b1", "topic": "t/a"}, {"broker_id": "b2", "topic": "t/b"},
            ]}],
            "tabs": [{"name": "T", "areas": [{"name": "A", "topics": [{"series": "s"}]}]}],
        }))
        cfg = load_config(str(path))
        topics = _build_broker_topic_maps(cfg.brokers, cfg.tabs)
        assert {broker: list(found) for broker, found in topics.items()} == {"b1": ["t/a"], "b2": ["t/b"]}

    def test_duplicate_id(self, load):
        one = {"id": "s", "sources": [_source("t/a")]}
        with pytest.raises(ValueError, match="Duplicate series"):
            load([], series=[one, one])

    def test_unknown_series_on_card(self, load):
        with pytest.raises(ValueError, match="Unknown series"):
            load([_source("t/a")], cards=[{"series": "other"}])

    @pytest.mark.parametrize("field, value", [
        ("broker_id", "b"), ("topic", "t/a"), ("decoder", "plain"), ("values", []), ("stale_after", 60),
    ])
    def test_fields_not_allowed_with_series(self, load, field, value):
        with pytest.raises(ValueError, match="cannot be combined"):
            load([_source("t/a")], cards=[{"series": "s", field: value}])

    def test_replaced_source_still_in_use_needs_until(self, load):
        cards = [{"series": "s"}, {"broker_id": "b", "topic": "t/old"}]
        with pytest.raises(ValueError, match="Add 'until'"):
            load([_source("t/old", replaced=True), _source("t/new")], cards=cards)
        load([_source("t/old", until="2026-01-10"), _source("t/new")], cards=cards)

    def test_topic_used_as_plain_and_json(self, load):
        with pytest.raises(ValueError, match="both as plain and as JSON"):
            load([_source("t/a", json_key="temp")], cards=[{"series": "s"}, {"broker_id": "b", "topic": "t/a"}])

    def test_unused_series_warns(self, load, caplog):
        load([_source("t/a")], cards=[])
        assert "not used by any card" in caplog.text

    def test_unused_series_is_not_active(self, load):
        """It is not subscribed, so it cannot clash with what is (rules 6 and 7)."""
        unused = {"id": "unused", "stale_after": 60, "sources": [_source("t/old"), _source("t/env")]}
        shown = {"id": "s", "sources": [_source("t/old", replaced=True), _source("t/new")]}
        cards = [
            {"series": "s"},
            {"broker_id": "b", "topic": "t/env", "decoder": "json", "values": [{"json_key": "temp", "label": "T"}]},
        ]
        load([], cards=cards, series=[unused, shown])

    def test_replaced_source_of_an_unused_series_still_needs_until(self, load):
        with pytest.raises(ValueError, match="Add 'until'"):
            load([_source("t/old", replaced=True)], cards=[{"broker_id": "b", "topic": "t/old"}])


# ── subscriptions ─────────────────────────────────────────────────────────────

class TestSubscriptions:
    def test_only_active_sources_are_subscribed(self, load):
        cfg = load([
            _source("t/replaced", replaced=True), _source("t/ended", until="2026-01-10"), _source("t/new"),
        ])
        topics = _build_broker_topic_maps(cfg.brokers, cfg.tabs)["b"]
        assert list(topics) == ["t/new"]

    def test_source_is_unsubscribed_when_until_passes_while_running(self, load, monkeypatch):
        cfg = load([_source("t/old", until="2026-03-10"), _source("t/new")], stale_after=60)
        until = cfg.series[0].sources[0].until
        clock = [until - 10]
        monkeypatch.setattr(mqtt_manager.time, "time", lambda: clock[0])
        tasks = []
        monkeypatch.setattr(mqtt_manager.asyncio, "create_task", lambda coro, **_: tasks.append(coro) or MagicMock())
        monkeypatch.setattr(mqtt_manager, "_broker_tasks", [])
        captured = {}

        async def fake_run_broker(broker, topic_map, store, subscribers, **kwargs):
            captured.update(kwargs, topic_map=topic_map)

        monkeypatch.setattr(mqtt_manager, "run_broker", fake_run_broker)
        store = MagicMock()
        mqtt_manager.start_all(cfg.brokers, cfg.tabs, store, [])
        asyncio.run(tasks[0])
        topic_map = captured.pop("topic_map")
        assert list(topic_map) == ["t/old", "t/new"]

        def message(topic: str) -> MagicMock:
            return MagicMock(topic=topic, payload=b"1.5")

        async def messages():
            yield message("t/old")   # before 'until': stored
            clock[0] = until + 1
            yield message("t/old")   # after: dropped, and the topic is unsubscribed
            yield message("t/new")

        client = MagicMock(subscribe=AsyncMock(), unsubscribe=AsyncMock(), messages=messages())
        asyncio.run(mqtt_manager._run_message_loop(cfg.brokers[0], topic_map, client, store, [], **captured))

        assert [call.args[1] for call in store.write_value.call_args_list] == ["t/old", "t/new"]
        client.unsubscribe.assert_awaited_once_with("t/old")
        assert list(topic_map) == ["t/new"]

    def test_topics_are_not_rebuilt_without_an_until(self, load, monkeypatch):
        cfg = load([_source("t/old", replaced=True), _source("t/new")])
        tasks = []
        monkeypatch.setattr(mqtt_manager.asyncio, "create_task", lambda coro, **_: tasks.append(coro) or MagicMock())
        monkeypatch.setattr(mqtt_manager, "_broker_tasks", [])
        run_broker = MagicMock()
        monkeypatch.setattr(mqtt_manager, "run_broker", run_broker)
        mqtt_manager.start_all(cfg.brokers, cfg.tabs, MagicMock(), [])
        assert run_broker.call_args.kwargs == {"current_topics": None, "ends": []}

    def test_json_source_joins_the_values_of_a_card(self, load):
        cards = [
            {"series": "s"},
            {"broker_id": "b", "topic": "t/a", "decoder": "json", "values": [{"json_key": "bat", "label": "Bat"}]},
        ]
        cfg = load([_source("t/a", json_key="temp")], cards=cards)
        topic = _build_broker_topic_maps(cfg.brokers, cfg.tabs)["b"]["t/a"]
        assert (topic.decoder, [v.json_key for v in topic.values]) == ("json", ["temp", "bat"])

    def test_message_topic_leads_to_the_series(self, merged):
        assert merged.series_of("b", "t/a") == [(SERIES_BROKER_ID, "s")]
        assert merged.series_of("b", "t/other") == []
