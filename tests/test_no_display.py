"""Topics that are subscribed and stored without a card (spec/no-card-topics.md)."""
from __future__ import annotations

import json
import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest

sys.modules.setdefault("aiomqtt", MagicMock())
sys.path.insert(0, str(Path(__file__).parent.parent / "app"))

from config import load_config  # noqa: E402
from mqtt_manager import _build_broker_topic_maps  # noqa: E402

JSON_ENTRY = {"broker_id": "b", "topic": "t/env", "decoder": "json", "values": [{"json_key": "temp"}]}


@pytest.fixture
def load(tmp_path):
    def _load(no_display: list, cards: list | None = None, series: list | None = None):
        path = tmp_path / "config.json"
        path.write_text(json.dumps({
            "brokers": [{"id": "b", "name": "B", "host": "localhost"}],
            "no_display": no_display,
            "series": series or [],
            "tabs": [{"name": "T", "areas": [{"name": "A", "topics": cards or []}]}],
        }))
        return load_config(str(path))
    return _load


def _topic_map(cfg) -> dict:
    return _build_broker_topic_maps(cfg.brokers, cfg.tabs, cfg.no_display)["b"]


class TestConfig:
    def test_plain_and_json_entries(self, load):
        plain, env = load([{"broker_id": "b", "topic": "t/raw"}, JSON_ENTRY]).no_display
        assert (plain.broker_id, plain.topic, plain.decoder, plain.values) == ("b", "t/raw", "plain", [])
        assert (env.decoder, [v.json_key for v in env.values]) == ("json", ["temp"])

    def test_absent_means_none(self, tmp_path):
        path = tmp_path / "config.json"
        path.write_text(json.dumps({"brokers": []}))
        assert load_config(str(path)).no_display == []

    @pytest.mark.parametrize("entry, match", [
        ({"topic": "t/raw"}, "'broker_id'"),
        ({"broker_id": "b"}, "'topic'"),
        ({"broker_id": "x", "topic": "t/raw"}, "Unknown broker_id"),
        ({"broker_id": "b", "topic": "t/raw", "decoder": "xml"}, "'decoder'"),
        ({"broker_id": "b", "topic": "t/raw", "decoder": "json"}, "'values' is empty"),
        ({"broker_id": "b", "topic": "t/raw", "decoder": "json", "values": []}, "'values' is empty"),
        ({"broker_id": "b", "topic": "t/raw", "values": [{"json_key": "temp"}]}, "needs decoder 'json'"),
        ({**JSON_ENTRY, "values": [{}]}, "'json_key'"),
        ({**JSON_ENTRY, "values": [{"json_key": "temp"}, {"json_key": "temp"}]}, "listed twice"),
    ])
    def test_invalid_entries(self, load, entry, match):
        with pytest.raises(ValueError, match=match):
            load([entry])

    @pytest.mark.parametrize("field, value", [
        ("label", "Raw"), ("unit", "°C"), ("decimals", 1), ("card", "basic"), ("stale_after", 60),
    ])
    def test_display_fields_are_rejected(self, load, field, value):
        with pytest.raises(ValueError, match="display field"):
            load([{"broker_id": "b", "topic": "t/raw", field: value}])
        with pytest.raises(ValueError, match="display field"):
            load([{**JSON_ENTRY, "values": [{"json_key": "temp", field: value}]}])

    def test_duplicate_entry(self, load):
        with pytest.raises(ValueError, match="Duplicate"):
            load([{"broker_id": "b", "topic": "t/raw"}, {"broker_id": "b", "topic": "t/raw", "decoder": "plain"}])

    def test_topic_on_a_card_cannot_be_no_display(self, load):
        with pytest.raises(ValueError, match="both tabs and no_display"):
            load([{"broker_id": "b", "topic": "t/raw"}], cards=[{"broker_id": "b", "topic": "t/raw"}])


class TestWithSeries:
    CARD = [{"series": "s"}]

    def test_replaced_source_needs_until(self, load):
        no_display = [{"broker_id": "b", "topic": "t/old"}]
        new = {"broker_id": "b", "topic": "t/new"}
        with pytest.raises(ValueError, match="Add 'until'"):
            load(no_display, self.CARD, [
                {"id": "s", "sources": [{"broker_id": "b", "topic": "t/old", "replaced": True}, new]},
            ])
        load(no_display, self.CARD, [
            {"id": "s", "sources": [{"broker_id": "b", "topic": "t/old", "until": "2026-01-10"}, new]},
        ])

    @pytest.mark.parametrize("entry, source", [
        ({"broker_id": "b", "topic": "t/env"}, {"broker_id": "b", "topic": "t/env", "json_key": "temp"}),
        (JSON_ENTRY, {"broker_id": "b", "topic": "t/env"}),
    ])
    def test_topic_used_as_plain_and_json(self, load, entry, source):
        with pytest.raises(ValueError, match="both as plain and as JSON"):
            load([entry], self.CARD, [{"id": "s", "sources": [source]}])

    def test_source_of_a_shown_series_warns(self, load, caplog):
        load([{"broker_id": "b", "topic": "t/a"}], self.CARD,
             [{"id": "s", "sources": [{"broker_id": "b", "topic": "t/a"}]}])
        assert "already stored as a source of series 's'" in caplog.text

    def test_other_key_of_a_series_topic_does_not_warn(self, load, caplog):
        cfg = load([{**JSON_ENTRY, "values": [{"json_key": "hum"}]}], self.CARD,
                   [{"id": "s", "sources": [{"broker_id": "b", "topic": "t/env", "json_key": "temp"}]}])
        assert "already stored" not in caplog.text
        assert [v.json_key for v in _topic_map(cfg)["t/env"].values] == ["temp", "hum"]


class TestSubscriptions:
    def test_entries_are_subscribed_next_to_the_cards(self, load):
        cfg = load([{"broker_id": "b", "topic": "t/raw"}, JSON_ENTRY], cards=[{"broker_id": "b", "topic": "t/card"}])
        topics = _topic_map(cfg)
        assert list(topics) == ["t/card", "t/raw", "t/env"]
        assert (topics["t/env"].decoder, [v.json_key for v in topics["t/env"].values]) == ("json", ["temp"])

    def test_without_no_display_only_cards_are_subscribed(self, load):
        cfg = load([], cards=[{"broker_id": "b", "topic": "t/card"}])
        assert list(_build_broker_topic_maps(cfg.brokers, cfg.tabs)["b"]) == ["t/card"]
