from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

# ── Mock aiomqtt before importing mqtt_manager ───────────────────────────────

class _FakeMqttError(Exception):
    pass

_aiomqtt_mock = MagicMock()
_aiomqtt_mock.MqttError = _FakeMqttError
sys.modules["aiomqtt"] = _aiomqtt_mock

sys.path.insert(0, str(Path(__file__).parent.parent / "app"))

from mqtt_manager import run_broker, start_all, MessageStore, _broker_tasks  # noqa: E402
from config import BrokerConfig, AreaConfig, TopicConfig  # noqa: E402

# ── Helpers ───────────────────────────────────────────────────────────────────

def _make_broker(*topic_strings: str) -> BrokerConfig:
    return BrokerConfig(
        id="b", name="Test", host="localhost",
        areas=[AreaConfig(name="A", topics=[
            TopicConfig(topic=t) for t in topic_strings
        ])]
    )


def _mock_message(topic: str, payload: object) -> MagicMock:
    m = MagicMock()
    m.topic = topic
    m.payload = payload
    return m


def _client_mock(messages: list) -> MagicMock:
    """aiomqtt.Client mock that yields messages then raises _FakeMqttError."""
    async def _messages_gen():
        for msg in messages:
            yield msg
        raise _FakeMqttError("test: no more messages")

    client = MagicMock()
    client.__aenter__ = AsyncMock(return_value=client)
    client.__aexit__ = AsyncMock(return_value=False)
    client.subscribe = AsyncMock()
    client.messages = _messages_gen()
    return client


# ── Tests: run_broker ─────────────────────────────────────────────────────────

class TestRunBroker:
    def test_empty_topics_returns_immediately(self):
        store: MessageStore = {}
        broker = BrokerConfig(id="b", name="B", host="localhost", areas=[])
        asyncio.run(run_broker(broker, store))
        assert store == {}

    def test_bytes_payload_decoded_and_stored(self):
        store: MessageStore = {}
        client = _client_mock([_mock_message("home/temp", b"22.5")])

        async def _run():
            with patch("asyncio.sleep", side_effect=asyncio.CancelledError):
                with pytest.raises(asyncio.CancelledError):
                    await run_broker(_make_broker("home/temp"), store)

        with patch.object(_aiomqtt_mock, "Client", return_value=client):
            asyncio.run(_run())

        assert ("b", "home/temp") in store
        assert store[("b", "home/temp")][0] == "22.5"

    def test_invalid_utf8_bytes_uses_replacement_char(self):
        store: MessageStore = {}
        client = _client_mock([_mock_message("home/temp", b"\xff\xfe")])

        async def _run():
            with patch("asyncio.sleep", side_effect=asyncio.CancelledError):
                with pytest.raises(asyncio.CancelledError):
                    await run_broker(_make_broker("home/temp"), store)

        with patch.object(_aiomqtt_mock, "Client", return_value=client):
            asyncio.run(_run())

        assert ("b", "home/temp") in store
        assert "\ufffd" in store[("b", "home/temp")][0]

    def test_non_bytes_payload_coerced_to_str(self):
        store: MessageStore = {}
        client = _client_mock([_mock_message("home/temp", 42)])

        async def _run():
            with patch("asyncio.sleep", side_effect=asyncio.CancelledError):
                with pytest.raises(asyncio.CancelledError):
                    await run_broker(_make_broker("home/temp"), store)

        with patch.object(_aiomqtt_mock, "Client", return_value=client):
            asyncio.run(_run())

        assert store[("b", "home/temp")][0] == "42"

    def test_reconnects_after_mqtt_error(self):
        store: MessageStore = {}
        client = _client_mock([])  # raises _FakeMqttError immediately after connecting
        sleep_calls: list[int] = []

        async def _mock_sleep(n: int) -> None:
            sleep_calls.append(n)
            raise asyncio.CancelledError

        async def _run():
            with pytest.raises(asyncio.CancelledError):
                await run_broker(_make_broker("home/temp"), store)

        with patch.object(_aiomqtt_mock, "Client", return_value=client), \
             patch("asyncio.sleep", side_effect=_mock_sleep):
            asyncio.run(_run())

        assert sleep_calls == [5]

    def test_subscribes_to_all_topics_across_areas(self):
        store: MessageStore = {}
        broker = BrokerConfig(
            id="b", name="B", host="localhost",
            areas=[
                AreaConfig(name="A", topics=[TopicConfig(topic="t/1"), TopicConfig(topic="t/2")]),
                AreaConfig(name="B", topics=[TopicConfig(topic="t/3")]),
            ]
        )
        client = _client_mock([])

        async def _run():
            with patch("asyncio.sleep", side_effect=asyncio.CancelledError):
                with pytest.raises(asyncio.CancelledError):
                    await run_broker(broker, store)

        with patch.object(_aiomqtt_mock, "Client", return_value=client):
            asyncio.run(_run())

        subscribed = [c.args[0] for c in client.subscribe.call_args_list]
        assert subscribed == ["t/1", "t/2", "t/3"]

    def test_multiple_messages_stored(self):
        store: MessageStore = {}
        client = _client_mock([
            _mock_message("t/1", b"10"),
            _mock_message("t/2", b"20"),
        ])

        async def _run():
            with patch("asyncio.sleep", side_effect=asyncio.CancelledError):
                with pytest.raises(asyncio.CancelledError):
                    await run_broker(_make_broker("t/1", "t/2"), store)

        with patch.object(_aiomqtt_mock, "Client", return_value=client):
            asyncio.run(_run())

        assert store[("b", "t/1")][0] == "10"
        assert store[("b", "t/2")][0] == "20"


# ── Tests: start_all ──────────────────────────────────────────────────────────

class TestStartAll:
    def test_creates_named_task_per_broker(self):
        brokers = [
            BrokerConfig(id="b1", name="B1", host="localhost", areas=[]),
            BrokerConfig(id="b2", name="B2", host="localhost", areas=[]),
        ]
        store: MessageStore = {}

        async def _run():
            initial = len(_broker_tasks)
            await start_all(brokers, store)
            new_tasks = _broker_tasks[initial:]
            assert len(new_tasks) == 2
            assert new_tasks[0].get_name() == "mqtt-b1"
            assert new_tasks[1].get_name() == "mqtt-b2"
            # Tasks for empty brokers complete immediately; wait for them
            await asyncio.gather(*new_tasks, return_exceptions=True)

        asyncio.run(_run())

    def test_empty_broker_list_creates_no_tasks(self):
        store: MessageStore = {}

        async def _run():
            initial = len(_broker_tasks)
            await start_all([], store)
            assert len(_broker_tasks) == initial

        asyncio.run(_run())
