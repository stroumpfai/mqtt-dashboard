from __future__ import annotations

import asyncio
import json
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

# ── Mock influxdb_client before importing influx ─────────────────────────────

_influxdb_client_mock = MagicMock()
_influxdb_client_async_mock = MagicMock()
_influx_client_async_cls = MagicMock()

_write_api_mock = MagicMock()
_write_api_mock.SYNCHRONOUS = MagicMock()

sys.modules["influxdb_client"] = _influxdb_client_mock
sys.modules["influxdb_client.client"] = MagicMock()
sys.modules["influxdb_client.client.influxdb_client_async"] = _influxdb_client_async_mock
sys.modules["influxdb_client.client.write_api"] = _write_api_mock

_influxdb_client_async_mock.InfluxDBClientAsync = _influx_client_async_cls

sys.path.insert(0, str(Path(__file__).parent.parent / "app"))
# Remove any stale mock injected by other test modules (e.g. test_dashboard.py
# sets sys.modules["influx"] = MagicMock() to stub dashboard imports).
sys.modules.pop("influx", None)

from influx import (  # noqa: E402
    InfluxDBConfig,
    InfluxWriter,
    load_influxdb_config,
    open_writer,
    MEASUREMENT,
)


# ── Helpers ───────────────────────────────────────────────────────────────────

def _make_config(**overrides) -> InfluxDBConfig:
    defaults = dict(url="http://localhost:8086", token="tok", org="myorg", bucket="mybucket")
    defaults.update(overrides)
    return InfluxDBConfig(**defaults)


def _make_record(value: float, time: datetime) -> MagicMock:
    record = MagicMock()
    record.get_value.return_value = value
    record.get_time.return_value = time
    return record


def _make_tables(records: list) -> list:
    """Wrap records in a table structure."""
    table = MagicMock()
    table.records = records
    return [table]


def _make_client(query_results: list | None = None) -> MagicMock:
    """Build a minimal InfluxDBClientAsync mock."""
    client = MagicMock()

    write_api_mock = MagicMock()
    write_api_mock.write = AsyncMock()
    client.write_api.return_value = write_api_mock

    # query_api().query() returns list of tables
    query_api_mock = MagicMock()
    if query_results is None:
        query_api_mock.query = AsyncMock(return_value=[])
    else:
        query_api_mock.query = AsyncMock(side_effect=query_results)
    client.query_api.return_value = query_api_mock

    client.ping = AsyncMock(return_value=True)

    # Support use as async context manager (for open_writer)
    client.__aenter__ = AsyncMock(return_value=client)
    client.__aexit__ = AsyncMock(return_value=False)

    return client


# ── Tests: load_influxdb_config ───────────────────────────────────────────────

class TestLoadInfluxDBConfig:
    def test_loads_all_fields(self):
        data = {"url": "http://db:8086", "token": "mytoken", "org": "acme", "bucket": "sensors"}
        with tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False) as f:
            json.dump(data, f)
            path = f.name

        cfg = load_influxdb_config(path)

        assert cfg.url == "http://db:8086"
        assert cfg.token == "mytoken"
        assert cfg.org == "acme"
        assert cfg.bucket == "sensors"

    def test_token_defaults_to_empty_string_when_missing(self):
        data = {"url": "http://db:8086", "org": "acme", "bucket": "sensors"}
        with tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False) as f:
            json.dump(data, f)
            path = f.name

        cfg = load_influxdb_config(path)

        assert cfg.token == ""


# ── Tests: InfluxWriter.write_value ──────────────────────────────────────────

class TestInfluxWriterWriteValue:
    def _run(self, **kwargs):
        client = _make_client()
        writer = InfluxWriter(client, _make_config())

        # Patch influx.Point directly so the test is immune to sys.modules ordering.
        point_mock = MagicMock()
        point_mock.tag.return_value = point_mock
        point_mock.field.return_value = point_mock
        point_mock.time.return_value = point_mock
        point_cls_mock = MagicMock(return_value=point_mock)

        import influx as _influx_module
        ts = datetime(2024, 1, 1, 12, 0, 0, tzinfo=timezone.utc)
        with patch.object(_influx_module, "Point", point_cls_mock):
            asyncio.run(writer.write_value("broker1", "home/temp", "plain", 22.5, ts))
        return client, point_cls_mock, point_mock

    def test_writes_correct_measurement(self):
        _, point_cls_mock, _ = self._run()
        point_cls_mock.assert_called_once_with(MEASUREMENT)
        assert MEASUREMENT == "mqtt_value"

    def test_tags_set_correctly(self):
        _, _, point_mock = self._run()
        tag_calls = {call.args[0]: call.args[1] for call in point_mock.tag.call_args_list}
        assert tag_calls["broker_id"] == "broker1"
        assert tag_calls["topic"] == "home/temp"
        assert tag_calls["json_key"] == "plain"

    def test_value_written_as_float(self):
        _, _, point_mock = self._run()
        field_calls = {call.args[0]: call.args[1] for call in point_mock.field.call_args_list}
        assert isinstance(field_calls["value"], float)
        assert field_calls["value"] == 22.5

    def test_json_key_plain_written_as_is(self):
        _, _, point_mock = self._run()
        tag_calls = {call.args[0]: call.args[1] for call in point_mock.tag.call_args_list}
        assert tag_calls["json_key"] == "plain"

    def test_write_api_called_with_correct_bucket_and_org(self):
        client, _, point_mock = self._run()
        write_api = client.write_api.return_value
        write_api.write.assert_awaited_once()
        call_kwargs = write_api.write.call_args
        assert call_kwargs.kwargs["bucket"] == "mybucket"
        assert call_kwargs.kwargs["org"] == "myorg"


# ── Tests: InfluxWriter.query_last ────────────────────────────────────────────

class TestInfluxWriterQueryLast:
    def test_returns_value_and_timestamp_when_record_exists(self):
        ts = datetime(2024, 6, 1, tzinfo=timezone.utc)
        record = _make_record(42.0, ts)
        client = _make_client(query_results=[_make_tables([record])])
        writer = InfluxWriter(client, _make_config())

        result = asyncio.run(writer.query_last("b1", "t/1", "val"))

        assert result is not None
        assert result[0] == 42.0
        assert result[1] == ts

    def test_returns_none_when_no_records(self):
        # Two query calls: the main query (empty) + the diagnostic broad query (also empty)
        client = _make_client(query_results=[[], []])
        writer = InfluxWriter(client, _make_config())

        result = asyncio.run(writer.query_last("b1", "t/1", "val"))

        assert result is None


# ── Tests: InfluxWriter.query_minmax ─────────────────────────────────────────

class TestInfluxWriterQueryMinmax:
    def test_returns_min_max_ago_when_data_exists(self):
        min_record = _make_record(10.0, datetime(2024, 1, 1, tzinfo=timezone.utc))
        max_record = _make_record(30.0, datetime(2024, 1, 1, tzinfo=timezone.utc))
        ago_record = _make_record(20.0, datetime(2024, 1, 1, tzinfo=timezone.utc))

        client = _make_client(query_results=[
            _make_tables([min_record]),
            _make_tables([max_record]),
            _make_tables([ago_record]),
        ])
        writer = InfluxWriter(client, _make_config())

        min_val, max_val, ago_val = asyncio.run(writer.query_minmax("b1", "t/1", "val"))

        assert min_val == 10.0
        assert max_val == 30.0
        assert ago_val == 20.0

    def test_returns_none_triple_when_no_data(self):
        client = _make_client(query_results=[[], [], []])
        writer = InfluxWriter(client, _make_config())

        result = asyncio.run(writer.query_minmax("b1", "t/1", "val"))

        assert result == (None, None, None)


# ── Tests: InfluxWriter.query_sparkline ──────────────────────────────────────

class TestInfluxWriterQuerySparkline:
    def test_returns_list_of_time_value_tuples(self):
        t1 = datetime(2024, 1, 1, 10, tzinfo=timezone.utc)
        t2 = datetime(2024, 1, 1, 11, tzinfo=timezone.utc)
        records = [_make_record(1.0, t1), _make_record(2.0, t2)]
        client = _make_client(query_results=[_make_tables(records)])
        writer = InfluxWriter(client, _make_config())

        result = asyncio.run(writer.query_sparkline("b1", "t/1", "val"))

        assert result == [(t1, 1.0), (t2, 2.0)]

    def test_returns_empty_list_when_no_data(self):
        client = _make_client(query_results=[[]])
        writer = InfluxWriter(client, _make_config())

        result = asyncio.run(writer.query_sparkline("b1", "t/1", "val"))

        assert result == []


# ── Tests: InfluxWriter.health_check ─────────────────────────────────────────

class TestInfluxWriterHealthCheck:
    def test_returns_true_when_ping_succeeds(self):
        client = _make_client()
        client.ping = AsyncMock(return_value=True)
        writer = InfluxWriter(client, _make_config())

        assert asyncio.run(writer.health_check()) is True

    def test_returns_false_when_ping_raises(self):
        client = _make_client()
        client.ping = AsyncMock(side_effect=ConnectionError("unreachable"))
        writer = InfluxWriter(client, _make_config())

        assert asyncio.run(writer.health_check()) is False


# ── Tests: open_writer ────────────────────────────────────────────────────────

class TestOpenWriter:
    def test_yields_influx_writer_instance(self):
        client = _make_client()
        _influx_client_async_cls.return_value = client
        config = _make_config()

        async def _run():
            async with open_writer(config) as writer:
                assert isinstance(writer, InfluxWriter)

        asyncio.run(_run())

    def test_closes_client_on_exit(self):
        client = _make_client()
        _influx_client_async_cls.return_value = client
        config = _make_config()

        async def _run():
            async with open_writer(config) as _:
                pass

        asyncio.run(_run())
        client.__aexit__.assert_awaited_once()
