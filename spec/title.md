# Overview
The fixed title "MQTT Dashboard" avoids proper differentiation between instances.

# Goals
 * The title displayed in the front-end should be set in the configuration
 * Titles longer than 32 characters are truncated
 * When not configured, the default "MQTT Dashboard" is displayed

# Configuration

The title is set under `ui` in the JSON config:

```json
{
  "ui": {
    "title": "My Home Dashboard"
  }
}
```

## Truncation
Titles exceeding 32 characters are truncated at load time. The last 3 characters of the truncated result are replaced with `"..."`, so the displayed string is always at most 32 characters long.

| Configured title (length) | Displayed title          |
|---------------------------|--------------------------|
| `"My Home"` (7)           | `"My Home"`              |
| 32-character string       | unchanged                |
| 33-character string       | first 29 chars + `"..."` |

## Default
If `ui.title` is absent, the title defaults to `"MQTT Dashboard"`.

## Processing
Truncation is applied at load time — `AppConfig.title` always contains the final display string. The UI renders it directly without further logic.
