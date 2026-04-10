# Overview
Provide alternative cards that fit a topic best.

# Goal
- The card type is set through configuration at the topic level
- Additional card types can be implemented later
- The "basic" card displays the value and the latest update time of the topic

---

## Basic Card (existing)
Displays:
- Current value with unit
- Latest update time
- Staleness indicator (grey value + red timestamp when `stale_after` exceeded)

---

## Min-Max Card

### Display
Displays:
- Current value with unit, latest update time, and staleness (same logic as basic card)
- Min value over the last 24 hours (rolling window)
- Max value over the last 24 hours (rolling window)
- Value from 24 hours ago (nearest sample within ±30 minutes; `-` if none found)

All font sizes follow the existing `FontConfig` (value, unit, label, timestamp sizes).

Card layout:

```
|--------------------------------|
|              | Value 24h ago   |
|   Current    | ----------------|
|    value     |     Minimum     |
|              |-----------------|
|  Update time |    Maximum      |
|--------------------------------|
```

### History storage
- Stored in-memory (lost on restart); no persistence required for now
- Messages are accumulated in a ring buffer per `(broker_id, topic)` covering the last 24 hours
- Update frequency is between a few minutes and 1 hour per topic

### 24h-ago value
- Look for the sample whose timestamp is closest to `now - 24h`
- Accept the match only if it falls within a ±30 minute tolerance window
- If no sample qualifies (app running < 24h, or gap too large), display `-`

### Min / Max
- Computed over the rolling 24-hour window of buffered samples
- If fewer samples are available than the full 24h window (e.g. app just started), compute over whatever is available
- Display `-` if no samples exist yet

### Configuration
Card type is set at the topic level:

```json
{
  "topic": "home/living/temperature",
  "label": "Temperature",
  "unit": "°C",
  "card": "minmax"
}
```

Default (when `card` is absent or `"basic"`) is the basic card. The `card` field is optional.
