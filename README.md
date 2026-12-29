# MQTT Dashboard

## Goal

MQTT Dashboard shows live values from MQTT topics in the browser, together with up to 12 months of history. It is made for sensors such as thermometers at home or in remote places, and runs in a single small Docker container with no external database.

## Features

### Live view

- Subscribes to several MQTT brokers at once, with optional login and TLS, and reconnects automatically
- Reads plain and JSON payloads
- Updates cards in the browser as soon as a message arrives
- Groups cards into tabs and areas, independently of the broker they come from
- Greys out the value of a sensor that has gone silent

Each value can be shown on one or more types of card:

| Card | Shows |
|---|---|
| `basic` | Current value and the time it was received |
| `minmax` | Current value, minimum and maximum of the last 24 hours, and the value 24 hours ago |
| `sparkline` | Curve of today and the two previous days |

### History

Clicking a card opens its history:

- Daily minimum and maximum over 1, 3, 6 or 12 months
- Daily average, or the value around a chosen time of day
- Minimum, maximum and average of a single day

### Several sensors as one

- **Replacement:** a new sensor continues the history of the one it replaces, and the history chart marks the day of the change
- **Merge:** several sensors in the same place are shown as one value, their mean

### Storage and configuration

- Can record topics without showing them, so that a card added later already has a history
- Keeps its data in a single SQLite file, so the history survives a restart
- Is configured with one JSON file; see the [configuration reference](#configuration-reference)

## Build and run

You need Docker with Docker Compose, and an MQTT broker the container can reach.

```bash
cp config/example.json config/config.json   # then edit it: brokers, tabs and topics
mkdir -p data                               # before the first start, see below
./build.sh
docker compose up -d
```

Then open <http://localhost:8080>.

- `config/example.json` connects to the public broker `test.mosquitto.org`. Its topics are only examples, so cards may stay empty.
- `build.sh` runs `docker compose build` and records the commit and build time, which the app writes to its log at startup.
- Create `data` yourself. If it is missing, Docker creates it owned by root, and the app cannot open its database.

### Run without Docker

For development, with [uv](https://docs.astral.sh/uv/):

```bash
uv venv
uv pip install -r requirements.txt -r requirements-dev.txt
mkdir -p data
CONFIG_PATH=config/config.json DATA_PATH=data/mqtt-dashboard.db .venv/bin/python app/main.py
```

Run the tests with `.venv/bin/pytest`.

## Docker Compose guide

> **The dashboard has no login.** Port 8080 is published on all network interfaces, so anyone who can reach the host can open it. To make it available outside your network, put a reverse proxy with authentication in front of it, and stop publishing the port to the network: use `"127.0.0.1:8080:8080"` if the proxy runs on the host, or remove `ports` and share a Docker network if it runs in a container.

### Common commands

| Task | Command |
|---|---|
| Start | `docker compose up -d` |
| Follow the log | `docker compose logs -f` |
| Apply a changed `config.json` | `docker compose restart` |
| Apply a changed `docker-compose.yml` or `.env` | `docker compose up -d` |
| Update after pulling new code | `./build.sh && docker compose up -d` |
| Stop and remove the container; `data` is kept | `docker compose down` |

### Settings

| Setting in `docker-compose.yml` | Default | Purpose |
|---|---|---|
| `ports` | `8080:8080` | Change the first number to use another port on the host |
| `TZ` | `Europe/Zurich` | Time zone for displayed times and for where a day begins |
| `./config:/config:ro` | | Folder with `config.json`, read-only |
| `./data:/data` | | Folder with the SQLite database |
| `CONFIG_PATH` | `/config/config.json` | Config file inside the container |
| `DATA_PATH` | `/data/mqtt-dashboard.db` | Database file inside the container |
| `TRUSTED_PROXY` | | Address of the reverse proxy, see [Behind a reverse proxy](#behind-a-reverse-proxy) |

The container runs as user and group 1000, which must be able to read `config` and write to `data`. To use another user, create a file named `.env` next to `docker-compose.yml`:

```bash
APP_UID=1001
APP_GID=1001
```

The container has a read-only filesystem and no special rights. Only `data` and a small temporary folder are writable.

### Behind a reverse proxy

At most 50 dashboard pages can be open at once, and 10 per visitor. Further pages show a short message and try again every 30 seconds. A closed page keeps its place for up to 30 seconds.

To tell visitors apart, the app must know which proxy to trust. Set its address in `.env`, as seen from the dashboard container:

```bash
TRUSTED_PROXY=172.18.0.2
```

- Several addresses or networks are separated by commas, for example `172.18.0.2,10.0.0.0/24`.
- The address of a proxy container can change when it is recreated. Give it a fixed address, or use the range of a Docker network that only trusted containers share.
- Do not use `*`: visitors could then forge their address.
- Without `TRUSTED_PROXY`, only the total limit applies.
- The proxy must send `X-Forwarded-For`. Traefik does so by default.

### Back up the history

Stop the container first, so that the copy is complete:

```bash
docker compose stop
cp -r data data-backup
docker compose start
```

### Troubleshooting

| Problem | What to check |
|---|---|
| The container keeps restarting | The log names the cause, usually a mistake in `config.json` or a `data` folder the app cannot write to |
| `Cannot open the data store` in the log | Give the folder to the container user: `sudo chown -R 1000:1000 data` |
| A card shows "no data" | No message has arrived since the topic was added: check `topic`, `broker_id` and, for JSON, `json_key` |

## Configuration reference

The app reads `config.json` at startup, so restart it after a change. With a mistake in the file it does not start, and the log names the entry. [config/example.json](config/example.json) is a complete example.

A small configuration with one plain and one JSON topic:

```json
{
  "brokers": [
    { "id": "home", "name": "Home", "host": "192.168.1.10" }
  ],
  "tabs": [
    {
      "name": "House",
      "areas": [
        {
          "name": "Living room",
          "topics": [
            { "broker_id": "home", "topic": "living/temperature", "label": "Temperature", "unit": "°C", "decimals": 1, "stale_after": 1800, "card": ["minmax", "sparkline"] },
            {
              "broker_id": "home",
              "topic": "living/climate",
              "decoder": "json",
              "values": [
                { "json_key": "air.humidity", "label": "Humidity", "unit": "%" }
              ]
            }
          ]
        }
      ]
    }
  ]
}
```

### Top level

| Field | Default | Description |
|---|---|---|
| `brokers` | | The [brokers](#brokers) to connect to |
| `tabs` | | What is shown: [tabs, areas and topics](#tabs-areas-and-topics) |
| `series` | none | [Several sensors shown as one](#series) |
| `no_display` | none | [Topics recorded without a card](#no_display) |
| `ui` | | [Title and font sizes](#ui) |
| `log_level` | `INFO` | `DEBUG`, `INFO`, `WARNING`, `ERROR` or `CRITICAL` |

### `brokers`

| Field | Default | Description |
|---|---|---|
| `id` | required | Unique name that topics refer to. History is stored under it, so changing it starts a new history |
| `name` | required | Name used in the log |
| `host` | required | Host name or IP address |
| `port` | `1883` | Usually `8883` with TLS |
| `tls` | `false` | `true` for an encrypted connection |
| `username`, `password` | none | Login, if the broker needs one |

### Tabs, areas and topics

Each entry of `tabs` has a `name` and a list of `areas`. Each area has a `name` and a list of `topics`:

| Field | Default | Description |
|---|---|---|
| `broker_id` | required | `id` of the broker |
| `topic` | required | Full MQTT topic; wildcards (`+`, `#`) are not supported |
| `decoder` | `plain` | `plain` if the message is the value itself, `json` to read values from a JSON message |
| `values` | required for `json` | The values to show from a JSON message |

The following fields describe how a value is shown. For a plain topic they belong to the topic itself, for a JSON topic to each entry of `values`:

| Field | Default | Description |
|---|---|---|
| `json_key` | required, `json` only | Where the value is in the message. Dots separate levels: `air.humidity` |
| `label` | empty; required for `json` | Text on the card |
| `unit` | none | Shown after the value |
| `decimals` | as received | Number of decimals shown |
| `stale_after` | never | Seconds without a message after which the value turns grey |
| `card` | `basic` | `basic`, `minmax` or `sparkline`, or a list of them. Use each type only once for the same value |

### `series`

Joins sensors that have replaced each other, or that measure the same place:

```json
"series": [
  {
    "id": "outdoor-temp",
    "stale_after": 1800,
    "sources": [
      { "broker_id": "home", "topic": "outdoor/old/temperature", "replaced": true },
      { "broker_id": "home", "topic": "outdoor/north/temperature" },
      { "broker_id": "home", "topic": "outdoor/south/temperature" }
    ]
  }
]
```

A card then refers to it by its `id`. Only `label`, `unit`, `decimals` and `card` can be set on that card:

```json
{ "series": "outdoor-temp", "label": "Outdoor", "unit": "°C", "decimals": 1, "card": "minmax" }
```

| Field | Default | Description |
|---|---|---|
| `id` | required | Unique name of the series |
| `stale_after` | never | Seconds without a message after which a sensor no longer counts; the card turns grey when none is left. Required with several active sensors |
| `sources` | required | The sensors |

Each source has these fields:

| Field | Default | Description |
|---|---|---|
| `broker_id`, `topic` | required | As for topics |
| `json_key` | none | Set it if the message is JSON |
| `replaced` | `false` | `true` if the sensor is gone: its history is kept and its topic no longer read |
| `from`, `until` | none | Use only the data from / until this local time, for example if the sensor was used elsewhere before or after. Format `YYYY-MM-DD` or `YYYY-MM-DD HH:MM`, rounded down to the hour |

A sensor marked `replaced` that is still used elsewhere in the config needs `until`. All rules are in [spec/series.md](spec/series.md).

### `no_display`

Records topics without showing them. A card added later then already has a history.

```json
"no_display": [
  { "broker_id": "home", "topic": "cellar/temperature" },
  { "broker_id": "home", "topic": "cellar/climate", "decoder": "json", "values": [{ "json_key": "humidity" }] }
]
```

Only the fields shown here are allowed. A topic that is on a card cannot be listed as well.

### `ui`

| Field | Default | Description |
|---|---|---|
| `title` | `MQTT Dashboard` | Heading of the page, at most 32 characters |
| `fonts.title` | `24` | Size of the page title, in pixels |
| `fonts.area` | `16` | Area names |
| `fonts.label` | `12` | Labels on the cards |
| `fonts.value` | `36` | Current value |
| `fonts.unit` | `36` | Unit after the current value |
| `fonts.timestamp` | `12` | Time of the last message, and the smaller figures |
