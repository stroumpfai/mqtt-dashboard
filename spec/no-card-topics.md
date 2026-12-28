# Topics stored without a card

Status: implemented on 2026-12-28. The first version was written for InfluxDB and was removed with it on 2026-12-20.

## Problem

Only topics that a card shows are subscribed, and only subscribed topics are stored. A topic cannot be recorded without also appearing in the web interface, so a card added later starts with no history.

## Goals

- A topic can be subscribed and stored without a card.
- Its data is stored exactly like the data of a card, so a card or a series that refers to it later shows the full history.
- Nothing changes for topics shown on cards.

## Configuration

A new optional root-level list, `no_display`.

```json
{
  "no_display": [
    {
      "broker_id": "home",
      "topic": "home/sensor/raw"
    },
    {
      "broker_id": "home",
      "topic": "home/sensor/env",
      "decoder": "json",
      "values": [
        { "json_key": "temperature" },
        { "json_key": "humidity" }
      ]
    }
  ]
}
```

### Entry fields

| Field | Required | Notes |
|---|---|---|
| `broker_id` | yes | Must match a broker `id` in `brokers` |
| `topic` | yes | MQTT topic string |
| `decoder` | no | `"plain"` (default) or `"json"` |
| `values` | with `decoder: "json"` | Non-empty list of `{ "json_key": … }`; dot-notation as on cards |

Display fields (`label`, `unit`, `decimals`, `card`, `stale_after`) are not allowed, on the entry or in `values`. Values are stored unrounded; `decimals` only applies when a card formats a value.

## What is stored

The same as for a card, under the same key `(broker_id, topic, json_key)`, with `json_key` = `"plain"` for a plain payload:

| Value | Kept |
|---|---|
| Numeric | Latest value, every point for 4 days (`raw`), hourly min / max / sum / count for 400 days (`hourly`) |
| Text | Latest value only |

The 4-day window of a `no_display` topic is also held in memory, like that of a card.

## Showing the data later

Move the entry from `no_display` to a card in `tabs`, or list it as a source of a series. The key is the same, so the card shows the stored history at once. No data is migrated.

## Validation (startup, exits on error)

1. Every `broker_id` is known.
2. A `(broker_id, topic)` pair appears only once in `no_display`.
3. A `(broker_id, topic)` pair in `no_display` is not on a card in any tab or area.
4. `decoder: "json"` has a non-empty `values` list, and each `json_key` appears only once in it.
5. `decoder: "plain"` has no `values`.
6. No display field is present.

### With series

A `no_display` topic counts as active in the series rules of `spec/series.md`:

- Rule 6: a `replaced` source without `until` may not be a `no_display` topic; its new readings would otherwise enter the series.
- Rule 7: a topic may not be plain in `no_display` and JSON in a series, or the reverse.

A `no_display` topic that is also an active source of a series shown on a card logs a warning: the series already stores it.

## Internal behaviour

- **Config:** a `no_display` list of `TopicConfig` on `AppConfig`, parsed without the display fields.
- **MQTT:** the entries are added to the topic map of their broker, next to the cards and the active series sources. The message loop is unchanged.
- **Store:** unchanged; the schema is unchanged.
- **UI:** no card is created. No browser client has a card for the topic, so its messages refresh nothing.

## Out of scope

- Wildcard topics (`+`, `#`)
- Storing every key of a JSON payload without listing them
- A retention of its own for `no_display` topics
