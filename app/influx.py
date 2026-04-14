from __future__ import annotations

import asyncio
import json
import logging

logger = logging.getLogger(__name__)
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime
from typing import AsyncGenerator

from influxdb_client import Point
from influxdb_client.client.influxdb_client_async import InfluxDBClientAsync

MEASUREMENT = "mqtt_value"


def _fq(s: str) -> str:
    """Escape a string for safe embedding in a Flux double-quoted string literal."""
    return s.replace("\\", "\\\\").replace('"', '\\"')


@dataclass
class InfluxDBConfig:
    url: str
    token: str
    org: str
    bucket: str


def load_influxdb_config(path: str) -> InfluxDBConfig:
    """Load config from a JSON file. Keys: url, token, org, bucket."""
    with open(path) as f:
        data = json.load(f)
    return InfluxDBConfig(
        url=data["url"],
        token=data.get("token", ""),
        org=data["org"],
        bucket=data["bucket"],
    )


class InfluxWriter:
    """Thin async wrapper around InfluxDBClientAsync for writing and querying."""

    def __init__(self, client: InfluxDBClientAsync, config: InfluxDBConfig) -> None:
        self._client = client
        self._config = config

    async def write_value(
        self,
        broker_id: str,
        topic: str,
        json_key: str,
        value: float,
        timestamp: datetime,
    ) -> None:
        point = (
            Point(MEASUREMENT)
            .tag("broker_id", broker_id)
            .tag("topic", topic)
            .tag("json_key", json_key)
            .field("value", float(value))
            .time(timestamp)
        )
        try:
            api = self._client.write_api()
            await api.write(bucket=self._config.bucket, org=self._config.org, record=point)
            logger.debug("write_value OK: bucket=%s org=%s broker=%s topic=%s key=%s val=%s",
                         self._config.bucket, self._config.org, broker_id, topic, json_key, value)
        except Exception:
            logger.exception("write_value FAILED: bucket=%s org=%s broker=%s topic=%s key=%s val=%s",
                             self._config.bucket, self._config.org, broker_id, topic, json_key, value)
            raise

    async def query_last(
        self,
        broker_id: str,
        topic: str,
        json_key: str,
    ) -> tuple[float, datetime] | None:
        flux = f'''
from(bucket: "{_fq(self._config.bucket)}")
  |> range(start: -30d)
  |> filter(fn: (r) => r._measurement == "{_fq(MEASUREMENT)}" and r.broker_id == "{_fq(broker_id)}" and r.topic == "{_fq(topic)}" and r.json_key == "{_fq(json_key)}")
  |> last()
'''
        api = self._client.query_api()
        logger.debug("query_last flux=%s", flux.strip())
        tables = await api.query(flux, org=self._config.org)
        for table in tables:
            for record in table.records:
                result = (float(record.get_value()), record.get_time())
                logger.debug("query_last -> %s", result)
                return result
        # Diagnostic: check if *any* data exists in the bucket
        diag_flux = f'from(bucket: "{_fq(self._config.bucket)}") |> range(start: -1h) |> first()'
        diag_tables = await api.query(diag_flux, org=self._config.org)
        if diag_tables:
            sample = diag_tables[0].records[0] if diag_tables[0].records else None
            logger.debug("query_last -> None, but bucket has data. Sample record values: %s", sample.values if sample else "no records")
        else:
            logger.debug("query_last -> None, and bucket appears empty (0 tables for broad query)")
        return None

    async def query_minmax(
        self,
        broker_id: str,
        topic: str,
        json_key: str,
    ) -> tuple[float | None, float | None, float | None]:
        """Return (min_24h, max_24h, ago_24h). Any value is None if no data."""
        org = self._config.org
        api = self._client.query_api()
        bucket = _fq(self._config.bucket)
        filt = f'r._measurement == "{_fq(MEASUREMENT)}" and r.broker_id == "{_fq(broker_id)}" and r.topic == "{_fq(topic)}" and r.json_key == "{_fq(json_key)}"'

        min_flux = f'from(bucket: "{bucket}") |> range(start: -24h) |> filter(fn: (r) => {filt}) |> min()'
        max_flux = f'from(bucket: "{bucket}") |> range(start: -24h) |> filter(fn: (r) => {filt}) |> max()'
        # ±30 min window around exactly 24h back
        ago_flux = f'from(bucket: "{bucket}") |> range(start: -24h30m, stop: -23h30m) |> filter(fn: (r) => {filt}) |> last()'

        min_val = max_val = ago_val = None

        min_tables, max_tables, ago_tables = await asyncio.gather(
            api.query(min_flux, org=org),
            api.query(max_flux, org=org),
            api.query(ago_flux, org=org),
        )
        for table in min_tables:
            for r in table.records:
                min_val = float(r.get_value())
        for table in max_tables:
            for r in table.records:
                max_val = float(r.get_value())
        for table in ago_tables:
            for r in table.records:
                ago_val = float(r.get_value())

        return (min_val, max_val, ago_val)

    async def query_sparkline(
        self,
        broker_id: str,
        topic: str,
        json_key: str,
    ) -> list[tuple[datetime, float]]:
        flux = f'''
from(bucket: "{_fq(self._config.bucket)}")
  |> range(start: -3d)
  |> filter(fn: (r) => r._measurement == "{_fq(MEASUREMENT)}" and r.broker_id == "{_fq(broker_id)}" and r.topic == "{_fq(topic)}" and r.json_key == "{_fq(json_key)}")
'''
        api = self._client.query_api()
        tables = await api.query(flux, org=self._config.org)
        result = []
        for table in tables:
            for record in table.records:
                result.append((record.get_time(), float(record.get_value())))
        return result

    async def health_check(self) -> bool:
        try:
            return await self._client.ping()
        except Exception:
            return False


@asynccontextmanager
async def open_writer(config: InfluxDBConfig) -> AsyncGenerator[InfluxWriter, None]:
    async with InfluxDBClientAsync(
        url=config.url,
        token=config.token,
        org=config.org,
    ) as client:
        yield InfluxWriter(client, config)


async def create_writer(config: InfluxDBConfig) -> InfluxWriter:
    """Open a long-lived InfluxDB connection. Call close_writer() when done."""
    client = InfluxDBClientAsync(url=config.url, token=config.token, org=config.org)
    await client.__aenter__()
    return InfluxWriter(client, config)


async def close_writer(writer: InfluxWriter) -> None:
    """Close the underlying InfluxDB connection opened by create_writer()."""
    await writer._client.__aexit__(None, None, None)
