"""The limit on open pages, in total and per visitor."""
from __future__ import annotations

import logging
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent / "app"))

from page_limit import PageLimit, visitor_key  # noqa: E402


@pytest.mark.parametrize(("address", "key"), [
    ("203.0.113.7", "203.0.113.7"),
    ("::ffff:203.0.113.7", "203.0.113.7"),
    ("2001:db8:1:2:3:4:5:6", "2001:db8:1:2::/64"),
    ("::1", "::/64"),
    ("", ""),
    ("not-an-address", "not-an-address"),
])
def test_visitor_key(address, key):
    assert visitor_key(address) == key


def test_limit_per_visitor_leaves_room_for_others():
    limit = PageLimit(total=5, per_visitor=2)
    assert limit.acquire("192.0.2.1")
    assert limit.acquire("192.0.2.1")
    assert limit.acquire("192.0.2.1") is None
    assert limit.acquire("192.0.2.2")


def test_addresses_of_one_ipv6_network_share_the_limit():
    limit = PageLimit(total=5, per_visitor=1)
    assert limit.acquire("2001:db8::1")
    assert limit.acquire("2001:db8::2") is None
    assert limit.acquire("2001:db8:0:1::1")


def test_total_limit():
    limit = PageLimit(total=2, per_visitor=2)
    assert limit.acquire("192.0.2.1")
    assert limit.acquire("192.0.2.2")
    assert limit.acquire("192.0.2.3") is None


def test_unknown_visitors_have_only_the_total_limit():
    limit = PageLimit(total=3, per_visitor=None)
    assert [limit.acquire("172.18.0.2") for _ in range(4)] == ["172.18.0.2"] * 3 + [None]


def test_release_makes_room_and_a_refusal_takes_no_place():
    limit = PageLimit(total=1, per_visitor=1)
    key = limit.acquire("192.0.2.1")
    for _ in range(3):
        assert limit.acquire("192.0.2.1") is None
    limit.release(key)
    assert limit.acquire("192.0.2.1") == key


def test_refusals_are_logged_once_until_there_is_room(caplog):
    limit = PageLimit(total=5, per_visitor=1)
    key = limit.acquire("192.0.2.1")
    with caplog.at_level(logging.WARNING):
        limit.acquire("192.0.2.1")
        limit.acquire("192.0.2.1")
        assert len(caplog.records) == 1
        assert "192.0.2.1" in caplog.text
        limit.release(key)
        limit.acquire("192.0.2.1")
        limit.acquire("192.0.2.1")
        assert len(caplog.records) == 2
