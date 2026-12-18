from __future__ import annotations

import asyncio
import json
import logging
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime
from typing import AsyncGenerator

from influxdb_client import Point
from influxdb_client.client.influxdb_client_async import InfluxDBClientAsync

logger = logging.getLogger(__name__)

MEASUREMENT = "mqtt_value"

# Shared filter fragment — references Flux parameter variables, not user data.
_FILT = (
    'r._measurement == p_measurement'
    ' and r.broker_id == p_broker_id'
    ' and r.topic == p_topic'
    ' and r.json_key == p_json_key'
)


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
    # Strip whitespace on the token — a stray trailing space gets sent in the
    # "Authorization: Token …" header and InfluxDB rejects it with a 401.
    return InfluxDBConfig(
        url=data["url"].strip(),
        token=data.get("token", "").strip(),
        org=data["org"],
        bucket=data["bucket"],
    )


def _q_params(bucket: str, broker_id: str, topic: str, json_key: str) -> dict:
    return {
        "p_bucket": bucket,
        "p_measurement": MEASUREMENT,
        "p_broker_id": broker_id,
        "p_topic": topic,
        "p_json_key": json_key,
    }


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

    async def write_string_value(
        self,
        broker_id: str,
        topic: str,
        json_key: str,
        value: str,
        timestamp: datetime,
    ) -> None:
        point = (
            Point(MEASUREMENT)
            .tag("broker_id", broker_id)
            .tag("topic", topic)
            .tag("json_key", json_key)
            .field("string_value", value)
            .time(timestamp)
        )
        try:
            api = self._client.write_api()
            await api.write(bucket=self._config.bucket, org=self._config.org, record=point)
            logger.debug("write_string_value OK: broker=%s topic=%s key=%s val=%r",
                         broker_id, topic, json_key, value)
        except Exception:
            logger.exception("write_string_value FAILED: broker=%s topic=%s key=%s val=%r",
                             broker_id, topic, json_key, value)
            raise

    async def query_last(
        self,
        broker_id: str,
        topic: str,
        json_key: str,
    ) -> tuple[float | str, datetime] | None:
        params = _q_params(self._config.bucket, broker_id, topic, json_key)
        api = self._client.query_api()

        float_flux = (
            'from(bucket: p_bucket) |> range(start: -30d)'
            f' |> filter(fn: (r) => {_FILT} and r._field == "value") |> last()'
        )
        str_flux = (
            'from(bucket: p_bucket) |> range(start: -30d)'
            f' |> filter(fn: (r) => {_FILT} and r._field == "string_value") |> last()'
        )
        logger.debug("query_last params: %s", params)
        float_tables, str_tables = await asyncio.gather(
            api.query(float_flux, org=self._config.org, params=params),
            api.query(str_flux, org=self._config.org, params=params),
        )

        float_result: tuple[float, datetime] | None = None
        str_result: tuple[str, datetime] | None = None

        for table in float_tables:
            for record in table.records:
                float_result = (float(record.get_value()), record.get_time())
        for table in str_tables:
            for record in table.records:
                str_result = (str(record.get_value()), record.get_time())

        if float_result and str_result:
            result = float_result if float_result[1] >= str_result[1] else str_result
            logger.debug("query_last -> both fields exist, returning newer: %s", result)
            return result
        if float_result:
            logger.debug("query_last -> float %s", float_result)
            return float_result
        if str_result:
            logger.debug("query_last -> string %s", str_result)
            return str_result

        logger.debug("query_last -> None for broker=%s topic=%s key=%s", broker_id, topic, json_key)
        return None

    async def query_minmax(
        self,
        broker_id: str,
        topic: str,
        json_key: str,
    ) -> tuple[float | None, float | None, float | None]:
        """Return (min_24h, max_24h, ago_24h). Any value is None if no data."""
        params = _q_params(self._config.bucket, broker_id, topic, json_key)
        org = self._config.org
        api = self._client.query_api()
        filt = f'{_FILT} and r._field == "value"'

        min_flux = f'from(bucket: p_bucket) |> range(start: -24h) |> filter(fn: (r) => {filt}) |> min()'
        max_flux = f'from(bucket: p_bucket) |> range(start: -24h) |> filter(fn: (r) => {filt}) |> max()'
        # ±30 min window around exactly 24h back
        ago_flux = f'from(bucket: p_bucket) |> range(start: -24h30m, stop: -23h30m) |> filter(fn: (r) => {filt}) |> last()'

        min_val = max_val = ago_val = None

        min_tables, max_tables, ago_tables = await asyncio.gather(
            api.query(min_flux, org=org, params=params),
            api.query(max_flux, org=org, params=params),
            api.query(ago_flux, org=org, params=params),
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
        params = _q_params(self._config.bucket, broker_id, topic, json_key)
        flux = (
            'from(bucket: p_bucket)'
            ' |> range(start: -3d)'
            f' |> filter(fn: (r) => {_FILT} and r._field == "value")'
        )
        api = self._client.query_api()
        tables = await api.query(flux, org=self._config.org, params=params)
        result = []
        for table in tables:
            for record in table.records:
                result.append((record.get_time(), float(record.get_value())))
        return result

    async def health_check(self) -> bool:
        """Verify InfluxDB is reachable AND the token is authorized.

        ping() is unauthenticated in InfluxDB 2.x (returns 204 regardless of
        token), so it cannot detect a bad/expired token. Follow it with a
        trivial authenticated query so a misconfigured token fails loudly at
        startup instead of via a 401 traceback on every page request.
        """
        try:
            if not await self._client.ping():
                logger.error("InfluxDB ping failed at %s", self._config.url)
                return False
            await self._client.query_api().query(
                "buckets() |> limit(n: 1)", org=self._config.org
            )
            return True
        except Exception:
            logger.exception(
                "InfluxDB health check failed (unreachable or unauthorized) at %s",
                self._config.url,
            )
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
