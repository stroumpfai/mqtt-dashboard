# Series: sensor replacement and merging

Status: implemented on 2026-12-28.

## Problem

The sensor id is part of the MQTT topic, and stored data is identified by `(broker_id, topic, json_key)`. When a sensor is replaced, its card starts again from nothing and the old history can no longer be displayed. It is also not possible to show several sensors in the same place as one value.

## Goals

- A new sensor continues the history of the one it replaces.
- Several sensors in the same place can be shown as one value.
- Nothing changes for cards that refer directly to a topic.
- Stored data is not modified: sensors are combined when reading, so a config mistake can be corrected without data loss.

## Configuration

A new optional root-level list, `series`. A card refers to a series by its id.

```json
{
  "series": [
    {
      "id": "gallerie-temp",
      "stale_after": 1800,
      "sources": [
        { "broker_id": "mosquitto-main", "topic": "sensors/sdr/LaCrosse-TX141THBv2/226/temperature_C", "replaced": true },
        { "broker_id": "mosquitto-main", "topic": "sensors/sdr/LaCrosse-TX141THBv2/87/temperature_C" }
      ]
    }
  ],
  "tabs": [
    {
      "name": "Alterswil",
      "areas": [
        {
          "name": "Gallerie",
          "topics": [
            { "series": "gallerie-temp", "label": "Temperature", "unit": "°C", "card": ["minmax", "sparkline"] }
          ]
        }
      ]
    }
  ]
}
```

To merge sensors, list several sources without `replaced`. Both uses can be combined in one series.

### Series fields

| Field | Required | Notes |
|---|---|---|
| `id` | yes | Unique, referenced by cards |
| `sources` | yes | Non-empty list |
| `stale_after` | with 2 or more active sources | Seconds. Greys the card, and excludes silent sensors from the mean |

### Source fields

| Field | Required | Notes |
|---|---|---|
| `broker_id`, `topic` | yes | Sources may be on different brokers |
| `json_key` | no | Set for JSON payloads (dot-notation); absent means a plain payload |
| `replaced` | no | `true`: the sensor is gone. Its history is shown, its topic is no longer subscribed for this series |
| `from`, `until` | no | Limit which data of this source belongs to the series |

### When `from` / `until` are useful

They are not needed for a normal replacement: the old sensor stops, the new one starts, and the stored timestamps give the order. They are needed when a sensor has data that does not belong to this series:

- the sensor was moved and now measures another place;
- the old sensor kept sending from elsewhere before the config was changed.

Format: `YYYY-MM-DD` (local midnight) or `YYYY-MM-DD HH:MM`, rounded down to the hour because long-term data is stored hourly. `from` is inclusive, `until` exclusive. A source whose `until` has passed is treated as `replaced`, whether it passed before the start or passes while the app runs.

### Card fields

A card has either `series` or `broker_id` + `topic`, not both. With `series`, the fields `label`, `unit`, `decimals` and `card` apply; `decoder`, `values` and `stale_after` are not allowed.

## Combining values

| Shown | Rule |
|---|---|
| Current value | Mean of the latest reading of each source that is not stale |
| Rounding | A mean of several sensors is rounded to 2 decimals, then `decimals` applies |
| Time | Time of the newest reading |
| Replaced sensor | Counts until its last reading; its last value is shown until the new sensor has sent something |
| Replaced sensor that kept sending after `until` | Once its readings before `until` are older than 4 days, the mean of its last hour before `until` is shown, with the start of that hour as its time |
| All sources stale | Most recent reading, greyed |
| Sparkline | At each reading, the current-value rule as of that moment |
| 24 h ago | Last sparkline value in the existing ±30 min window |
| 24 h min / max | Extremes over the readings of all sources |
| Look-back daily min / max | Extremes over all sources |
| Look-back daily average, value at an hour | Mean of the sources' hourly means, so a sensor that sends more often does not weigh more |
| Text values | Most recent reading; text is never averaged |

The mean can step when a merged sensor goes silent or comes back.

## Replacement marker

The look-back chart shows a thin vertical line on the day a source was replaced: the day of `until` if set, otherwise the day of the last stored data of the `replaced` source. There is no line if that source has no stored data or the day is outside the chart. The sparkline has no marker.

## Validation (startup, exits on error)

1. Series ids are unique and `sources` is not empty.
2. Every `broker_id` is known, and every `series` on a card exists.
3. The same `(broker_id, topic, json_key)` appears only once per series.
4. `stale_after` is set when a series has two or more active sources.
5. `from` is before `until`.
6. A `replaced` source without `until` is not active in another series or card; its new readings would otherwise enter this series.
7. A topic is not used both as plain and as JSON by a series.

A series that no card uses logs a warning and is not subscribed.

## Internal behaviour

- **Store:** the schema is unchanged. The read methods accept several sources with their limits.
- **MQTT:** active sources are added to the topic map of their broker. `replaced` sources are not, since a retained message would be stored as a fresh reading at each reconnect. When an `until` passes while the app runs, the broker task builds its topic map again at the next message and unsubscribes the topics that are no longer in it.
- **UI:** a message from any active source refreshes all cards of the series.
- **Retention:** unchanged. A `replaced` source can be removed from the config after 400 days, when its data has expired.

## Out of scope

- Calibration offset per source
- Replacing a sensor from the web interface
- Backup sensor used only when the main one is silent
