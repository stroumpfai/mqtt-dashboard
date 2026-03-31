from __future__ import annotations

import json


def decode(payload: str, decoder: str, json_key: str) -> str:
    """Extract a display value from a raw MQTT payload string.

    Args:
        payload:  Raw string received from the broker.
        decoder:  "plain" returns the payload as-is; "json" parses JSON and
                  extracts the field at *json_key* (dot-notation for nesting).
        json_key: Dot-notation path used only when decoder == "json".

    Returns "?" when the payload cannot be parsed or the key is missing.
    """
    if decoder == "plain":
        return payload

    if decoder == "json":
        try:
            data = json.loads(payload)
        except (json.JSONDecodeError, ValueError):
            return "?"
        try:
            for key in json_key.split("."):
                data = data[key]
            return str(data)
        except (KeyError, TypeError, AttributeError):
            return "?"

    return payload
