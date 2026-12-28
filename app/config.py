from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass, field
from datetime import datetime

logger = logging.getLogger(__name__)

# A card that shows a series gets the key (SERIES_BROKER_ID, series id, "plain").
# It cannot clash with a real topic, because broker ids must not be empty.
SERIES_BROKER_ID = ""


@dataclass
class SourceConfig:
    """One sensor of a series."""
    broker_id: str
    topic: str
    json_key: str | None = None  # None for a plain payload
    replaced: bool = False       # sensor is gone: show its history, do not subscribe
    start: float | None = None   # "from" as a timestamp, inclusive, on a full hour
    until: float | None = None   # timestamp, exclusive, on a full hour

    @property
    def key(self) -> tuple[str, str, str]:
        """The key its values are stored under."""
        return (self.broker_id, self.topic, self.json_key or "plain")

    @property
    def decoder(self) -> str:
        return "json" if self.json_key else "plain"

    def ended(self, now_ts: float) -> bool:
        return self.replaced or (self.until is not None and self.until <= now_ts)

    def includes(self, ts: float) -> bool:
        return (self.start is None or ts >= self.start) and (self.until is None or ts < self.until)


@dataclass
class SeriesConfig:
    """Several sensors shown as one: successive (replacement) or parallel (merge)."""
    id: str
    sources: list[SourceConfig]
    stale_after: int | None = None  # seconds before a source no longer counts

    @property
    def key(self) -> tuple[str, str, str]:
        return (SERIES_BROKER_ID, self.id, "plain")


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
    series: SeriesConfig | None = None  # set when the card shows a series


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
    series: list[SeriesConfig] = field(default_factory=list)
    no_display: list[TopicConfig] = field(default_factory=list)  # stored without a card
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


def _parse_time_limit(value: object, field: str, ctx: str) -> float | None:
    """Parse a local date or date and time; return its timestamp, rounded down to the hour."""
    if value is None:
        return None
    for fmt in ("%Y-%m-%d", "%Y-%m-%d %H:%M"):
        try:
            ts = datetime.strptime(value, fmt).astimezone().timestamp()
        except (TypeError, ValueError):
            continue
        return ts // 3600 * 3600
    raise ValueError(f"{field!r} in {ctx} must be 'YYYY-MM-DD' or 'YYYY-MM-DD HH:MM', got {value!r}")


def _parse_source(raw: dict, ctx_prefix: str) -> SourceConfig:
    ctx = f"{ctx_prefix} / source {raw.get('topic', '?')!r}"
    if raw.get("json_key") is not None:
        _require_str(raw["json_key"], "json_key", ctx)
    replaced = raw.get("replaced", False)
    if not isinstance(replaced, bool):
        raise ValueError(f"'replaced' in {ctx} must be a boolean, got {replaced!r}")
    source = SourceConfig(
        broker_id=_require_str(raw.get("broker_id"), "broker_id", ctx),
        topic=_require_str(raw.get("topic"), "topic", ctx),
        json_key=raw.get("json_key"),
        replaced=replaced,
        start=_parse_time_limit(raw.get("from"), "from", ctx),
        until=_parse_time_limit(raw.get("until"), "until", ctx),
    )
    if source.start is not None and source.until is not None and source.start >= source.until:
        raise ValueError(f"'from' must be before 'until' in {ctx}")
    return source


def _parse_series_section(raw_series: list, known_broker_ids: set[str]) -> list[SeriesConfig]:
    now_ts = time.time()
    series_list: list[SeriesConfig] = []
    for raw in raw_series:
        ctx = f"series {raw.get('id', '?')!r}"
        series_id = _require_str(raw.get("id"), "id", ctx)
        if any(s.id == series_id for s in series_list):
            raise ValueError(f"Duplicate series id {series_id!r}")
        sources = [_parse_source(s, ctx) for s in raw.get("sources", [])]
        if not sources:
            raise ValueError(f"'sources' in {ctx} must be a non-empty list")
        keys = set()
        for source in sources:
            if source.broker_id not in known_broker_ids:
                raise ValueError(
                    f"Unknown broker_id {source.broker_id!r} in {ctx} / source {source.topic!r}. "
                    f"Known ids: {sorted(known_broker_ids)}"
                )
            if source.key in keys:
                raise ValueError(f"Source {source.key!r} is listed twice in {ctx}")
            keys.add(source.key)
        stale_after = raw.get("stale_after")
        if stale_after is not None:
            _check_positive_int(stale_after, "stale_after", ctx)
        elif sum(not s.ended(now_ts) for s in sources) > 1:
            raise ValueError(
                f"'stale_after' is required in {ctx} because it has several active sources: "
                f"without it, a sensor that goes silent would stay in the mean"
            )
        series_list.append(SeriesConfig(series_id, sources, stale_after))
    return series_list


def _stored_keys(topic: TopicConfig) -> list[tuple[str, str, str]]:
    """The keys the values of a topic are stored under."""
    json_keys = [v.json_key for v in topic.values] if topic.decoder == "json" else ["plain"]
    return [(topic.broker_id, topic.topic, k) for k in json_keys]


def _check_series_usage(
    series_list: list[SeriesConfig], tabs: list[TabConfig], no_display: list[TopicConfig],
) -> None:
    """Check series against each other, the cards and the topics stored without a card."""
    now_ts = time.time()
    cards = [topic for tab in tabs for area in tab.areas for topic in area.topics]
    active_keys = set()  # what is subscribed and stored: by a card, a series or no_display
    decoders: dict[tuple[str, str], set[str]] = {}
    for topic in [card for card in cards if card.series is None] + no_display:
        active_keys.update(_stored_keys(topic))
        decoders.setdefault((topic.broker_id, topic.topic), set()).add(topic.decoder)
    # A series that no card uses is not subscribed, so its sources are not active.
    shown = [s for s in series_list if any(card.series is s for card in cards)]
    active_sources = [(s, src) for s in shown for src in s.sources if not src.ended(now_ts)]
    for _, source in active_sources:
        active_keys.add(source.key)
        decoders.setdefault((source.broker_id, source.topic), set()).add(source.decoder)

    for series, source in active_sources:
        if len(decoders[(source.broker_id, source.topic)]) > 1:
            raise ValueError(
                f"Topic {source.topic!r} in series {series.id!r} is used both as plain and as JSON"
            )
    for series in series_list:
        for source in series.sources:
            if source.replaced and source.until is None and source.key in active_keys:
                raise ValueError(
                    f"Source {source.topic!r} in series {series.id!r} is 'replaced' but still in use "
                    f"elsewhere. Add 'until', so that its new values do not enter this series"
                )
        if series not in shown:
            logger.warning("Series %r is not used by any card and is not subscribed", series.id)
            continue
        stored = {source.key for source in series.sources if not source.ended(now_ts)}
        for topic in no_display:
            if stored.intersection(_stored_keys(topic)):
                logger.warning(
                    "Topic %r in 'no_display' is already stored as a source of series %r",
                    topic.topic, series.id,
                )


# Fields that make no sense on a card that shows a series.
_NOT_WITH_SERIES = ("broker_id", "topic", "decoder", "values", "stale_after")


def _parse_topics(
    raw_topics: list, ctx_prefix: str, series_by_id: dict[str, SeriesConfig],
) -> list[TopicConfig]:
    topics = []
    for t in raw_topics:
        series = None
        if "series" in t:
            s_ctx = f"{ctx_prefix} / series {t['series']!r}"
            series = series_by_id.get(_require_str(t["series"], "series", s_ctx))
            if series is None:
                raise ValueError(f"Unknown series in {s_ctx}. Known ids: {sorted(series_by_id)}")
            for name in _NOT_WITH_SERIES:
                if name in t:
                    raise ValueError(f"{name!r} cannot be combined with 'series' in {s_ctx}")
            # From here on it is a plain topic stored under the key of the series.
            t = {**t, "topic": series.id, "stale_after": series.stale_after}
        t_ctx = f"{ctx_prefix} / topic {t.get('topic', '?')!r} (broker_id={t.get('broker_id', '?')!r})"
        broker_id = SERIES_BROKER_ID if series else _require_str(t.get("broker_id"), "broker_id", t_ctx)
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
            series=series,
        ))
    return topics


# Fields that only make sense on a card.
_DISPLAY_FIELDS = ("label", "unit", "decimals", "card", "stale_after")


def _parse_no_display(raw_topics: list, known_broker_ids: set[str]) -> list[TopicConfig]:
    """Parse the topics that are subscribed and stored without a card."""
    topics: list[TopicConfig] = []
    for t in raw_topics:
        t_ctx = f"no_display / topic {t.get('topic', '?')!r} (broker_id={t.get('broker_id', '?')!r})"
        broker_id = _require_str(t.get("broker_id"), "broker_id", t_ctx)
        topic_str = _require_str(t.get("topic"), "topic", t_ctx)
        if broker_id not in known_broker_ids:
            raise ValueError(f"Unknown broker_id {broker_id!r} in {t_ctx}. Known ids: {sorted(known_broker_ids)}")
        if any((p.broker_id, p.topic) == (broker_id, topic_str) for p in topics):
            raise ValueError(f"Duplicate (broker_id, topic) in no_display: {broker_id!r} / {topic_str!r}")
        decoder = _check_enum(t.get("decoder", "plain"), _VALID_DECODERS, "decoder", t_ctx)
        raw_values = t.get("values", [])
        if decoder == "json" and not raw_values:
            raise ValueError(
                f"'decoder' is 'json' but 'values' is empty in {t_ctx}. "
                f"Provide at least one entry in 'values', or use decoder 'plain'."
            )
        if decoder == "plain" and "values" in t:
            raise ValueError(f"'values' needs decoder 'json' in {t_ctx}")
        json_keys = [_require_str(v.get("json_key"), "json_key", t_ctx) for v in raw_values]
        if len(set(json_keys)) < len(json_keys):
            raise ValueError(f"A 'json_key' is listed twice in {t_ctx}")
        for name in _DISPLAY_FIELDS:
            if name in t or any(name in v for v in raw_values):
                raise ValueError(f"{name!r} is a display field and is not allowed in {t_ctx}")
        topics.append(TopicConfig(
            broker_id=broker_id,
            topic=topic_str,
            decoder=decoder,
            values=[ValueConfig(json_key=k, label="") for k in json_keys],
        ))
    return topics


def _check_no_display_not_on_cards(no_display: list[TopicConfig], tabs: list[TabConfig]) -> None:
    on_cards = {(t.broker_id, t.topic) for tab in tabs for area in tab.areas for t in area.topics}
    for topic in no_display:
        if (topic.broker_id, topic.topic) in on_cards:
            raise ValueError(
                f"(broker_id, topic) {topic.broker_id!r} / {topic.topic!r} appears in both tabs and no_display"
            )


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


def _parse_tabs_section(raw_tabs: list, series_by_id: dict[str, SeriesConfig]) -> list[TabConfig]:
    tabs = []
    for tab_raw in raw_tabs:
        t_name = _require_str(tab_raw.get("name"), "name", f"tab {tab_raw.get('name', '?')!r}")
        tab_ctx = f"tab {t_name!r}"
        areas = []
        for a in tab_raw.get("areas", []):
            a_ctx = f"{tab_ctx} / area {a.get('name', '?')!r}"
            topics = _parse_topics(a.get("topics", []), a_ctx, series_by_id)
            areas.append(AreaConfig(name=a["name"], topics=topics))
        tabs.append(TabConfig(name=t_name, areas=areas))
    return tabs


def _validate_topic_broker_ids(
    tabs: list[TabConfig],
    known_broker_ids: set[str],
) -> None:
    for tab in tabs:
        for area in tab.areas:
            for topic in area.topics:
                if topic.series is None and topic.broker_id not in known_broker_ids:
                    raise ValueError(
                        f"Unknown broker_id {topic.broker_id!r} in tab {tab.name!r} / area {area.name!r} "
                        f"/ topic {topic.topic!r}. Known ids: {sorted(known_broker_ids)}"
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

    known_broker_ids = {b.id for b in brokers}
    series_list = _parse_series_section(data.get("series", []), known_broker_ids)
    tabs = _parse_tabs_section(data.get("tabs", []), {s.id: s for s in series_list})
    no_display = _parse_no_display(data.get("no_display", []), known_broker_ids)

    _validate_topic_broker_ids(tabs, known_broker_ids)
    _check_no_display_not_on_cards(no_display, tabs)
    _check_series_usage(series_list, tabs, no_display)

    fonts, title = _parse_ui_section(data)

    raw_log_level = data.get("log_level", "INFO").upper()
    _check_enum(raw_log_level, _VALID_LOG_LEVELS, "log_level", "root")

    return AppConfig(
        brokers=brokers, tabs=tabs, series=series_list, no_display=no_display,
        fonts=fonts, title=title, log_level=raw_log_level,
    )
