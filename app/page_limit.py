from __future__ import annotations

import ipaddress
import logging
from collections import Counter


logger = logging.getLogger(__name__)


def visitor_key(address: str) -> str:
    """What counts as one visitor.

    One connection gets a whole /64 of IPv6 addresses, so these are grouped:
    otherwise a visitor could avoid the limit by changing address.
    """
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return address
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped is not None:
            return str(ip.ipv4_mapped)
        return str(ipaddress.IPv6Network((int(ip), 64), strict=False))
    return str(ip)


class PageLimit:
    """Counts the open pages, in total and per visitor.

    per_visitor is None when the visitor's address is unknown, as behind a proxy
    that is not trusted: all visitors would then share one address.
    """

    def __init__(self, total: int, per_visitor: int | None) -> None:
        self._total = total
        self._per_visitor = per_visitor
        self._open: Counter[str] = Counter()
        # Limits already logged as reached, so that a flood cannot fill the log.
        self._logged: set[str | None] = set()

    def acquire(self, address: str) -> str | None:
        """Take a place. Returns the key to release it with, or None when refused."""
        key = visitor_key(address)
        if self._per_visitor is not None and self._open[key] >= self._per_visitor:
            self._log_once(key, f"{self._per_visitor} pages already open from {key!r}")
            return None
        if self._open.total() >= self._total:
            self._log_once(None, f"{self._total} pages already open in total")
            return None
        self._open[key] += 1
        return key

    def release(self, key: str) -> None:
        self._open[key] -= 1
        if self._open[key] <= 0:
            del self._open[key]
        self._logged -= {key, None}  # there is room again

    def _log_once(self, limit: str | None, reason: str) -> None:
        if limit not in self._logged:
            self._logged.add(limit)
            logger.warning("Page refused: %s", reason)
