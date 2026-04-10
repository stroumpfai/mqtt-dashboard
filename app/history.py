from __future__ import annotations

import math
from datetime import datetime, timedelta
from typing import Optional

WINDOW_SECONDS = 86400    # 24 hours
TOLERANCE_SECONDS = 1800  # ±30 minutes

# (broker_id, topic, slot_key) -> list of (received_at, float_value), oldest first
HistoryStore = dict[tuple[str, str, str], list[tuple[datetime, float]]]


def record(
    store: HistoryStore,
    broker_id: str,
    topic: str,
    slot_key: str,
    decoded_str: str,
    received_at: datetime,
    now: Optional[datetime] = None,
) -> None:
    """Append a decoded sample to the history buffer, then prune entries older than 24h.

    Silently ignores non-numeric decoded_str values.
    Deduplicates by received_at: if the last sample has the same timestamp, skip.
    ``now`` defaults to datetime.now() and is used as the pruning reference.
    """
    try:
        value = float(decoded_str)
    except (ValueError, TypeError):
        return
    if not math.isfinite(value):
        return

    key = (broker_id, topic, slot_key)
    samples = store.setdefault(key, [])

    if samples and samples[-1][0] == received_at:
        return

    samples.append((received_at, value))

    # Retain samples up to WINDOW_SECONDS + TOLERANCE_SECONDS old so that
    # entries near the 24h-ago boundary remain available for get_stats.
    cutoff = (now or datetime.now()) - timedelta(seconds=WINDOW_SECONDS + TOLERANCE_SECONDS)
    i = 0
    while i < len(samples) and samples[i][0] < cutoff:
        i += 1
    if i > 0:
        del samples[:i]


def get_stats(
    store: HistoryStore,
    broker_id: str,
    topic: str,
    slot_key: str,
    now: datetime,
    decimals: Optional[int] = None,
) -> tuple[str, str, str]:
    """Return (ago, minimum, maximum) as display strings.

    Each value is "-" when no data is available or the 24h-ago sample falls
    outside the ±30 minute tolerance window.
    """
    key = (broker_id, topic, slot_key)
    samples = store.get(key)
    if not samples:
        return "-", "-", "-"

    values = [v for _, v in samples]

    target = now - timedelta(seconds=WINDOW_SECONDS)
    best = min(samples, key=lambda s: abs((s[0] - target).total_seconds()))
    if abs((best[0] - target).total_seconds()) <= TOLERANCE_SECONDS:
        ago_str = _fmt(best[1], decimals)
    else:
        ago_str = "-"

    return ago_str, _fmt(min(values), decimals), _fmt(max(values), decimals)


def _fmt(value: float, decimals: Optional[int]) -> str:
    if decimals is not None:
        return f"{value:.{decimals}f}"
    if value == int(value):
        return str(int(value))
    return str(value)
