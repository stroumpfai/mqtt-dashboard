# Overview

The current mqtt-dashboard keeps all topic values in memory. This means data is lost on restart and there is no way to monitor sensor history during maintenance windows or outages.

# Goals

- Persist every incoming MQTT topic value in a time-series database (TSDB)
- Replace the in-memory store: InfluxDB becomes the single source of truth for all card types
- All existing card types (`basic`, `minmax`) read from InfluxDB — their visual design is unchanged
- Add a new `sparkline` card type with current value, min/max (24 h), value 24 h ago, and a 3-day line chart
- Allow multiple cards to be displayed for the same topic
- Allow Grafana (and other tools) to query the same TSDB independently
- Run InfluxDB alongside the mqtt-dashboard in the existing Docker Compose setup

# Non-goals

- Changing the visual layout of existing card types
- Grafana dashboard provisioning (configured manually via the Grafana UI)
- Authentication between internal services (private Docker network is sufficient)
