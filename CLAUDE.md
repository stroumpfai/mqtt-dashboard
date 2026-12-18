# MQTT Dashboard

## Project Overview
A small Python web application that displays live MQTT topic values from multiple brokers in a browser UI. Runs in a single Docker container.

## Goals
1. Display MQTT topics in a web interface
2. Subscribe to multiple MQTT brokers simultaneously
3. Small container footprint

## Tech Stack
- **NiceGUI** — Python UI framework (built on Vue/Quasar, WebSockets built-in)
- **aiomqtt** — async MQTT client, one task per broker
- **python:3.12-alpine** — base image for minimal footprint

## Architecture

```
app/
├── main.py            # Entry point: load config, register startup, build UI, ui.run()
├── config.py          # Dataclasses + JSON loader (AppConfig, BrokerConfig, AreaConfig, TopicConfig)
├── mqtt_manager.py    # Async per-broker MQTT clients, writes to shared message store
└── ui/
    └── dashboard.py   # NiceGUI layout: tabs per broker, cards per area, topic rows
config/
└── example.json       # Example config
```

## Key Design Decisions
- **UI is built inside `@ui.page("/")`** — NiceGUI requires this; building UI at module level triggers "script mode" which forbids `app.on_startup`
- **`app.on_startup` at module level** — starts one `asyncio.Task` per broker
- **Store-based updates** — MQTT messages write to a shared `dict[(broker_id, topic)] = (payload, datetime)`. Each browser client polls it via `ui.timer(1.0, refresh)` rather than using a push callback. This avoids label_map sharing issues across clients
- **Reconnect loop** — each broker task reconnects automatically after 5s on connection loss

## Configuration
Config is a JSON file. Path set via `CONFIG_PATH` env var, default `/config/config.json`.

```json
{
  "brokers": [
    {
      "id": "home",
      "name": "Home Automation",
      "host": "192.168.1.10",
      "port": 1883,
      "username": null,
      "password": null,
      "areas": [
        {
          "name": "Living Room",
          "topics": [
            { "topic": "home/living/temperature", "label": "Temperature", "unit": "°C" }
          ]
        }
      ]
    }
  ]
}
```

- `port` defaults to `1883`
- `username` / `password` are optional (null if not needed)
- `unit` on topics is optional

## Running

```bash
cp config/example.json config/config.json  # edit as needed
docker compose up --build
# Open http://localhost:8080
```

Config is volume-mounted read-only into the container at `/config/`.

## Image Size
- Current: ~153MB unpacked (`docker images` shows ~208MB) — NiceGUI 4.2 + aiomqtt + influxdb-client on python:3.12-alpine
- The `pip install` layer is the bulk; NiceGUI itself is ~27MB, and `uvicorn[standard]` (required by NiceGUI) brings uvloop, httptools, watchfiles
- Dependencies are installed with `--no-compile`: saves ~39MB of `.pyc` at the cost of ~1.4s slower cold start
- pip in the image comes from the base layer, so uninstalling it would not shrink the image
- Alpine was chosen over `python:3.12-slim` to minimize base image size
