from __future__ import annotations

from __future__ import annotations

import json


def format_value(value: str, decimals: int) -> str:
    """Round a numeric string to *decimals* decimal places.

    Only applied when the string representation contains a '.'.
    Integer-like strings (no '.') are returned unchanged.
    Non-numeric strings are returned unchanged.
    """
    if "." not in value:
        return value
    try:
        return f"{float(value):.{decimals}f}"
    except ValueError:
        return value


def decode(payload: str, decoder: str, json_key: str, decimals: int | None = None) -> str:
    """Extract a display value from a raw MQTT payload string.

    Args:
        payload:  Raw string received from the broker.
        decoder:  "plain" returns the payload as-is; "json" parses JSON and
                  extracts the field at *json_key* (dot-notation for nesting).
        json_key: Dot-notation path used only when decoder == "json".
        decimals: When set, float values (strings containing '.') are rounded
                  to this many decimal places. Integer-like and non-numeric
                  strings are not affected.

    Returns "?" when the payload cannot be parsed or the key is missing.
    """
    if decoder == "plain":
        result = payload
    elif decoder == "json":
        try:
            data = json.loads(payload)
        except (json.JSONDecodeError, ValueError):
            return "?"
        try:
            for key in json_key.split("."):
                data = data[key]
            result = str(data)
        except (KeyError, TypeError, AttributeError):
            return "?"
    else:
        result = payload

    if decimals is not None:
        result = format_value(result, decimals)
    return result
