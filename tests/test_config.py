import json
import sys
import tempfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent / "app"))

from config import load_config, DEFAULT_TITLE, TopicConfig, ValueConfig, TabConfig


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
    "brokers": [{"id": "b", "name": "B", "host": "localhost"}],
    "tabs": [{"name": "Tab1", "areas": [{"name": "A", "topics": [{"broker_id": "b", "topic": "t/1", "label": "T1"}]}]}],
}

BROKER_WITH_JSON_TOPIC = {
    "brokers": [{"id": "b", "name": "B", "host": "localhost"}],
    "tabs": [{"name": "Tab1", "areas": [{"name": "A", "topics": [{"broker_id": "b", "topic": "t/1", "label": "T1", "decoder": "json", "values": [{"json_key": "temp", "label": "Temp"}]}]}]}],
}


class TestCardField:
    def test_topic_card_defaults_to_basic(self):
        path = _write_config(BROKER_WITH_TOPIC)
        cfg = load_config(path)
        assert cfg.tabs[0].areas[0].topics[0].card == ["basic"]

    def test_topic_card_minmax_loaded(self):
        data = json.loads(json.dumps(BROKER_WITH_TOPIC))
        data["tabs"][0]["areas"][0]["topics"][0]["card"] = "minmax"
        path = _write_config(data)
        cfg = load_config(path)
        assert cfg.tabs[0].areas[0].topics[0].card == ["minmax"]

    def test_value_card_defaults_to_basic(self):
        path = _write_config(BROKER_WITH_JSON_TOPIC)
        cfg = load_config(path)
        assert cfg.tabs[0].areas[0].topics[0].values[0].card == ["basic"]

    def test_value_card_minmax_loaded(self):
        data = json.loads(json.dumps(BROKER_WITH_JSON_TOPIC))
        data["tabs"][0]["areas"][0]["topics"][0]["values"][0]["card"] = "minmax"
        path = _write_config(data)
        cfg = load_config(path)
        assert cfg.tabs[0].areas[0].topics[0].values[0].card == ["minmax"]

    def test_value_empty_card_list_raises(self):
        path = _write_config(_cfg_with_value(card=[]))
        with pytest.raises(ValueError, match="'card'"):
            load_config(path)


def _broker(**overrides):
    """Minimal valid broker dict, with optional field overrides."""
    base = {"id": "b", "name": "B", "host": "localhost"}
    return {**base, **overrides}


def _topic(**overrides):
    base = {"broker_id": "b", "topic": "t/1"}
    return {**base, **overrides}


def _value(**overrides):
    base = {"json_key": "temp", "label": "Temp"}
    return {**base, **overrides}


def _cfg_with_topic(**topic_overrides):
    return {
        "brokers": [_broker()],
        "tabs": [{"name": "Tab1", "areas": [{"name": "A", "topics": [_topic(**topic_overrides)]}]}],
    }


def _cfg_with_value(**value_overrides):
    return {
        "brokers": [_broker()],
        "tabs": [{"name": "Tab1", "areas": [{"name": "A", "topics": [
            {"broker_id": "b", "topic": "t/1", "decoder": "json", "values": [_value(**value_overrides)]}
        ]}]}],
    }


class TestValidationBroker:
    def test_missing_id_raises(self):
        path = _write_config({"brokers": [{"name": "B", "host": "localhost"}]})
        with pytest.raises(ValueError, match="'id'"):
            load_config(path)

    def test_empty_id_raises(self):
        path = _write_config({"brokers": [_broker(id="")]})
        with pytest.raises(ValueError, match="'id'"):
            load_config(path)

    def test_missing_name_raises(self):
        path = _write_config({"brokers": [{"id": "b", "host": "localhost"}]})
        with pytest.raises(ValueError, match="'name'"):
            load_config(path)

    def test_missing_host_raises(self):
        path = _write_config({"brokers": [{"id": "b", "name": "B"}]})
        with pytest.raises(ValueError, match="'host'"):
            load_config(path)

    def test_empty_host_raises(self):
        path = _write_config({"brokers": [_broker(host="")]})
        with pytest.raises(ValueError, match="'host'"):
            load_config(path)

    def test_port_zero_raises(self):
        path = _write_config({"brokers": [_broker(port=0)]})
        with pytest.raises(ValueError, match="'port'"):
            load_config(path)

    def test_port_too_high_raises(self):
        path = _write_config({"brokers": [_broker(port=65536)]})
        with pytest.raises(ValueError, match="'port'"):
            load_config(path)

    def test_port_string_raises(self):
        path = _write_config({"brokers": [_broker(port="1883")]})
        with pytest.raises(ValueError, match="'port'"):
            load_config(path)

    def test_port_1_accepted(self):
        path = _write_config({"brokers": [_broker(port=1)]})
        cfg = load_config(path)
        assert cfg.brokers[0].port == 1

    def test_port_65535_accepted(self):
        path = _write_config({"brokers": [_broker(port=65535)]})
        cfg = load_config(path)
        assert cfg.brokers[0].port == 65535

    def test_error_message_contains_broker_id(self):
        path = _write_config({"brokers": [_broker(id="home-broker", host="")]})
        with pytest.raises(ValueError, match="home-broker"):
            load_config(path)


class TestValidationTopic:
    def test_missing_topic_raises(self):
        path = _write_config({
            "brokers": [_broker()],
            "tabs": [{"name": "T", "areas": [{"name": "A", "topics": [{"broker_id": "b", "label": "T"}]}]}],
        })
        with pytest.raises(ValueError, match="'topic'"):
            load_config(path)

    def test_invalid_decoder_raises(self):
        path = _write_config(_cfg_with_topic(decoder="xml"))
        with pytest.raises(ValueError, match="'decoder'"):
            load_config(path)

    def test_invalid_card_raises(self):
        path = _write_config(_cfg_with_topic(card="minnmax"))
        with pytest.raises(ValueError, match="'card'"):
            load_config(path)

    def test_stale_after_zero_raises(self):
        path = _write_config(_cfg_with_topic(stale_after=0))
        with pytest.raises(ValueError, match="'stale_after'"):
            load_config(path)

    def test_stale_after_negative_raises(self):
        path = _write_config(_cfg_with_topic(stale_after=-10))
        with pytest.raises(ValueError, match="'stale_after'"):
            load_config(path)

    def test_stale_after_string_raises(self):
        path = _write_config(_cfg_with_topic(stale_after="60"))
        with pytest.raises(ValueError, match="'stale_after'"):
            load_config(path)

    def test_decimals_negative_raises(self):
        path = _write_config(_cfg_with_topic(decimals=-1))
        with pytest.raises(ValueError, match="'decimals'"):
            load_config(path)

    def test_decimals_zero_accepted(self):
        path = _write_config(_cfg_with_topic(decimals=0))
        cfg = load_config(path)
        assert cfg.tabs[0].areas[0].topics[0].decimals == 0

    def test_stale_after_positive_accepted(self):
        path = _write_config(_cfg_with_topic(stale_after=300))
        cfg = load_config(path)
        assert cfg.tabs[0].areas[0].topics[0].stale_after == 300

    def test_error_message_contains_topic_path(self):
        path = _write_config(_cfg_with_topic(card="bad"))
        with pytest.raises(ValueError, match="t/1"):
            load_config(path)


class TestValidationValue:
    def test_missing_json_key_raises(self):
        path = _write_config(_cfg_with_value(json_key=""))
        with pytest.raises(ValueError, match="'json_key'"):
            load_config(path)

    def test_missing_label_raises(self):
        path = _write_config(_cfg_with_value(label=""))
        with pytest.raises(ValueError, match="'label'"):
            load_config(path)

    def test_invalid_card_raises(self):
        path = _write_config(_cfg_with_value(card="fancy"))
        with pytest.raises(ValueError, match="'card'"):
            load_config(path)

    def test_stale_after_zero_raises(self):
        path = _write_config(_cfg_with_value(stale_after=0))
        with pytest.raises(ValueError, match="'stale_after'"):
            load_config(path)

    def test_decimals_negative_raises(self):
        path = _write_config(_cfg_with_value(decimals=-1))
        with pytest.raises(ValueError, match="'decimals'"):
            load_config(path)

    def test_decimals_zero_accepted(self):
        path = _write_config(_cfg_with_value(decimals=0))
        cfg = load_config(path)
        assert cfg.tabs[0].areas[0].topics[0].values[0].decimals == 0


class TestValidationFonts:
    def test_font_size_zero_raises(self):
        path = _write_config({**BASE, "ui": {"fonts": {"value": 0}}})
        with pytest.raises(ValueError, match="'value'"):
            load_config(path)

    def test_font_size_negative_raises(self):
        path = _write_config({**BASE, "ui": {"fonts": {"label": -4}}})
        with pytest.raises(ValueError, match="'label'"):
            load_config(path)

    def test_font_size_string_raises(self):
        path = _write_config({**BASE, "ui": {"fonts": {"title": "24px"}}})
        with pytest.raises(ValueError, match="'title'"):
            load_config(path)

    def test_valid_font_sizes_accepted(self):
        path = _write_config({**BASE, "ui": {"fonts": {"value": 48, "label": 10}}})
        cfg = load_config(path)
        assert cfg.fonts.value == 48
        assert cfg.fonts.label == 10


class TestCardFieldList:
    def test_topic_card_sparkline_string(self):
        """String 'sparkline' is normalised to ['sparkline']."""
        path = _write_config(_cfg_with_topic(card="sparkline"))
        cfg = load_config(path)
        assert cfg.tabs[0].areas[0].topics[0].card == ["sparkline"]

    def test_topic_card_list_basic_sparkline(self):
        """List ['basic', 'sparkline'] is accepted and preserved."""
        path = _write_config(_cfg_with_topic(card=["basic", "sparkline"]))
        cfg = load_config(path)
        assert cfg.tabs[0].areas[0].topics[0].card == ["basic", "sparkline"]

    def test_topic_card_list_minmax(self):
        """List ['minmax'] is accepted."""
        path = _write_config(_cfg_with_topic(card=["minmax"]))
        cfg = load_config(path)
        assert cfg.tabs[0].areas[0].topics[0].card == ["minmax"]

    def test_topic_card_list_all_types(self):
        """All three card types together are accepted."""
        path = _write_config(_cfg_with_topic(card=["basic", "minmax", "sparkline"]))
        cfg = load_config(path)
        assert cfg.tabs[0].areas[0].topics[0].card == ["basic", "minmax", "sparkline"]

    def test_topic_card_empty_list_raises(self):
        """An empty list is rejected."""
        path = _write_config(_cfg_with_topic(card=[]))
        with pytest.raises(ValueError, match="'card'"):
            load_config(path)

    def test_topic_card_invalid_in_list_raises(self):
        """A list containing an invalid type is rejected."""
        path = _write_config(_cfg_with_topic(card=["basic", "invalid"]))
        with pytest.raises(ValueError, match="'card'"):
            load_config(path)

    def test_value_card_sparkline_list(self):
        """['sparkline'] is valid for ValueConfig.card."""
        path = _write_config(_cfg_with_value(card=["sparkline"]))
        cfg = load_config(path)
        assert cfg.tabs[0].areas[0].topics[0].values[0].card == ["sparkline"]


class TestLogLevel:
    def test_default_is_info(self):
        path = _write_config(BASE)
        cfg = load_config(path)
        assert cfg.log_level == "INFO"

    def test_valid_levels(self):
        for level in ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"):
            path = _write_config({**BASE, "log_level": level})
            cfg = load_config(path)
            assert cfg.log_level == level

    def test_case_insensitive(self):
        path = _write_config({**BASE, "log_level": "debug"})
        cfg = load_config(path)
        assert cfg.log_level == "DEBUG"

    def test_invalid_level_raises(self):
        path = _write_config({**BASE, "log_level": "VERBOSE"})
        with pytest.raises(ValueError, match="log_level"):
            load_config(path)


class TestMiscValidation:
    def test_missing_brokers_key_defaults_to_empty(self):
        path = _write_config({})
        cfg = load_config(path)
        assert cfg.brokers == []

    def test_malformed_json_raises(self):
        import tempfile
        f = tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False)
        f.write("{invalid json")
        f.close()
        with pytest.raises(json.JSONDecodeError):
            load_config(f.name)

    def test_tls_non_boolean_raises(self):
        path = _write_config({"brokers": [_broker(tls="true")]})
        with pytest.raises(ValueError, match="'tls'"):
            load_config(path)

    def test_port_negative_raises(self):
        path = _write_config({"brokers": [_broker(port=-1)]})
        with pytest.raises(ValueError, match="'port'"):
            load_config(path)

    def test_port_bool_raises(self):
        # True == 1 numerically, but bool is explicitly rejected
        path = _write_config({"brokers": [_broker(port=True)]})
        with pytest.raises(ValueError, match="'port'"):
            load_config(path)

    def test_duplicate_broker_ids_raises(self):
        cfg = {
            "brokers": [
                _broker(id="dup", name="B1"),
                _broker(id="dup", name="B2"),
            ]
        }
        path = _write_config(cfg)
        with pytest.raises(ValueError, match="dup"):
            load_config(path)

    def test_json_decoder_without_values_raises(self):
        path = _write_config(_cfg_with_topic(decoder="json"))
        with pytest.raises(ValueError, match="values"):
            load_config(path)

    def test_username_without_password_accepted(self):
        path = _write_config({"brokers": [_broker(username="user")]})
        cfg = load_config(path)
        assert cfg.brokers[0].username == "user"
        assert cfg.brokers[0].password is None

    def test_fonts_default_when_missing(self):
        from config import FontConfig
        path = _write_config(BASE)
        cfg = load_config(path)
        defaults = FontConfig()
        assert cfg.fonts.title == defaults.title
        assert cfg.fonts.value == defaults.value
        assert cfg.fonts.label == defaults.label

    def test_missing_tabs_key_defaults_to_empty(self):
        path = _write_config(BASE)
        cfg = load_config(path)
        assert cfg.tabs == []


class TestValidationBrokerId:
    def test_missing_broker_id_raises(self):
        path = _write_config({
            "brokers": [_broker()],
            "tabs": [{"name": "T", "areas": [{"name": "A", "topics": [{"topic": "t/1"}]}]}],
        })
        with pytest.raises(ValueError, match="'broker_id'"):
            load_config(path)

    def test_empty_broker_id_raises(self):
        path = _write_config(_cfg_with_topic(broker_id=""))
        with pytest.raises(ValueError, match="'broker_id'"):
            load_config(path)

    def test_unknown_broker_id_raises(self):
        path = _write_config(_cfg_with_topic(broker_id="nonexistent"))
        with pytest.raises(ValueError, match="nonexistent"):
            load_config(path)

    def test_valid_broker_id_accepted(self):
        path = _write_config(_cfg_with_topic())  # broker_id="b" matches broker id="b"
        cfg = load_config(path)
        assert cfg.tabs[0].areas[0].topics[0].broker_id == "b"

    def test_topic_in_second_broker_accepted(self):
        cfg = {
            "brokers": [_broker(id="b1", name="B1"), _broker(id="b2", name="B2")],
            "tabs": [{"name": "T", "areas": [{"name": "A", "topics": [
                {"broker_id": "b2", "topic": "t/x"},
            ]}]}],
        }
        loaded = load_config(_write_config(cfg))
        assert loaded.tabs[0].areas[0].topics[0].broker_id == "b2"

    def test_unknown_broker_id_error_message_lists_known_ids(self):
        path = _write_config(_cfg_with_topic(broker_id="ghost"))
        with pytest.raises(ValueError, match="Known ids"):
            load_config(path)


def _nd_topic(**overrides):
    base = {"broker_id": "b", "topic": "nd/1"}
    return {**base, **overrides}


def _cfg_with_nd_topic(**nd_overrides):
    return {
        "brokers": [_broker()],
        "no_display": [_nd_topic(**nd_overrides)],
    }


class TestNoDisplay:
    def test_absent_no_display_key_defaults_to_empty(self):
        path = _write_config({"brokers": [_broker()]})
        cfg = load_config(path)
        assert cfg.no_display == []

    def test_empty_no_display_list_accepted(self):
        path = _write_config({"brokers": [_broker()], "no_display": []})
        cfg = load_config(path)
        assert cfg.no_display == []

    def test_valid_plain_entry_parsed(self):
        path = _write_config(_cfg_with_nd_topic())
        cfg = load_config(path)
        assert len(cfg.no_display) == 1
        nd = cfg.no_display[0]
        assert nd.broker_id == "b"
        assert nd.topic == "nd/1"
        assert nd.decoder == "plain"
        assert nd.values == []

    def test_valid_json_entry_parsed(self):
        path = _write_config(_cfg_with_nd_topic(
            decoder="json",
            values=[{"json_key": "temperature", "decimals": 1}],
        ))
        cfg = load_config(path)
        nd = cfg.no_display[0]
        assert nd.decoder == "json"
        assert len(nd.values) == 1
        assert nd.values[0].json_key == "temperature"
        assert nd.values[0].decimals == 1

    def test_decimals_zero_accepted(self):
        path = _write_config(_cfg_with_nd_topic(
            decoder="json",
            values=[{"json_key": "v", "decimals": 0}],
        ))
        cfg = load_config(path)
        assert cfg.no_display[0].values[0].decimals == 0

    def test_missing_broker_id_raises(self):
        path = _write_config({"brokers": [_broker()], "no_display": [{"topic": "nd/1"}]})
        with pytest.raises(ValueError, match="'broker_id'"):
            load_config(path)

    def test_missing_topic_raises(self):
        path = _write_config({"brokers": [_broker()], "no_display": [{"broker_id": "b"}]})
        with pytest.raises(ValueError, match="'topic'"):
            load_config(path)

    def test_unknown_broker_id_raises(self):
        path = _write_config(_cfg_with_nd_topic(broker_id="ghost"))
        with pytest.raises(ValueError, match="ghost"):
            load_config(path)

    def test_duplicate_broker_topic_pair_raises(self):
        path = _write_config({
            "brokers": [_broker()],
            "no_display": [_nd_topic(), _nd_topic()],
        })
        with pytest.raises(ValueError, match="Duplicate"):
            load_config(path)

    def test_overlap_with_tabs_raises(self):
        path = _write_config({
            "brokers": [_broker()],
            "tabs": [{"name": "T", "areas": [{"name": "A", "topics": [
                {"broker_id": "b", "topic": "nd/1", "label": "L"},
            ]}]}],
            "no_display": [_nd_topic()],
        })
        with pytest.raises(ValueError, match="both tabs and no_display"):
            load_config(path)

    def test_invalid_decoder_raises(self):
        path = _write_config(_cfg_with_nd_topic(decoder="xml"))
        with pytest.raises(ValueError, match="'decoder'"):
            load_config(path)

    def test_json_decoder_without_values_raises(self):
        path = _write_config(_cfg_with_nd_topic(decoder="json", values=[]))
        with pytest.raises(ValueError, match="'values' is empty"):
            load_config(path)

    def test_missing_json_key_in_value_raises(self):
        path = _write_config(_cfg_with_nd_topic(
            decoder="json",
            values=[{"decimals": 1}],
        ))
        with pytest.raises(ValueError, match="'json_key'"):
            load_config(path)

    def test_negative_decimals_raises(self):
        path = _write_config(_cfg_with_nd_topic(
            decoder="json",
            values=[{"json_key": "v", "decimals": -1}],
        ))
        with pytest.raises(ValueError, match="decimals"):
            load_config(path)
