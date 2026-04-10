from __future__ import annotations

import json
import os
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


@dataclass
class AppConfig:
    brokers: list[BrokerConfig] = field(default_factory=list)
    fonts: FontConfig = field(default_factory=FontConfig)
    title: str = DEFAULT_TITLE


def load_config(path: Optional[str] = None) -> AppConfig:
    if path is None:
        path = os.getenv("CONFIG_PATH", "/config/config.json")

    with open(path, "r") as f:
        data = json.load(f)

    brokers = []
    for b in data.get("brokers", []):
        areas = []
        for a in b.get("areas", []):
            topics = []
            for t in a.get("topics", []):
                values = [
                    ValueConfig(
                        json_key=v["json_key"],
                        label=v["label"],
                        unit=v.get("unit"),
                        stale_after=v.get("stale_after"),
                        decimals=v.get("decimals"),
                        card=v.get("card", "basic"),
                    )
                    for v in t.get("values", [])
                ]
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
            port=b.get("port", 1883),
            username=b.get("username"),
            password=b.get("password"),
            areas=areas,
        ))

    ui_cfg = data.get("ui", {})
    fonts_cfg = ui_cfg.get("fonts", {})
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
