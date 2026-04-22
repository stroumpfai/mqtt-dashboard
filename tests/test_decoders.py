import json
import sys
from pathlib import Path

import pytest

# Add app/ to path so decoders can be imported directly
sys.path.insert(0, str(Path(__file__).parent.parent / "app"))

from decoders import decode, format_value

PAYLOADS_DIR = Path(__file__).parent.parent / "spec" / "payloads"


def _load(filename: str) -> str:
    return (PAYLOADS_DIR / filename).read_text()


class TestPlainDecoder:
    def test_returns_payload_unchanged(self):
        assert decode("23.4", "plain", "") == "23.4"

    def test_empty_string(self):
        assert decode("", "plain", "") == ""

    def test_json_string_not_parsed(self):
        raw = '{"temperature": 23.4}'
        assert decode(raw, "plain", "") == raw


class TestJsonDecoder:
    def test_flat_key(self):
        payload = _load("generic_json.json")
        assert decode(payload, "json", "temperature") == "23.4"
        assert decode(payload, "json", "humidity") == "65"
        assert decode(payload, "json", "battery") == "87"

    def test_nested_dot_notation(self):
        payload = _load("tasmota_sensor.json")
        assert decode(payload, "json", "StatusSNS.DS18B20.Temperature") == "22.5"

    def test_single_level_nested(self):
        payload = _load("tasmota_sensor.json")
        assert decode(payload, "json", "StatusSNS.TempUnit") == "C"

    def test_invalid_json_returns_question_mark(self):
        assert decode("not json", "json", "key") == "?"

    def test_missing_key_returns_question_mark(self):
        payload = _load("generic_json.json")
        assert decode(payload, "json", "nonexistent") == "?"

    def test_missing_nested_key_returns_question_mark(self):
        payload = _load("tasmota_sensor.json")
        assert decode(payload, "json", "StatusSNS.NoSensor.Temperature") == "?"

    def test_key_on_non_dict_returns_question_mark(self):
        payload = json.dumps({"value": 42})
        assert decode(payload, "json", "value.nested") == "?"


class TestUnknownDecoder:
    def test_falls_back_to_returning_payload(self):
        assert decode("hello", "unknown_type", "") == "hello"


class TestFormatValue:
    def test_float_rounded(self):
        assert format_value("23.456", 1) == "23.5"

    def test_float_already_correct_precision(self):
        assert format_value("23.4", 1) == "23.4"

    def test_float_rounds_to_whole_keeps_decimal(self):
        assert format_value("23.0", 1) == "23.0"

    def test_integer_string_unchanged(self):
        assert format_value("23", 1) == "23"

    def test_text_unchanged(self):
        assert format_value("on", 1) == "on"

    def test_non_numeric_with_dot_unchanged(self):
        assert format_value("1.2.3", 1) == "1.2.3"

    def test_question_mark_unchanged(self):
        assert format_value("?", 1) == "?"

    def test_zero_decimals(self):
        assert format_value("23.7", 0) == "24"

    def test_two_decimals(self):
        assert format_value("23.456", 2) == "23.46"


class TestDecodeWithDecimals:
    def test_plain_float_rounded(self):
        assert decode("23.456", "plain", "", decimals=1) == "23.5"

    def test_plain_integer_unchanged(self):
        assert decode("23", "plain", "", decimals=1) == "23"

    def test_plain_no_decimals_param_unchanged(self):
        assert decode("23.456", "plain", "") == "23.456"

    def test_json_float_rounded(self):
        payload = '{"temp": 23.456}'
        assert decode(payload, "json", "temp", decimals=1) == "23.5"

    def test_json_integer_unchanged(self):
        payload = '{"humidity": 65}'
        assert decode(payload, "json", "humidity", decimals=1) == "65"

    def test_error_value_unchanged(self):
        assert decode("not json", "json", "key", decimals=1) == "?"


class TestJsonValueTypes:
    def test_null_value_returns_none_string(self):
        assert decode('{"val": null}', "json", "val") == "None"

    def test_boolean_true_returns_true_string(self):
        assert decode('{"on": true}', "json", "on") == "True"

    def test_boolean_false_returns_false_string(self):
        assert decode('{"on": false}', "json", "on") == "False"

    def test_integer_value_returned_as_string(self):
        assert decode('{"count": 42}', "json", "count") == "42"

    def test_array_value_dot_key_returns_question_mark(self):
        # split(".")  → ["data", "0"]; list doesn't support string keys
        assert decode('{"data": [1, 2, 3]}', "json", "data.0") == "?"

    def test_nested_value_returned_as_string(self):
        payload = '{"a": {"b": {"c": 7}}}'
        assert decode(payload, "json", "a.b.c") == "7"


class TestFormatValueEdgeCases:
    def test_scientific_notation_with_decimal(self):
        # "1.23e-4" contains "." so float conversion is attempted
        assert format_value("1.23e-4", 4) == "0.0001"

    def test_negative_float_rounded(self):
        assert format_value("-3.14159", 2) == "-3.14"

    def test_high_precision_decimals(self):
        assert format_value("3.14159265", 6) == "3.141593"

    def test_zero_value_with_decimals(self):
        assert format_value("0.0", 2) == "0.00"
