from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from unittest.mock import ANY, AsyncMock, MagicMock, patch

import pytest

# ── Mock aiomqtt before importing mqtt_manager ───────────────────────────────

class _FakeMqttError(Exception):
    pass

_aiomqtt_mock = MagicMock()
_aiomqtt_mock.MqttError = _FakeMqttError
sys.modules["aiomqtt"] = _aiomqtt_mock

# Also mock influxdb_client so influx.py can be imported without the package
_influxdb_client_mock = MagicMock()
sys.modules["influxdb_client"] = _influxdb_client_mock
sys.modules["influxdb_client.client"] = MagicMock()
sys.modules["influxdb_client.client.influxdb_client_async"] = MagicMock()
sys.modules["influxdb_client.client.write_api"] = MagicMock()

sys.path.insert(0, str(Path(__file__).parent.parent / "app"))

from mqtt_manager import run_broker, start_all, _broker_tasks  # noqa: E402
from config import BrokerConfig, AreaConfig, TopicConfig, ValueConfig  # noqa: E402

# ── Helpers ───────────────────────────────────────────────────────────────────

def _make_writer() -> AsyncMock:
    writer = AsyncMock()
    writer.write_value = AsyncMock()
    return writer


def _make_broker(*topic_strings: str) -> BrokerConfig:
    return BrokerConfig(
        id="b", name="Test", host="localhost",
        areas=[AreaConfig(name="A", topics=[
            TopicConfig(topic=t) for t in topic_strings
        ])]
    )


def _make_broker_with_topics(*topic_configs: TopicConfig, broker_id: str = "b") -> BrokerConfig:
    return BrokerConfig(
        id=broker_id, name="Test", host="localhost",
        areas=[AreaConfig(name="A", topics=list(topic_configs))]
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
        writer = _make_writer()
        subscribers: list[asyncio.Queue] = []
        broker = BrokerConfig(id="b", name="B", host="localhost", areas=[])
        asyncio.run(run_broker(broker, writer, subscribers))
        writer.write_value.assert_not_called()

    def test_bytes_payload_decoded_and_write_value_called(self):
        writer = _make_writer()
        subscribers: list[asyncio.Queue] = [asyncio.Queue()]
        client = _client_mock([_mock_message("home/temp", b"22.5")])

        async def _run():
            with patch("asyncio.sleep", side_effect=asyncio.CancelledError):
                with pytest.raises(asyncio.CancelledError):
                    await run_broker(_make_broker("home/temp"), writer, subscribers)

        with patch.object(_aiomqtt_mock, "Client", return_value=client):
            asyncio.run(_run())

        writer.write_value.assert_called_once_with("b", "home/temp", "plain", 22.5, ANY)

    def test_invalid_utf8_bytes_non_numeric_no_write(self):
        writer = _make_writer()
        subscribers: list[asyncio.Queue] = []
        client = _client_mock([_mock_message("home/temp", b"\xff\xfe")])

        async def _run():
            with patch("asyncio.sleep", side_effect=asyncio.CancelledError):
                with pytest.raises(asyncio.CancelledError):
                    await run_broker(_make_broker("home/temp"), writer, subscribers)

        with patch.object(_aiomqtt_mock, "Client", return_value=client):
            asyncio.run(_run())

        writer.write_value.assert_not_called()

    def test_non_bytes_numeric_payload_write_value_called(self):
        writer = _make_writer()
        subscribers: list[asyncio.Queue] = []
        client = _client_mock([_mock_message("home/temp", 42)])

        async def _run():
            with patch("asyncio.sleep", side_effect=asyncio.CancelledError):
                with pytest.raises(asyncio.CancelledError):
                    await run_broker(_make_broker("home/temp"), writer, subscribers)

        with patch.object(_aiomqtt_mock, "Client", return_value=client):
            asyncio.run(_run())

        writer.write_value.assert_called_once_with("b", "home/temp", "plain", 42.0, ANY)

    def test_reconnects_after_mqtt_error(self):
        writer = _make_writer()
        subscribers: list[asyncio.Queue] = []
        client = _client_mock([])  # raises _FakeMqttError immediately after connecting
        sleep_calls: list[int] = []

        async def _mock_sleep(n: int) -> None:
            sleep_calls.append(n)
            raise asyncio.CancelledError

        async def _run():
            with pytest.raises(asyncio.CancelledError):
                await run_broker(_make_broker("home/temp"), writer, subscribers)

        with patch.object(_aiomqtt_mock, "Client", return_value=client), \
             patch("asyncio.sleep", side_effect=_mock_sleep):
            asyncio.run(_run())

        assert sleep_calls == [5]

    def test_subscribes_to_all_topics_across_areas(self):
        writer = _make_writer()
        subscribers: list[asyncio.Queue] = []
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
                    await run_broker(broker, writer, subscribers)

        with patch.object(_aiomqtt_mock, "Client", return_value=client):
            asyncio.run(_run())

        subscribed = [c.args[0] for c in client.subscribe.call_args_list]
        assert subscribed == ["t/1", "t/2", "t/3"]

    def test_multiple_messages_write_value_called_for_each(self):
        writer = _make_writer()
        subscribers: list[asyncio.Queue] = []
        client = _client_mock([
            _mock_message("t/1", b"10"),
            _mock_message("t/2", b"20"),
        ])

        async def _run():
            with patch("asyncio.sleep", side_effect=asyncio.CancelledError):
                with pytest.raises(asyncio.CancelledError):
                    await run_broker(_make_broker("t/1", "t/2"), writer, subscribers)

        with patch.object(_aiomqtt_mock, "Client", return_value=client):
            asyncio.run(_run())

        assert writer.write_value.call_count == 2
        calls = {call.args[:3] for call in writer.write_value.call_args_list}
        assert ("b", "t/1", "plain") in calls
        assert ("b", "t/2", "plain") in calls

    # ── New tests ─────────────────────────────────────────────────────────────

    def test_plain_topic_write_value_called_with_plain_json_key(self):
        """Plain decoder → write_value called with json_key='plain'."""
        writer = _make_writer()
        subscribers: list[asyncio.Queue] = []
        client = _client_mock([_mock_message("test/t", b"23.5")])

        async def _run():
            with patch("asyncio.sleep", side_effect=asyncio.CancelledError):
                with pytest.raises(asyncio.CancelledError):
                    await run_broker(_make_broker("test/t"), writer, subscribers)

        with patch.object(_aiomqtt_mock, "Client", return_value=client):
            asyncio.run(_run())

        writer.write_value.assert_called_once_with("b", "test/t", "plain", 23.5, ANY)

    def test_json_topic_write_value_called_for_each_value_config(self):
        """JSON decoder → write_value called once per ValueConfig."""
        writer = _make_writer()
        subscribers: list[asyncio.Queue] = []
        topic_cfg = TopicConfig(
            topic="test/multi",
            decoder="json",
            values=[
                ValueConfig(json_key="temp", label="Temperature"),
                ValueConfig(json_key="hum", label="Humidity"),
            ],
        )
        broker = _make_broker_with_topics(topic_cfg)
        payload = b'{"temp": 21.0, "hum": 55.0}'
        client = _client_mock([_mock_message("test/multi", payload)])

        async def _run():
            with patch("asyncio.sleep", side_effect=asyncio.CancelledError):
                with pytest.raises(asyncio.CancelledError):
                    await run_broker(broker, writer, subscribers)

        with patch.object(_aiomqtt_mock, "Client", return_value=client):
            asyncio.run(_run())

        assert writer.write_value.call_count == 2
        calls = {call.args[:4] for call in writer.write_value.call_args_list}
        assert ("b", "test/multi", "temp", 21.0) in calls
        assert ("b", "test/multi", "hum", 55.0) in calls

    def test_non_numeric_payload_write_value_not_called(self):
        """Non-numeric string payload → write_value must not be called."""
        writer = _make_writer()
        subscribers: list[asyncio.Queue] = []
        for bad_payload in [b"?", b"on", b"off", b"N/A"]:
            writer.reset_mock()
            client = _client_mock([_mock_message("test/t", bad_payload)])

            async def _run():
                with patch("asyncio.sleep", side_effect=asyncio.CancelledError):
                    with pytest.raises(asyncio.CancelledError):
                        await run_broker(_make_broker("test/t"), writer, subscribers)

            with patch.object(_aiomqtt_mock, "Client", return_value=client):
                asyncio.run(_run())

            writer.write_value.assert_not_called()

    def test_inf_payload_write_value_not_called(self):
        """Payload 'inf' → write_value must not be called."""
        writer = _make_writer()
        subscribers: list[asyncio.Queue] = []
        for bad_payload in [b"inf", b"-inf", b"nan"]:
            writer.reset_mock()
            client = _client_mock([_mock_message("test/t", bad_payload)])

            async def _run():
                with patch("asyncio.sleep", side_effect=asyncio.CancelledError):
                    with pytest.raises(asyncio.CancelledError):
                        await run_broker(_make_broker("test/t"), writer, subscribers)

            with patch.object(_aiomqtt_mock, "Client", return_value=client):
                asyncio.run(_run())

            writer.write_value.assert_not_called()

    def test_subscribers_notified_after_message(self):
        """After a message, the queue in subscribers has one item (broker_id, topic_str)."""
        writer = _make_writer()
        queue: asyncio.Queue = asyncio.Queue()
        subscribers = [queue]
        client = _client_mock([_mock_message("test/t", b"10.0")])

        async def _run():
            with patch("asyncio.sleep", side_effect=asyncio.CancelledError):
                with pytest.raises(asyncio.CancelledError):
                    await run_broker(_make_broker("test/t"), writer, subscribers)

        with patch.object(_aiomqtt_mock, "Client", return_value=client):
            asyncio.run(_run())

        assert queue.qsize() == 1
        item = queue.get_nowait()
        assert item == ("b", "test/t")

    def test_multiple_subscribers_all_notified(self):
        """Two queues in subscribers → both receive the signal."""
        writer = _make_writer()
        q1: asyncio.Queue = asyncio.Queue()
        q2: asyncio.Queue = asyncio.Queue()
        subscribers = [q1, q2]
        client = _client_mock([_mock_message("test/t", b"5.0")])

        async def _run():
            with patch("asyncio.sleep", side_effect=asyncio.CancelledError):
                with pytest.raises(asyncio.CancelledError):
                    await run_broker(_make_broker("test/t"), writer, subscribers)

        with patch.object(_aiomqtt_mock, "Client", return_value=client):
            asyncio.run(_run())

        assert q1.qsize() == 1
        assert q2.qsize() == 1
        assert q1.get_nowait() == ("b", "test/t")
        assert q2.get_nowait() == ("b", "test/t")

    def test_no_subscribers_no_error(self):
        """subscribers=[] → no error raised even after a message."""
        writer = _make_writer()
        subscribers: list[asyncio.Queue] = []
        client = _client_mock([_mock_message("test/t", b"7.0")])

        async def _run():
            with patch("asyncio.sleep", side_effect=asyncio.CancelledError):
                with pytest.raises(asyncio.CancelledError):
                    await run_broker(_make_broker("test/t"), writer, subscribers)

        with patch.object(_aiomqtt_mock, "Client", return_value=client):
            asyncio.run(_run())

        writer.write_value.assert_called_once()

    def test_subscribers_notified_even_for_non_numeric_payload(self):
        """Subscribers are notified even when write_value is not called (non-numeric)."""
        writer = _make_writer()
        queue: asyncio.Queue = asyncio.Queue()
        subscribers = [queue]
        client = _client_mock([_mock_message("test/t", b"on")])

        async def _run():
            with patch("asyncio.sleep", side_effect=asyncio.CancelledError):
                with pytest.raises(asyncio.CancelledError):
                    await run_broker(_make_broker("test/t"), writer, subscribers)

        with patch.object(_aiomqtt_mock, "Client", return_value=client):
            asyncio.run(_run())

        writer.write_value.assert_not_called()
        assert queue.qsize() == 1
        assert queue.get_nowait() == ("b", "test/t")


# ── Tests: start_all ──────────────────────────────────────────────────────────

class TestStartAll:
    def test_creates_named_task_per_broker(self):
        brokers = [
            BrokerConfig(id="b1", name="B1", host="localhost", areas=[]),
            BrokerConfig(id="b2", name="B2", host="localhost", areas=[]),
        ]
        writer = _make_writer()
        subscribers: list[asyncio.Queue] = []

        async def _run():
            initial = len(_broker_tasks)
            await start_all(brokers, writer, subscribers)
            new_tasks = _broker_tasks[initial:]
            assert len(new_tasks) == 2
            assert new_tasks[0].get_name() == "mqtt-b1"
            assert new_tasks[1].get_name() == "mqtt-b2"
            # Tasks for empty brokers complete immediately; wait for them
            await asyncio.gather(*new_tasks, return_exceptions=True)

        asyncio.run(_run())

    def test_empty_broker_list_creates_no_tasks(self):
        writer = _make_writer()
        subscribers: list[asyncio.Queue] = []

        async def _run():
            initial = len(_broker_tasks)
            await start_all([], writer, subscribers)
            assert len(_broker_tasks) == initial

        asyncio.run(_run())
