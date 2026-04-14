# Design

## Technology choices

| Component | Choice | Rationale |
|---|---|---|
| TSDB | InfluxDB v2 OSS | Native Grafana datasource, stable OSS release, line protocol simplicity |
| Grafana | Latest OSS | Connects directly to InfluxDB v2 via Flux or InfluxQL |

## Architecture

```
MQTT brokers
     │
     ▼
mqtt_manager.py  ──write every message──►  InfluxDB v2
     │                                          │
     │ push signal (asyncio event)              │
     ▼                                          │
NiceGUI UI  ◄──── query on signal ─────────────┘
     │
     ▼
Browser clients (WebSocket push via NiceGUI)

Grafana ◄──── independent queries ──── InfluxDB v2
```

## Data flow

1. `mqtt_manager` receives a message on any subscribed topic.
2. The value is decoded (existing decoder pipeline) and written to InfluxDB immediately.
3. `mqtt_manager` fires an asyncio event to signal that new data is available.
4. The dashboard listener receives the signal and queries InfluxDB for the updated values.
5. NiceGUI pushes the updated UI to all connected browser clients via WebSocket.

InfluxDB is the single source of truth for all card types. The existing in-memory store is removed.

## InfluxDB data model

**Measurement:** `mqtt_value`

| Field / Tag | Type | Description |
|---|---|---|
| tag: `broker_id` | string | Broker identifier from config |
| tag: `topic` | string | Full MQTT topic string |
| tag: `json_key` | string | Dot-notation key extracted from a JSON payload; `"plain"` for non-JSON topics |
| field: `value` | float | Decoded numeric value |

The `(broker_id, topic, json_key)` triple uniquely identifies a series, matching the existing `LabelMap` key structure. A single JSON MQTT message may produce multiple writes — one per `ValueConfig` entry defined for that topic. Plain topics always write with `json_key = "plain"`.

Using `"plain"` rather than an empty string makes the tag self-evident in the Grafana query builder.

Non-numeric decoded values (e.g. `"?"` from a failed decode) are not written to InfluxDB.

**Retention policy:** 2 years (configured on the InfluxDB bucket).

## Dashboard UI changes

### Data source

All card types (`basic`, `minmax`, `sparkline`) now read from InfluxDB. Their visual design and layout are unchanged. The queries each card type issues:

| Card | Queries |
|---|---|
| `basic` | `last(value)` — current value and its timestamp |
| `minmax` | `last(value)`, `min(value)` (24 h), `max(value)` (24 h), `last(value)` at `now() - 24h` |
| `sparkline` | same as `minmax` plus raw `value` points over last 3 days for the chart |

Queries are executed against InfluxDB when a push signal arrives for the matching `(broker_id, topic)`. Cards for other topics retain their last-known display values until their own signal fires.

### Multiple cards per topic

A topic (or value within a topic) may now list multiple card types. The config `card` field is extended to accept either a single string or a list of strings:

```json
{ "topic": "home/living/temperature", "label": "Temperature", "unit": "°C", "card": ["basic", "sparkline"] }
```

Each entry in the list renders as a separate card in the UI, displayed in the order given. Existing single-string configs (`"card": "basic"`) remain valid.

### New card type: `sparkline`

Displays the same elements as `minmax` plus a line chart:

| Element | Query | Window |
|---|---|---|
| Current value | `last(value)` | Latest point |
| Min | `min(value)` | Last 24 h |
| Max | `max(value)` | Last 24 h |
| 24 h ago | `last(value)` at `now() - 24h` | Point-in-time |
| Sparkline chart | raw `value` points | Last 3 days |

## Configuration

### `config/influxdb.json`

```json
{
  "url": "http://influxdb:8086",
  "token": "",
  "org": "mqtt",
  "bucket": "mqtt"
}
```

`token` may be left empty if InfluxDB is running with auth disabled (acceptable on a private Docker network).

The path is resolved via env var `INFLUXDB_CONFIG_PATH`, defaulting to `/config/influxdb.json`.

### `config/config.json` — `card` field

The `card` field on topic and value entries is extended:

- `"card": "basic"` — single card, unchanged default behaviour
- `"card": ["basic", "sparkline"]` — two cards rendered for the same topic

The valid set of card types becomes `{"basic", "minmax", "sparkline"}`.

## Startup behaviour

The application fails fast if InfluxDB is unreachable at startup. A single connectivity check (ping the health endpoint) is performed before any MQTT broker tasks are started. If the check fails, the process exits with a non-zero code and a clear error message.

Docker Compose `depends_on` with a healthcheck on the InfluxDB service ensures correct startup ordering.

## Docker Compose changes

New services added to `docker-compose.yml`:

- **influxdb** — `influxdb:2` image, data volume for persistence, port `8086` exposed on the Docker network (not necessarily on the host)
- **grafana** — `grafana/grafana-oss` image, port `3000` exposed on the host, data volume for dashboard persistence

The mqtt-dashboard service gains a `depends_on: influxdb` with a healthcheck condition.

## Expected write volume

At ~1 message per topic per 5 minutes, a deployment with 50 topics produces roughly:
- 288 points / topic / day
- 14,400 points / day total
- ~10.5 M points / year

This is well within the capacity of a single InfluxDB v2 OSS instance on modest hardware.

## Out of scope for this iteration

- Downsampling / continuous queries for long-term aggregation
- InfluxDB authentication tokens (revisit if the deployment moves outside a private network)
- Grafana dashboard provisioning as code
- Buffering writes during transient InfluxDB unavailability (fail fast is the current policy)
