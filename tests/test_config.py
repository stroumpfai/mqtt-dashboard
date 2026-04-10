import json
import sys
import tempfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent / "app"))

from config import load_config, DEFAULT_TITLE, TopicConfig, ValueConfig


def _write_config(data: dict) -> str:
    f = tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False)
    json.dump(data, f)
    f.close()
    return f.name


BASE = {"brokers": []}


class TestTitle:
    def test_default_when_missing(self):
        path = _write_config(BASE)
        cfg = load_config(path)
        assert cfg.title == DEFAULT_TITLE

    def test_custom_title(self):
        path = _write_config({**BASE, "ui": {"title": "My Home"}})
        cfg = load_config(path)
        assert cfg.title == "My Home"

    def test_exactly_32_chars_not_truncated(self):
        title = "A" * 32
        path = _write_config({**BASE, "ui": {"title": title}})
        cfg = load_config(path)
        assert cfg.title == title

    def test_33_chars_truncated_with_ellipsis(self):
        title = "A" * 33
        path = _write_config({**BASE, "ui": {"title": title}})
        cfg = load_config(path)
        assert cfg.title == "A" * 29 + "..."
        assert len(cfg.title) == 32

    def test_long_title_truncated(self):
        title = "My Very Long Dashboard Title That Exceeds The Limit"
        path = _write_config({**BASE, "ui": {"title": title}})
        cfg = load_config(path)
        assert cfg.title.endswith("...")
        assert len(cfg.title) == 32


BROKER_WITH_TOPIC = {
    "brokers": [
        {
            "id": "b",
            "name": "B",
            "host": "localhost",
            "areas": [
                {
                    "name": "A",
                    "topics": [
                        {"topic": "t/1", "label": "T1"},
                    ],
                }
            ],
        }
    ]
}

BROKER_WITH_JSON_TOPIC = {
    "brokers": [
        {
            "id": "b",
            "name": "B",
            "host": "localhost",
            "areas": [
                {
                    "name": "A",
                    "topics": [
                        {
                            "topic": "t/1",
                            "label": "T1",
                            "decoder": "json",
                            "values": [{"json_key": "temp", "label": "Temp"}],
                        }
                    ],
                }
            ],
        }
    ]
}


class TestCardField:
    def test_topic_card_defaults_to_basic(self):
        path = _write_config(BROKER_WITH_TOPIC)
        cfg = load_config(path)
        assert cfg.brokers[0].areas[0].topics[0].card == "basic"

    def test_topic_card_minmax_loaded(self):
        data = json.loads(json.dumps(BROKER_WITH_TOPIC))
        data["brokers"][0]["areas"][0]["topics"][0]["card"] = "minmax"
        path = _write_config(data)
        cfg = load_config(path)
        assert cfg.brokers[0].areas[0].topics[0].card == "minmax"

    def test_value_card_defaults_to_basic(self):
        path = _write_config(BROKER_WITH_JSON_TOPIC)
        cfg = load_config(path)
        assert cfg.brokers[0].areas[0].topics[0].values[0].card == "basic"

    def test_value_card_minmax_loaded(self):
        data = json.loads(json.dumps(BROKER_WITH_JSON_TOPIC))
        data["brokers"][0]["areas"][0]["topics"][0]["values"][0]["card"] = "minmax"
        path = _write_config(data)
        cfg = load_config(path)
        assert cfg.brokers[0].areas[0].topics[0].values[0].card == "minmax"
