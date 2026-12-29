# MQTT Dashboard

## Project Overview
A small Python web application that displays live MQTT topic values from multiple brokers in a browser UI, with up to 12 months of look-back. Runs in a single Docker container.

## Goals
1. Display MQTT topics in a web interface
2. Subscribe to multiple MQTT brokers simultaneously
3. Small container footprint

## Tech Stack
- **NiceGUI** — Python UI framework (built on Vue/Quasar, WebSockets built-in)
- **aiomqtt** — async MQTT client, one task per broker
- **sqlite3** (stdlib) — persistence, no external database
- **python:3.14-alpine** — base image for minimal footprint

## Architecture

```
app/
├── main.py            # Entry point: load config, open store, register startup, build UI, ui.run()
├── config.py          # Dataclasses + JSON loader (AppConfig, BrokerConfig, TabConfig, AreaConfig, TopicConfig, ValueConfig, SeriesConfig, SourceConfig)
├── decoders.py        # Payload decoders: "plain" and "json" (dot-notation key)
├── mqtt_manager.py    # Async per-broker MQTT clients, write to the store, notify browser clients
├── page_limit.py      # Limit on open pages, in total and per visitor
├── store.py           # Store: in-memory live state + SQLite persistence and hourly rollups
└── ui/
    ├── dashboard.py   # NiceGUI layout: tabs, areas, cards (basic / minmax / sparkline)
    └── history.py     # Look-back dialog opened by clicking a card
config/
└── example.json       # Example config
tests/                 # pytest; NiceGUI and aiomqtt are mocked
```

## Key Design Decisions
- **UI is built inside `@ui.page("/")`** — NiceGUI requires this; building UI at module level triggers "script mode" which forbids `app.on_startup`
- **`app.on_startup` at module level** — opens the store and starts one `asyncio.Task` per broker
- **A series is `(broker_id, topic, json_key)`** — `json_key` is `"plain"` for non-JSON topics
- **Configured series combine sensors when reading** — values are always stored per sensor; `series` in the config joins several into one, for a replaced sensor or to merge sensors in the same place. A card showing one uses the key `("", series id, "plain")`, which the `Store` read methods resolve. See `spec/series.md`
- **Topics can be stored without a card** — `no_display` in the config lists topics that are subscribed and stored like those of a card, but not shown. See `spec/no-card-topics.md`
- **Normal view reads memory only** — `Store` keeps the latest value and a 4-day window of points per series in RAM; latest value, 24 h min/max, "24 h ago" and the 72 h sparkline never touch SQLite. One exception: the last value of a series source whose readings within `from` / `until` have all left that window is read from the hourly rollups once and cached
- **Push updates** — on each MQTT message, `mqtt_manager` puts `(broker_id, topic)` on a bounded queue per browser client; the client's `_watch` task refreshes the matching cards from the store
- **Limit on open pages** — `index()` takes a place from `PageLimit` before building anything: 50 in total, 10 per visitor (IPv6 grouped by /64). Refused pages get a 503 that reloads itself. The place is freed in `client.on_delete`. The limit per visitor applies only when `TRUSTED_PROXY` is set, as otherwise all visitors behind a proxy share its address; it is passed to uvicorn as `forwarded_allow_ips`
- **Write-behind persistence** — writes are queued and flushed to SQLite in one transaction every 5 s (`_persist_loop` in `main.py`); a crash loses at most those seconds. `Store.open()` reloads the in-memory state after a restart
- **Two SQLite tiers** — `raw` (every numeric point, 4 days) and `hourly` (min, max, sum, count per UTC hour, 400 days). String values keep only their latest value
- **Days are derived at query time** — `Store.daily_stats()` groups the UTC hourly rollups into local calendar days, so DST and timezone are not baked into stored data. The daily average is the mean of the hourly means
- **Look-back** — `HistoryDialog` shows daily min / max plus either the daily average or the value at a chosen hour over 1, 3, 6 or 12 months, and the min / max / average of one chosen date
- **Reconnect loop** — each broker task reconnects automatically after 5s on connection loss

## Configuration
Config is a JSON file. Path set via `CONFIG_PATH` env var, default `/config/config.json`.
The SQLite file path is set via `DATA_PATH`, default `/data/mqtt-dashboard.db`.

```json
{
  "brokers": [
    { "id": "home", "name": "Home Automation", "host": "192.168.1.10", "port": 1883, "username": null, "password": null }
  ],
  "tabs": [
    {
      "name": "Home",
      "areas": [
        {
          "name": "Living Room",
          "topics": [
            { "broker_id": "home", "topic": "home/living/temperature", "label": "Temperature", "unit": "°C", "card": ["minmax", "sparkline"] }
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
- `card` is one of or a list of `basic` (default), `minmax`, `sparkline`
- `series` (root level, optional) lists sensors shown as one; a card then has `"series": "<id>"` instead of `broker_id` and `topic`. Mark a replaced sensor with `"replaced": true`
- `no_display` (root level, optional) lists topics to store without a card: `broker_id`, `topic`, and for JSON `decoder` and `values` with a `json_key` each. Display fields such as `label` or `decimals` are rejected there
- See `config/example.json` for JSON topics, `stale_after`, `decimals` and `ui` settings

## Running

```bash
cp config/example.json config/config.json  # edit as needed
mkdir -p data                              # before the first start, see below
docker compose up --build
# Open http://localhost:8080
```

Config is volume-mounted read-only into the container at `/config/`. The SQLite file lives in a writable volume mounted at `/data/`.

The container runs as the unprivileged user `app` with UID and GID 1000. The host folder mounted at `/data/` must be writable by that user, and the config readable. Create `./data` yourself before the first start: if it is missing, Docker creates it owned by root and the app cannot open its database. To run as another id, set `APP_UID` and `APP_GID` in the environment or in a `.env` file next to `docker-compose.yml`; no rebuild is needed.

`docker-compose.yml` runs the container with a read-only filesystem, without capabilities and with `no-new-privileges`. Only `/data` and `/tmp` (16 MB, in memory) are writable; code that writes anywhere else needs a mount.

## Development
The host uses the same Python version as the container. `.python-version` pins it for `uv`; when changing it, change the `FROM` line in the `Dockerfile` too.

```bash
uv venv                                                       # creates .venv with the pinned Python
uv pip install -r requirements.txt -r requirements-dev.txt
.venv/bin/pytest
```

## Image Size
- Current: `docker images` shows ~146MB — NiceGUI 4.2 + aiomqtt on python:3.14-alpine
- `apk upgrade` at the top of the Dockerfile picks up Alpine security fixes newer than the base image (~5MB)
- Dependencies are installed with `--no-compile`: saves ~39MB of `.pyc` at the cost of ~1.4s slower cold start
- Because the app user cannot write to site-packages, bytecode compiled at first start goes to `/var/cache/pycache` (`PYTHONPYCACHEPREFIX`) and is reused on container restart. Not with `docker-compose.yml`: its read-only filesystem means every start compiles again (~2s instead of ~0.5s). A `tmpfs` there does not help, as it is emptied when the container stops
- The Dockerfile removes what NiceGUI installs but the app never uses (~50MB): `uvloop`, `watchfiles`, `httptools`, `Pygments`, `docutils`, `PyYAML`, and the browser bundles of all NiceGUI elements except echart. `pip check` therefore reports missing `docutils` and `pygments`; that is expected
- Before using `ui.markdown`, `ui.code`, `ui.restructured_text`, `ui.plotly`, `ui.mermaid`, `ui.codemirror`, `ui.aggrid`, `ui.json_editor`, `ui.scene`, `ui.xterm` or `ui.leaflet`, take the matching entry out of that removal list
- After a NiceGUI upgrade, start the container and load the page once: a removed package that became a startup import fails at boot
- pip and other base-image tooling (~16MB) come from the base layer; removing them only helps with a flattened single-layer image, which was rejected because the image is pushed to a registry
- Alpine was chosen over `python:3.14-slim` to minimize base image size
