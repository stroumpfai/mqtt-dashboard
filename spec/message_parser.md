# Overview
Different types of publishers lead to different types of MQTT messages. Some send a value as plain text in a topic; others send a JSON payload containing the values of one or multiple sensors.

# Goal
The application must be extended to handle different types of incoming messages and allow the value of each sensor to be displayed in the front-end.

# Requirements
- Multiple different payload types must be supported
- A reference to a specific payload decoder can be set in the configuration file at the topic level
- One topic can handle multiple values; each value is displayed in its own front-end card
- The value to display from a JSON payload is specified in the configuration file for each topic
- Payload decoders are implemented and tested using example files in `spec/payloads/`

# Supported Decoders

| `decoder` value | Behaviour |
|-----------------|-----------|
| `"plain"` (default) | Payload is used as-is. Preserves backward compatibility with existing configs. |
| `"json"` | Payload is parsed as JSON. Each value specifies a `json_key` using dot-notation to support nested fields (e.g. `"StatusSNS.DS18B20.Temperature"`). Returns `"?"` on parse error or missing key. |

# Configuration Schema

## Plain text topic (existing, unchanged)
```json
{
  "topic": "home/living/temperature",
  "label": "Temperature",
  "unit": "°C",
  "stale_after": 60
}
```

## JSON topic (single value)
```json
{
  "topic": "home/sensor",
  "decoder": "json",
  "values": [
    { "json_key": "temperature", "label": "Temperature", "unit": "°C", "stale_after": 60 }
  ]
}
```

## JSON topic (multiple values from one payload)
```json
{
  "topic": "home/combined",
  "decoder": "json",
  "values": [
    { "json_key": "temperature", "label": "Temperature", "unit": "°C", "stale_after": 60 },
    { "json_key": "humidity",    "label": "Humidity",    "unit": "%",  "stale_after": 60 },
    { "json_key": "battery",     "label": "Battery",     "unit": "%" }
  ]
}
```

## JSON topic with nested key (e.g. Tasmota)
```json
{
  "topic": "home/tasmota",
  "decoder": "json",
  "values": [
    { "json_key": "StatusSNS.DS18B20.Temperature", "label": "Temperature", "unit": "°C" }
  ]
}
```

### `values` entry fields
| Field | Required | Description |
|-------|----------|-------------|
| `json_key` | yes | Dot-notation path into the JSON object |
| `label` | yes | Display label shown in the UI card |
| `unit` | no | Unit suffix shown next to the value |
| `stale_after` | no | Seconds before the value is considered stale |

# UI Behaviour
Each entry in `values` is rendered as its own card within the same area, identical in appearance to single-value plain-text cards. Stale highlighting applies independently per card based on that value's `stale_after`.

# Example Payload Files
Reference payloads used for documentation and as test fixtures:

| File | Description |
|------|-------------|
| `spec/payloads/generic_json.json` | Flat JSON object with `temperature`, `humidity`, `battery` |
| `spec/payloads/tasmota_sensor.json` | Nested Tasmota SENSOR-style JSON |

# Implementation
- `app/decoders.py` — `decode(payload, decoder, json_key) -> str`
- `app/config.py` — `ValueConfig` dataclass; `TopicConfig.decoder` and `TopicConfig.values` fields
- `app/ui/dashboard.py` — `LabelMap` keyed by `(broker_id, topic, slot_key)`; calls `decode()` at render time
- `tests/test_decoders.py` — unit tests for all decoder paths
