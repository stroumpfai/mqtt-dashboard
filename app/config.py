from __future__ import annotations

import json
from dataclasses import dataclass, field

@dataclass
class ValueConfig:
    json_key: str
    label: str
    unit: str | None = None
    stale_after: int | None = None  # seconds before value is considered stale
    decimals: int | None = None     # decimal places to round float values to
    card: list[str] = field(default_factory=lambda: ["basic"])  # card types


@dataclass
class TopicConfig:
    broker_id: str
    topic: str
    label: str = ""
    unit: str | None = None
    stale_after: int | None = None  # seconds before value is considered stale
    decoder: str = "plain"
    values: list[ValueConfig] = field(default_factory=list)
    decimals: int | None = None     # decimal places to round float values to
    card: list[str] = field(default_factory=lambda: ["basic"])  # card types


@dataclass
class NoDisplayValueConfig:
    json_key: str
    decimals: int | None = None


@dataclass
class NoDisplayTopicConfig:
    broker_id: str
    topic: str
    decoder: str = "plain"
    values: list[NoDisplayValueConfig] = field(default_factory=list)


@dataclass
class AreaConfig:
    name: str
    topics: list[TopicConfig] = field(default_factory=list)


@dataclass
class TabConfig:
    name: str
    areas: list[AreaConfig] = field(default_factory=list)


@dataclass
class BrokerConfig:
    id: str
    name: str
    host: str
    port: int = 1883
    username: str | None = None
    password: str | None = None
    tls: bool = False


@dataclass
class FontConfig:
    title: int = 24       # page title
    area: int = 16        # area section heading
    label: int = 12       # topic label inside card
    value: int = 36       # live value
    unit: int = 36        # unit next to value
    timestamp: int = 12   # last-updated time


DEFAULT_TITLE = "MQTT Dashboard"
_TITLE_MAX_LEN = 32

_VALID_DECODERS = {"plain", "json"}
_VALID_CARD_TYPES = {"basic", "minmax", "sparkline"}
_VALID_LOG_LEVELS = {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}


@dataclass
class AppConfig:
    brokers: list[BrokerConfig] = field(default_factory=list)
    tabs: list[TabConfig] = field(default_factory=list)
    no_display: list[NoDisplayTopicConfig] = field(default_factory=list)
    fonts: FontConfig = field(default_factory=FontConfig)
    title: str = DEFAULT_TITLE
    log_level: str = "INFO"


# ---------------------------------------------------------------------------
# Validation helpers
# ---------------------------------------------------------------------------

def _require_str(value: object, field: str, ctx: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"Missing or non-string required field {field!r} in {ctx}")
    return value


def _check_enum(value: str, allowed: set[str], field: str, ctx: str) -> str:
    if value not in allowed:
        raise ValueError(
            f"Invalid value {value!r} for {field!r} in {ctx}. "
            f"Expected one of: {sorted(allowed)}"
        )
    return value


def _check_positive_int(value: object, field: str, ctx: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
        raise ValueError(
            f"{field!r} in {ctx} must be a positive integer, got {value!r}"
        )
    return value


def _check_non_negative_int(value: object, field: str, ctx: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value < 0:
        raise ValueError(
            f"{field!r} in {ctx} must be a non-negative integer, got {value!r}"
        )
    return value


def _parse_value_config(v: dict, v_ctx: str) -> ValueConfig:
    _require_str(v.get("json_key"), "json_key", v_ctx)
    _require_str(v.get("label"), "label", v_ctx)
    raw_v_card = v.get("card", "basic")
    v_card_list = raw_v_card if isinstance(raw_v_card, list) else [raw_v_card]
    if not v_card_list:
        raise ValueError(f"'card' in {v_ctx} must be a non-empty list or string")
    for c in v_card_list:
        _check_enum(c, _VALID_CARD_TYPES, "card", v_ctx)
    if v.get("stale_after") is not None:
        _check_positive_int(v["stale_after"], "stale_after", v_ctx)
    if v.get("decimals") is not None:
        _check_non_negative_int(v["decimals"], "decimals", v_ctx)
    return ValueConfig(
        json_key=v["json_key"],
        label=v["label"],
        unit=v.get("unit"),
        stale_after=v.get("stale_after"),
        decimals=v.get("decimals"),
        card=v_card_list,
    )


def _parse_topics(raw_topics: list, ctx_prefix: str) -> list[TopicConfig]:
    topics = []
    for t in raw_topics:
        t_ctx = f"{ctx_prefix} / topic {t.get('topic', '?')!r} (broker_id={t.get('broker_id', '?')!r})"
        broker_id = _require_str(t.get("broker_id"), "broker_id", t_ctx)
        topic_str = _require_str(t.get("topic"), "topic", t_ctx)
        _check_enum(t.get("decoder", "plain"), _VALID_DECODERS, "decoder", t_ctx)
        raw_card = t.get("card", "basic")
        card_list = raw_card if isinstance(raw_card, list) else [raw_card]
        if not card_list:
            raise ValueError(f"'card' in {t_ctx} must be a non-empty list or string")
        for c in card_list:
            _check_enum(c, _VALID_CARD_TYPES, "card", t_ctx)
        if t.get("stale_after") is not None:
            _check_positive_int(t["stale_after"], "stale_after", t_ctx)
        if t.get("decimals") is not None:
            _check_non_negative_int(t["decimals"], "decimals", t_ctx)

        values = [
            _parse_value_config(v, f"{t_ctx} / value {v.get('json_key', '?')!r}")
            for v in t.get("values", [])
        ]

        if t.get("decoder") == "json" and not values:
            raise ValueError(
                f"'decoder' is 'json' but 'values' is empty in {t_ctx}. "
                f"Provide at least one entry in 'values', or use decoder 'plain'."
            )

        topics.append(TopicConfig(
            broker_id=broker_id,
            topic=topic_str,
            label=t.get("label", ""),
            unit=t.get("unit"),
            stale_after=t.get("stale_after"),
            decoder=t.get("decoder", "plain"),
            values=values,
            decimals=t.get("decimals"),
            card=card_list,
        ))
    return topics


def _parse_no_display_topics(raw: list, ctx: str) -> list[NoDisplayTopicConfig]:
    topics = []
    for t in raw:
        t_ctx = f"{ctx} / topic {t.get('topic', '?')!r} (broker_id={t.get('broker_id', '?')!r})"
        broker_id = _require_str(t.get("broker_id"), "broker_id", t_ctx)
        topic_str = _require_str(t.get("topic"), "topic", t_ctx)
        decoder = t.get("decoder", "plain")
        _check_enum(decoder, _VALID_DECODERS, "decoder", t_ctx)

        values = []
        for v in t.get("values", []):
            v_ctx = f"{t_ctx} / value {v.get('json_key', '?')!r}"
            _require_str(v.get("json_key"), "json_key", v_ctx)
            if v.get("decimals") is not None:
                _check_non_negative_int(v["decimals"], "decimals", v_ctx)
            values.append(NoDisplayValueConfig(json_key=v["json_key"], decimals=v.get("decimals")))

        if decoder == "json" and not values:
            raise ValueError(
                f"'decoder' is 'json' but 'values' is empty in {t_ctx}. "
                f"Provide at least one entry in 'values', or use decoder 'plain'."
            )

        topics.append(NoDisplayTopicConfig(
            broker_id=broker_id,
            topic=topic_str,
            decoder=decoder,
            values=values,
        ))
    return topics


def _parse_broker(b: dict) -> BrokerConfig:
    b_ctx = f"broker {b.get('id', '?')!r}"
    _require_str(b.get("id"), "id", b_ctx)
    _require_str(b.get("name"), "name", b_ctx)
    _require_str(b.get("host"), "host", b_ctx)
    port = b.get("port", 1883)
    if not isinstance(port, int) or isinstance(port, bool) or not (1 <= port <= 65535):
        raise ValueError(
            f"'port' in {b_ctx} must be an integer between 1 and 65535, got {port!r}"
        )
    tls = b.get("tls", False)
    if not isinstance(tls, bool):
        raise ValueError(f"'tls' in {b_ctx} must be a boolean, got {tls!r}")
    return BrokerConfig(
        id=b["id"],
        name=b["name"],
        host=b["host"],
        port=port,
        username=b.get("username"),
        password=b.get("password"),
        tls=tls,
    )


def _check_unique_broker_ids(brokers: list[BrokerConfig]) -> None:
    seen: set[str] = set()
    for broker in brokers:
        if broker.id in seen:
            raise ValueError(f"Duplicate broker id {broker.id!r}")
        seen.add(broker.id)


def _parse_tabs_section(raw_tabs: list) -> list[TabConfig]:
    tabs = []
    for tab_raw in raw_tabs:
        t_name = _require_str(tab_raw.get("name"), "name", f"tab {tab_raw.get('name', '?')!r}")
        tab_ctx = f"tab {t_name!r}"
        areas = []
        for a in tab_raw.get("areas", []):
            a_ctx = f"{tab_ctx} / area {a.get('name', '?')!r}"
            topics = _parse_topics(a.get("topics", []), a_ctx)
            areas.append(AreaConfig(name=a["name"], topics=topics))
        tabs.append(TabConfig(name=t_name, areas=areas))
    return tabs


def _validate_topic_broker_ids(
    tabs: list[TabConfig],
    no_display: list[NoDisplayTopicConfig],
    known_broker_ids: set[str],
) -> None:
    for tab in tabs:
        for area in tab.areas:
            for topic in area.topics:
                if topic.broker_id not in known_broker_ids:
                    raise ValueError(
                        f"Unknown broker_id {topic.broker_id!r} in tab {tab.name!r} / area {area.name!r} "
                        f"/ topic {topic.topic!r}. Known ids: {sorted(known_broker_ids)}"
                    )
    for nd in no_display:
        if nd.broker_id not in known_broker_ids:
            raise ValueError(
                f"Unknown broker_id {nd.broker_id!r} in no_display topic {nd.topic!r}. "
                f"Known ids: {sorted(known_broker_ids)}"
            )


def _validate_no_display(
    no_display: list[NoDisplayTopicConfig],
    tabs_keys: set[tuple[str, str]],
) -> None:
    seen: set[tuple[str, str]] = set()
    for nd in no_display:
        key = (nd.broker_id, nd.topic)
        if key in seen:
            raise ValueError(
                f"Duplicate (broker_id, topic) in no_display: {nd.broker_id!r} / {nd.topic!r}"
            )
        seen.add(key)
    for nd in no_display:
        key = (nd.broker_id, nd.topic)
        if key in tabs_keys:
            raise ValueError(
                f"(broker_id, topic) {nd.broker_id!r} / {nd.topic!r} appears in both tabs and no_display"
            )


def _parse_ui_section(data: dict) -> tuple[FontConfig, str]:
    ui_cfg = data.get("ui", {})
    fonts_cfg = ui_cfg.get("fonts", {})
    for font_field in ("title", "area", "label", "value", "unit", "timestamp"):
        raw = fonts_cfg.get(font_field)
        if raw is not None:
            _check_positive_int(raw, font_field, f"ui.fonts.{font_field!r}")
    fonts = FontConfig(
        title=fonts_cfg.get("title", FontConfig.title),
        area=fonts_cfg.get("area", FontConfig.area),
        label=fonts_cfg.get("label", FontConfig.label),
        value=fonts_cfg.get("value", FontConfig.value),
        unit=fonts_cfg.get("unit", FontConfig.unit),
        timestamp=fonts_cfg.get("timestamp", FontConfig.timestamp),
    )
    raw_title = ui_cfg.get("title", DEFAULT_TITLE)
    title = raw_title[:_TITLE_MAX_LEN - 3] + "..." if len(raw_title) > _TITLE_MAX_LEN else raw_title
    return fonts, title


def load_config(path: str) -> AppConfig:
    with open(path) as f:
        data = json.load(f)

    brokers = [_parse_broker(b) for b in data.get("brokers", [])]
    _check_unique_broker_ids(brokers)

    tabs = _parse_tabs_section(data.get("tabs", []))
    no_display = _parse_no_display_topics(data.get("no_display", []), "no_display")

    known_broker_ids = {b.id for b in brokers}
    _validate_topic_broker_ids(tabs, no_display, known_broker_ids)

    tabs_keys: set[tuple[str, str]] = {
        (topic.broker_id, topic.topic)
        for tab in tabs for area in tab.areas for topic in area.topics
    }
    _validate_no_display(no_display, tabs_keys)

    fonts, title = _parse_ui_section(data)

    raw_log_level = data.get("log_level", "INFO").upper()
    _check_enum(raw_log_level, _VALID_LOG_LEVELS, "log_level", "root")

    return AppConfig(brokers=brokers, tabs=tabs, no_display=no_display, fonts=fonts, title=title, log_level=raw_log_level)
