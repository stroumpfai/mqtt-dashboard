from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Optional


@dataclass
class ValueConfig:
    json_key: str
    label: str
    unit: Optional[str] = None
    stale_after: Optional[int] = None  # seconds before value is considered stale
    decimals: Optional[int] = None     # decimal places to round float values to
    card: str = "basic"                # card type: "basic" or "minmax"


@dataclass
class TopicConfig:
    topic: str
    label: str = ""
    unit: Optional[str] = None
    stale_after: Optional[int] = None  # seconds before value is considered stale
    decoder: str = "plain"
    values: list[ValueConfig] = field(default_factory=list)
    decimals: Optional[int] = None     # decimal places to round float values to
    card: str = "basic"                # card type: "basic" or "minmax"


@dataclass
class AreaConfig:
    name: str
    topics: list[TopicConfig] = field(default_factory=list)


@dataclass
class BrokerConfig:
    id: str
    name: str
    host: str
    port: int = 1883
    username: Optional[str] = None
    password: Optional[str] = None
    areas: list[AreaConfig] = field(default_factory=list)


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
_VALID_CARD_TYPES = {"basic", "minmax"}


@dataclass
class AppConfig:
    brokers: list[BrokerConfig] = field(default_factory=list)
    fonts: FontConfig = field(default_factory=FontConfig)
    title: str = DEFAULT_TITLE


# ---------------------------------------------------------------------------
# Validation helpers
# ---------------------------------------------------------------------------

def _require(value: object, field: str, ctx: str) -> object:
    if value is None or (isinstance(value, str) and not value.strip()):
        raise ValueError(f"Missing required field {field!r} in {ctx}")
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


def load_config(path: str) -> AppConfig:
    with open(path) as f:
        data = json.load(f)

    brokers = []
    for b in data.get("brokers", []):
        b_ctx = f"broker {b.get('id', '?')!r}"
        _require(b.get("id"), "id", b_ctx)
        _require(b.get("name"), "name", b_ctx)
        _require(b.get("host"), "host", b_ctx)
        port = b.get("port", 1883)
        if not isinstance(port, int) or isinstance(port, bool) or not (1 <= port <= 65535):
            raise ValueError(
                f"'port' in {b_ctx} must be an integer between 1 and 65535, got {port!r}"
            )

        areas = []
        for a in b.get("areas", []):
            a_ctx = f"{b_ctx} / area {a.get('name', '?')!r}"
            topics = []
            for t in a.get("topics", []):
                t_ctx = f"{a_ctx} / topic {t.get('topic', '?')!r}"
                _require(t.get("topic"), "topic", t_ctx)
                _check_enum(t.get("decoder", "plain"), _VALID_DECODERS, "decoder", t_ctx)
                _check_enum(t.get("card", "basic"), _VALID_CARD_TYPES, "card", t_ctx)
                if t.get("stale_after") is not None:
                    _check_positive_int(t["stale_after"], "stale_after", t_ctx)
                if t.get("decimals") is not None:
                    _check_non_negative_int(t["decimals"], "decimals", t_ctx)

                values = []
                for v in t.get("values", []):
                    v_ctx = f"{t_ctx} / value {v.get('json_key', '?')!r}"
                    _require(v.get("json_key"), "json_key", v_ctx)
                    _require(v.get("label"), "label", v_ctx)
                    _check_enum(v.get("card", "basic"), _VALID_CARD_TYPES, "card", v_ctx)
                    if v.get("stale_after") is not None:
                        _check_positive_int(v["stale_after"], "stale_after", v_ctx)
                    if v.get("decimals") is not None:
                        _check_non_negative_int(v["decimals"], "decimals", v_ctx)
                    values.append(ValueConfig(
                        json_key=v["json_key"],
                        label=v["label"],
                        unit=v.get("unit"),
                        stale_after=v.get("stale_after"),
                        decimals=v.get("decimals"),
                        card=v.get("card", "basic"),
                    ))
                topics.append(TopicConfig(
                    topic=t["topic"],
                    label=t.get("label", ""),
                    unit=t.get("unit"),
                    stale_after=t.get("stale_after"),
                    decoder=t.get("decoder", "plain"),
                    values=values,
                    decimals=t.get("decimals"),
                    card=t.get("card", "basic"),
                ))
            areas.append(AreaConfig(name=a["name"], topics=topics))

        brokers.append(BrokerConfig(
            id=b["id"],
            name=b["name"],
            host=b["host"],
            port=port,
            username=b.get("username"),
            password=b.get("password"),
            areas=areas,
        ))

    seen_ids: set[str] = set()
    for broker in brokers:
        if broker.id in seen_ids:
            raise ValueError(f"Duplicate broker id {broker.id!r}")
        seen_ids.add(broker.id)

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
    if len(raw_title) > _TITLE_MAX_LEN:
        title = raw_title[:_TITLE_MAX_LEN - 3] + "..."
    else:
        title = raw_title

    return AppConfig(brokers=brokers, fonts=fonts, title=title)
