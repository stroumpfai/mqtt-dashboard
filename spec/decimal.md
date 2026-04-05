# Overview
Values are delivered with a varying number of decimal places, which is confusing in the front-end display.

# Goal
 * Round float values to a configurable number of decimal places
 * Do not add decimal digits to integer values
 * Text, alphanumerical, or other non-numeric values must not be affected

# Behaviour

## Opt-in via config
Rounding is only applied when `decimals` is explicitly set on a topic or value entry in the JSON config. No rounding occurs by default.

```json
{ "topic": "home/temp", "label": "Temperature", "unit": "°C", "decimals": 1 }
```

For JSON topics with multiple value entries, `decimals` is set per `ValueConfig`:

```json
{ "json_key": "temperature", "label": "Temperature", "unit": "°C", "decimals": 1 }
```

## Integer detection
Detection is based on string representation: if the decoded string contains a `.`, it is treated as a float and rounded. If it does not contain a `.`, it is returned unchanged regardless of content.

| Decoded value | `decimals` | Result  |
|---------------|-----------|---------|
| `"23.456"`    | 1         | `"23.5"` |
| `"23"`        | 1         | `"23"`   |
| `"23.0"`      | 1         | `"23.0"` |
| `"on"`        | 1         | `"on"`   |
| `"?"`         | 1         | `"?"`    |
| `"1.2.3"`     | 1         | `"1.2.3"` |

## Float rounding to a whole number
A float that rounds to a whole number retains the decimal separator. Example: `"23.0"` with `decimals=1` stays `"23.0"`, not `"23"`.

## Error values
The sentinel value `"?"` (returned on parse failure) is never modified.
