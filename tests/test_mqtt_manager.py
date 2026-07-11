from __future__ import annotations

import asyncio
import ssl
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

from mqtt_manager import run_broker, start_all, stop_all, _broker_tasks, _disconnect, MAX_STRING_VALUE_LEN  # noqa: E402
from config import BrokerConfig, AreaConfig, TopicConfig, ValueConfig, TabConfig, NoDisplayTopicConfig, NoDisplayValueConfig  # noqa: E402

# ── Helpers ───────────────────────────────────────────────────────────────────

def _make_writer() -> AsyncMock:
    writer = AsyncMock()
    writer.write_value = AsyncMock()
    writer.write_string_value = AsyncMock()
    return writer


def _make_broker_cfg(broker_id: str = "b", **kwargs) -> BrokerConfig:
    return BrokerConfig(id=broker_id, name="Test", host="localhost", **kwargs)


def _make_topic_map(*topic_strings: str, broker_id: str = "b") -> dict[str, TopicConfig]:
    return {t: TopicConfig(broker_id=broker_id, topic=t) for t in topic_strings}


def _make_tabs(*topic_strings: str, broker_id: str = "b") -> list[TabConfig]:
    """Build a minimal tabs list for use with start_all."""
    topics = [TopicConfig(broker_id=broker_id, topic=t) for t in topic_strings]
    return [TabConfig(name="Tab1", areas=[AreaConfig(name="A", topics=topics)])]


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
        broker = _make_broker_cfg()
        asyncio.run(run_broker(broker, {}, writer, subscribers))
        writer.write_value.assert_not_called()

    def test_bytes_payload_decoded_and_write_value_called(self):
        writer = _make_writer()
        subscribers: list[asyncio.Queue] = [asyncio.Queue()]
        client = _client_mock([_mock_message("home/temp", b"22.5")])

        async def _run():
            with patch("asyncio.sleep", side_effect=asyncio.CancelledError):
                with pytest.raises(asyncio.CancelledError):
                    await run_broker(_make_broker_cfg(), _make_topic_map("home/temp"), writer, subscribers)

        with patch.object(_aiomqtt_mock, "Client", return_value=client):
            asyncio.run(_run())

        writer.write_value.assert_called_once_with("b", "home/temp", "plain", 22.5, ANY)

    def test_invalid_utf8_bytes_replaced_and_written_as_string(self):
        writer = _make_writer()
        subscribers: list[asyncio.Queue] = []
        client = _client_mock([_mock_message("home/temp", b"\xff\xfe")])

        async def _run():
            with patch("asyncio.sleep", side_effect=asyncio.CancelledError):
                with pytest.raises(asyncio.CancelledError):
                    await run_broker(_make_broker_cfg(), _make_topic_map("home/temp"), writer, subscribers)

        with patch.object(_aiomqtt_mock, "Client", return_value=client):
            asyncio.run(_run())

        writer.write_value.assert_not_called()
        writer.write_string_value.assert_called_once()

    def test_non_bytes_numeric_payload_write_value_called(self):
        writer = _make_writer()
        subscribers: list[asyncio.Queue] = []
        client = _client_mock([_mock_message("home/temp", 42)])

        async def _run():
            with patch("asyncio.sleep", side_effect=asyncio.CancelledError):
                with pytest.raises(asyncio.CancelledError):
                    await run_broker(_make_broker_cfg(), _make_topic_map("home/temp"), writer, subscribers)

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
                await run_broker(_make_broker_cfg(), _make_topic_map("home/temp"), writer, subscribers)

        with patch.object(_aiomqtt_mock, "Client", return_value=client), \
             patch("asyncio.sleep", side_effect=_mock_sleep):
            asyncio.run(_run())

        assert sleep_calls == [5]

    def test_subscribes_to_all_topics(self):
        writer = _make_writer()
        subscribers: list[asyncio.Queue] = []
        topic_map = _make_topic_map("t/1", "t/2", "t/3")
        client = _client_mock([])

        async def _run():
            with patch("asyncio.sleep", side_effect=asyncio.CancelledError):
                with pytest.raises(asyncio.CancelledError):
                    await run_broker(_make_broker_cfg(), topic_map, writer, subscribers)

        with patch.object(_aiomqtt_mock, "Client", return_value=client):
            asyncio.run(_run())

        subscribed = [c.args[0] for c in client.subscribe.call_args_list]
        assert sorted(subscribed) == ["t/1", "t/2", "t/3"]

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
                    await run_broker(_make_broker_cfg(), _make_topic_map("t/1", "t/2"), writer, subscribers)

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
                    await run_broker(_make_broker_cfg(), _make_topic_map("test/t"), writer, subscribers)

        with patch.object(_aiomqtt_mock, "Client", return_value=client):
            asyncio.run(_run())

        writer.write_value.assert_called_once_with("b", "test/t", "plain", 23.5, ANY)

    def test_json_topic_write_value_called_for_each_value_config(self):
        """JSON decoder → write_value called once per ValueConfig."""
        writer = _make_writer()
        subscribers: list[asyncio.Queue] = []
        topic_cfg = TopicConfig(
            broker_id="b",
            topic="test/multi",
            decoder="json",
            values=[
                ValueConfig(json_key="temp", label="Temperature"),
                ValueConfig(json_key="hum", label="Humidity"),
            ],
        )
        broker = _make_broker_cfg()
        payload = b'{"temp": 21.0, "hum": 55.0}'
        client = _client_mock([_mock_message("test/multi", payload)])

        async def _run():
            with patch("asyncio.sleep", side_effect=asyncio.CancelledError):
                with pytest.raises(asyncio.CancelledError):
                    await run_broker(broker, {topic_cfg.topic: topic_cfg}, writer, subscribers)

        with patch.object(_aiomqtt_mock, "Client", return_value=client):
            asyncio.run(_run())

        assert writer.write_value.call_count == 2
        calls = {call.args[:4] for call in writer.write_value.call_args_list}
        assert ("b", "test/multi", "temp", 21.0) in calls
        assert ("b", "test/multi", "hum", 55.0) in calls

    @pytest.mark.parametrize("bad_payload", [b"?", b"on", b"off", b"N/A"])
    def test_non_numeric_payload_written_as_string(self, bad_payload):
        """Non-numeric string payload → write_string_value called, write_value not called.

        Note: b'?' is a valid plain-decoder payload stored as-is. Only the json decoder
        treats '?' as an error sentinel that must not be stored.
        """
        writer = _make_writer()
        subscribers: list[asyncio.Queue] = []
        client = _client_mock([_mock_message("test/t", bad_payload)])

        async def _run():
            with patch("asyncio.sleep", side_effect=asyncio.CancelledError):
                with pytest.raises(asyncio.CancelledError):
                    await run_broker(_make_broker_cfg(), _make_topic_map("test/t"), writer, subscribers)

        with patch.object(_aiomqtt_mock, "Client", return_value=client):
            asyncio.run(_run())

        writer.write_value.assert_not_called()
        writer.write_string_value.assert_called_once()

    def test_inf_payload_neither_write_called(self):
        """Payload 'inf'/'nan' → neither write_value nor write_string_value called."""
        writer = _make_writer()
        subscribers: list[asyncio.Queue] = []
        for bad_payload in [b"inf", b"-inf", b"nan"]:
            writer.reset_mock()
            client = _client_mock([_mock_message("test/t", bad_payload)])

            async def _run():
                with patch("asyncio.sleep", side_effect=asyncio.CancelledError):
                    with pytest.raises(asyncio.CancelledError):
                        await run_broker(_make_broker_cfg(), _make_topic_map("test/t"), writer, subscribers)

            with patch.object(_aiomqtt_mock, "Client", return_value=client):
                asyncio.run(_run())

            writer.write_value.assert_not_called()
            writer.write_string_value.assert_not_called()

    def test_subscribers_notified_after_message(self):
        """After a message, the queue in subscribers has one item (broker_id, topic_str)."""
        writer = _make_writer()
        queue: asyncio.Queue = asyncio.Queue()
        subscribers = [queue]
        client = _client_mock([_mock_message("test/t", b"10.0")])

        async def _run():
            with patch("asyncio.sleep", side_effect=asyncio.CancelledError):
                with pytest.raises(asyncio.CancelledError):
                    await run_broker(_make_broker_cfg(), _make_topic_map("test/t"), writer, subscribers)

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
                    await run_broker(_make_broker_cfg(), _make_topic_map("test/t"), writer, subscribers)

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
                    await run_broker(_make_broker_cfg(), _make_topic_map("test/t"), writer, subscribers)

        with patch.object(_aiomqtt_mock, "Client", return_value=client):
            asyncio.run(_run())

        writer.write_value.assert_called_once()

    def test_subscribers_notified_for_string_payload(self):
        """Subscribers are notified and write_string_value called for non-numeric payloads."""
        writer = _make_writer()
        queue: asyncio.Queue = asyncio.Queue()
        subscribers = [queue]
        client = _client_mock([_mock_message("test/t", b"on")])

        async def _run():
            with patch("asyncio.sleep", side_effect=asyncio.CancelledError):
                with pytest.raises(asyncio.CancelledError):
                    await run_broker(_make_broker_cfg(), _make_topic_map("test/t"), writer, subscribers)

        with patch.object(_aiomqtt_mock, "Client", return_value=client):
            asyncio.run(_run())

        writer.write_value.assert_not_called()
        writer.write_string_value.assert_called_once()
        assert queue.qsize() == 1
        assert queue.get_nowait() == ("b", "test/t")

    def test_long_string_payload_truncated(self):
        """Oversized non-numeric payload is capped at MAX_STRING_VALUE_LEN before writing."""
        writer = _make_writer()
        subscribers: list[asyncio.Queue] = []
        long_payload = b"x" * (MAX_STRING_VALUE_LEN * 4)
        client = _client_mock([_mock_message("test/t", long_payload)])

        async def _run():
            with patch("asyncio.sleep", side_effect=asyncio.CancelledError):
                with pytest.raises(asyncio.CancelledError):
                    await run_broker(_make_broker_cfg(), _make_topic_map("test/t"), writer, subscribers)

        with patch.object(_aiomqtt_mock, "Client", return_value=client):
            asyncio.run(_run())

        writer.write_string_value.assert_called_once()
        written_value = writer.write_string_value.call_args.args[3]
        assert written_value == "x" * MAX_STRING_VALUE_LEN

    def test_full_queue_drops_oldest_notification(self):
        """A full subscriber queue drops its oldest entry instead of raising or growing."""
        writer = _make_writer()
        queue: asyncio.Queue = asyncio.Queue(maxsize=2)
        queue.put_nowait(("b", "old/1"))
        queue.put_nowait(("b", "old/2"))
        subscribers = [queue]
        client = _client_mock([_mock_message("test/t", b"1.0")])

        async def _run():
            with patch("asyncio.sleep", side_effect=asyncio.CancelledError):
                with pytest.raises(asyncio.CancelledError):
                    await run_broker(_make_broker_cfg(), _make_topic_map("test/t"), writer, subscribers)

        with patch.object(_aiomqtt_mock, "Client", return_value=client):
            asyncio.run(_run())

        assert queue.qsize() == 2
        assert queue.get_nowait() == ("b", "old/2")
        assert queue.get_nowait() == ("b", "test/t")


# ── Tests: start_all ──────────────────────────────────────────────────────────

class TestStartAll:
    def test_creates_named_task_per_broker(self):
        brokers = [
            BrokerConfig(id="b1", name="B1", host="localhost"),
            BrokerConfig(id="b2", name="B2", host="localhost"),
        ]
        tabs = []  # no topics, tasks return immediately
        writer = _make_writer()
        subscribers: list[asyncio.Queue] = []

        async def _run():
            initial = len(_broker_tasks)
            start_all(brokers, tabs, writer, subscribers)
            new_tasks = _broker_tasks[initial:]
            assert len(new_tasks) == 2
            assert new_tasks[0].get_name() == "mqtt-b1"
            assert new_tasks[1].get_name() == "mqtt-b2"
            await asyncio.gather(*new_tasks, return_exceptions=True)

        asyncio.run(_run())

    def test_empty_broker_list_creates_no_tasks(self):
        writer = _make_writer()
        subscribers: list[asyncio.Queue] = []

        async def _run():
            initial = len(_broker_tasks)
            start_all([], [], writer, subscribers)
            assert len(_broker_tasks) == initial

        asyncio.run(_run())

    def test_topics_grouped_by_broker_id(self):
        """Topics from different broker_ids go to the correct run_broker calls."""
        brokers = [
            BrokerConfig(id="b1", name="B1", host="localhost"),
            BrokerConfig(id="b2", name="B2", host="localhost"),
        ]
        tabs = [TabConfig(name="T", areas=[AreaConfig(name="A", topics=[
            TopicConfig(broker_id="b1", topic="t/1"),
            TopicConfig(broker_id="b2", topic="t/2"),
        ])])]
        writer = _make_writer()
        subscribers: list[asyncio.Queue] = []
        captured: dict[str, dict] = {}

        async def fake_run_broker(broker, topic_map, writer, subscribers):
            captured[broker.id] = topic_map

        async def _run():
            initial = len(_broker_tasks)
            with patch("mqtt_manager.run_broker", side_effect=fake_run_broker):
                start_all(brokers, tabs, writer, subscribers)
            await asyncio.gather(*_broker_tasks[initial:], return_exceptions=True)

        asyncio.run(_run())
        assert set(captured["b1"].keys()) == {"t/1"}
        assert set(captured["b2"].keys()) == {"t/2"}

    def test_broker_with_no_topics_gets_empty_map(self):
        """A broker with no matching topics in any tab gets an empty topic_map."""
        brokers = [BrokerConfig(id="b1", name="B1", host="localhost")]
        tabs = []  # no topics at all
        writer = _make_writer()
        subscribers: list[asyncio.Queue] = []
        captured: dict[str, dict] = {}

        async def fake_run_broker(broker, topic_map, writer, subscribers):
            captured[broker.id] = topic_map

        async def _run():
            initial = len(_broker_tasks)
            with patch("mqtt_manager.run_broker", side_effect=fake_run_broker):
                start_all(brokers, tabs, writer, subscribers)
            await asyncio.gather(*_broker_tasks[initial:], return_exceptions=True)

        asyncio.run(_run())
        assert captured["b1"] == {}

    def test_same_json_topic_in_two_tabs_merges_values(self):
        """Same topic in two tabs with json decoder → values are merged by json_key."""
        brokers = [BrokerConfig(id="b1", name="B1", host="localhost")]
        tab1_topic = TopicConfig(
            broker_id="b1", topic="t/1", decoder="json",
            values=[ValueConfig(json_key="temperature", label="Temp")],
        )
        tab2_topic = TopicConfig(
            broker_id="b1", topic="t/1", decoder="json",
            values=[ValueConfig(json_key="battery", label="Battery")],
        )
        tabs = [
            TabConfig(name="T1", areas=[AreaConfig(name="A", topics=[tab1_topic])]),
            TabConfig(name="T2", areas=[AreaConfig(name="A", topics=[tab2_topic])]),
        ]
        writer = _make_writer()
        subscribers: list[asyncio.Queue] = []
        captured: dict[str, dict] = {}

        async def fake_run_broker(broker, topic_map, writer, subscribers):
            captured[broker.id] = topic_map

        async def _run():
            initial = len(_broker_tasks)
            with patch("mqtt_manager.run_broker", side_effect=fake_run_broker):
                start_all(brokers, tabs, writer, subscribers)
            await asyncio.gather(*_broker_tasks[initial:], return_exceptions=True)

        asyncio.run(_run())
        merged = captured["b1"]["t/1"]
        json_keys = {v.json_key for v in merged.values}
        assert json_keys == {"temperature", "battery"}

    def test_same_json_topic_duplicate_json_key_not_duplicated(self):
        """Same json_key appearing in two tabs is not added twice to the merged values."""
        brokers = [BrokerConfig(id="b1", name="B1", host="localhost")]
        val = ValueConfig(json_key="temperature", label="Temp")
        tab1_topic = TopicConfig(broker_id="b1", topic="t/1", decoder="json", values=[val])
        tab2_topic = TopicConfig(broker_id="b1", topic="t/1", decoder="json", values=[val])
        tabs = [
            TabConfig(name="T1", areas=[AreaConfig(name="A", topics=[tab1_topic])]),
            TabConfig(name="T2", areas=[AreaConfig(name="A", topics=[tab2_topic])]),
        ]
        writer = _make_writer()
        subscribers: list[asyncio.Queue] = []
        captured: dict[str, dict] = {}

        async def fake_run_broker(broker, topic_map, writer, subscribers):
            captured[broker.id] = topic_map

        async def _run():
            initial = len(_broker_tasks)
            with patch("mqtt_manager.run_broker", side_effect=fake_run_broker):
                start_all(brokers, tabs, writer, subscribers)
            await asyncio.gather(*_broker_tasks[initial:], return_exceptions=True)

        asyncio.run(_run())
        merged = captured["b1"]["t/1"]
        assert len(merged.values) == 1

    def test_conflicting_decoder_keeps_first_and_warns(self, caplog):
        """Same topic with different decoders in two tabs: first definition kept, warning logged."""
        import logging
        brokers = [BrokerConfig(id="b1", name="B1", host="localhost")]
        tab1_topic = TopicConfig(broker_id="b1", topic="t/1", decoder="plain")
        tab2_topic = TopicConfig(broker_id="b1", topic="t/1", decoder="json",
                                 values=[ValueConfig(json_key="k", label="K")])
        tabs = [
            TabConfig(name="T1", areas=[AreaConfig(name="A", topics=[tab1_topic])]),
            TabConfig(name="T2", areas=[AreaConfig(name="A", topics=[tab2_topic])]),
        ]
        writer = _make_writer()
        subscribers: list[asyncio.Queue] = []
        captured: dict[str, dict] = {}

        async def fake_run_broker(broker, topic_map, writer, subscribers):
            captured[broker.id] = topic_map

        async def _run():
            initial = len(_broker_tasks)
            with patch("mqtt_manager.run_broker", side_effect=fake_run_broker):
                with caplog.at_level(logging.WARNING, logger="mqtt_manager"):
                    start_all(brokers, tabs, writer, subscribers)
            await asyncio.gather(*_broker_tasks[initial:], return_exceptions=True)

        asyncio.run(_run())
        assert captured["b1"]["t/1"].decoder == "plain"
        assert any("conflicting decoder" in r.message for r in caplog.records)


# ── Tests: run_broker extras ──────────────────────────────────────────────────

class TestRunBrokerExtras:
    def test_unknown_topic_not_written_not_notified(self):
        """Message for a topic not in the broker config is silently skipped."""
        writer = _make_writer()
        queue: asyncio.Queue = asyncio.Queue()
        subscribers = [queue]
        # Broker is subscribed to "t/known"; message arrives on "t/other"
        client = _client_mock([_mock_message("t/other", b"10.0")])

        async def _run():
            with patch("asyncio.sleep", side_effect=asyncio.CancelledError):
                with pytest.raises(asyncio.CancelledError):
                    await run_broker(_make_broker_cfg(), _make_topic_map("t/known"), writer, subscribers)

        with patch.object(_aiomqtt_mock, "Client", return_value=client):
            asyncio.run(_run())

        writer.write_value.assert_not_called()
        assert queue.qsize() == 0

    def test_write_failure_triggers_reconnect(self):
        """If write_value raises, the broker loop catches the exception and reconnects."""
        writer = _make_writer()
        writer.write_value = AsyncMock(side_effect=RuntimeError("db offline"))
        subscribers: list[asyncio.Queue] = []
        sleep_calls: list[int] = []

        async def _mock_sleep(n: int) -> None:
            sleep_calls.append(n)
            raise asyncio.CancelledError

        client = _client_mock([_mock_message("t/1", b"10.0")])

        async def _run():
            with pytest.raises(asyncio.CancelledError):
                await run_broker(_make_broker_cfg(), _make_topic_map("t/1"), writer, subscribers)

        with patch.object(_aiomqtt_mock, "Client", return_value=client), \
             patch("asyncio.sleep", side_effect=_mock_sleep):
            asyncio.run(_run())

        assert sleep_calls == [5]

    def test_credentials_forwarded_to_client(self):
        """Username and password on BrokerConfig are passed to aiomqtt.Client."""
        writer = _make_writer()
        subscribers: list[asyncio.Queue] = []
        broker = BrokerConfig(
            id="b", name="B", host="myhost", port=1884,
            username="user1", password="secret",
        )
        client = _client_mock([])
        client_cls = MagicMock(return_value=client)

        async def _run():
            with patch("asyncio.sleep", side_effect=asyncio.CancelledError):
                with pytest.raises(asyncio.CancelledError):
                    await run_broker(broker, _make_topic_map("t/1"), writer, subscribers)

        with patch.object(_aiomqtt_mock, "Client", client_cls):
            asyncio.run(_run())

        client_cls.assert_called_once()
        kw = client_cls.call_args.kwargs
        assert kw["hostname"] == "myhost"
        assert kw["port"] == 1884
        assert kw["username"] == "user1"
        assert kw["password"] == "secret"

    def test_json_missing_key_no_write_but_subscriber_notified(self):
        """JSON value with a missing key: write skipped, but subscriber still notified."""
        writer = _make_writer()
        queue: asyncio.Queue = asyncio.Queue()
        subscribers = [queue]
        topic_cfg = TopicConfig(
            broker_id="b",
            topic="test/t",
            decoder="json",
            values=[ValueConfig(json_key="missing", label="X")],
        )
        broker = _make_broker_cfg()
        client = _client_mock([_mock_message("test/t", b'{"other": 5.0}')])

        async def _run():
            with patch("asyncio.sleep", side_effect=asyncio.CancelledError):
                with pytest.raises(asyncio.CancelledError):
                    await run_broker(broker, {topic_cfg.topic: topic_cfg}, writer, subscribers)

        with patch.object(_aiomqtt_mock, "Client", return_value=client):
            asyncio.run(_run())

        writer.write_value.assert_not_called()
        writer.write_string_value.assert_not_called()
        assert queue.qsize() == 1
        assert queue.get_nowait() == ("b", "test/t")

    def test_json_string_value_written_as_string(self):
        """JSON decoder extracts a non-numeric string → write_string_value called."""
        writer = _make_writer()
        subscribers: list[asyncio.Queue] = []
        topic_cfg = TopicConfig(
            broker_id="b",
            topic="test/t",
            decoder="json",
            values=[ValueConfig(json_key="batteryCapacity", label="Battery")],
        )
        broker = _make_broker_cfg()
        client = _client_mock([_mock_message("test/t", b'{"batteryCapacity": "80-100%"}')])

        async def _run():
            with patch("asyncio.sleep", side_effect=asyncio.CancelledError):
                with pytest.raises(asyncio.CancelledError):
                    await run_broker(broker, {topic_cfg.topic: topic_cfg}, writer, subscribers)

        with patch.object(_aiomqtt_mock, "Client", return_value=client):
            asyncio.run(_run())

        writer.write_value.assert_not_called()
        writer.write_string_value.assert_called_once_with(
            "b", "test/t", "batteryCapacity", "80-100%", ANY
        )

    def test_broker_without_credentials_no_username_in_kwargs(self):
        """Broker with no username/password → neither key passed to aiomqtt.Client."""
        writer = _make_writer()
        subscribers: list[asyncio.Queue] = []
        broker = _make_broker_cfg()  # no username/password
        client = _client_mock([])
        client_cls = MagicMock(return_value=client)

        async def _run():
            with patch("asyncio.sleep", side_effect=asyncio.CancelledError):
                with pytest.raises(asyncio.CancelledError):
                    await run_broker(broker, _make_topic_map("t/1"), writer, subscribers)

        with patch.object(_aiomqtt_mock, "Client", client_cls):
            asyncio.run(_run())

        kw = client_cls.call_args.kwargs
        assert "username" not in kw
        assert "password" not in kw


# ── Tests: start_all with no_display ─────────────────────────────────────────

class TestStartAllNoDisplay:
    def test_no_display_plain_topic_added_to_broker_map(self):
        """A plain no_display topic is included in the broker's topic_map."""
        brokers = [BrokerConfig(id="b", name="B", host="localhost")]
        nd = [NoDisplayTopicConfig(broker_id="b", topic="nd/1", decoder="plain")]
        captured: dict[str, dict] = {}

        async def fake_run_broker(broker, topic_map, writer, subscribers):
            captured[broker.id] = topic_map

        async def _run():
            initial = len(_broker_tasks)
            with patch("mqtt_manager.run_broker", side_effect=fake_run_broker):
                start_all(brokers, [], _make_writer(), [], no_display=nd)
            await asyncio.gather(*_broker_tasks[initial:], return_exceptions=True)

        asyncio.run(_run())
        assert "nd/1" in captured["b"]
        assert captured["b"]["nd/1"].decoder == "plain"

    def test_no_display_json_topic_values_added_to_broker_map(self):
        """A json no_display topic has its values accessible in topic_map."""
        brokers = [BrokerConfig(id="b", name="B", host="localhost")]
        nd = [NoDisplayTopicConfig(
            broker_id="b", topic="nd/2", decoder="json",
            values=[NoDisplayValueConfig(json_key="temperature", decimals=1)],
        )]
        captured: dict[str, dict] = {}

        async def fake_run_broker(broker, topic_map, writer, subscribers):
            captured[broker.id] = topic_map

        async def _run():
            initial = len(_broker_tasks)
            with patch("mqtt_manager.run_broker", side_effect=fake_run_broker):
                start_all(brokers, [], _make_writer(), [], no_display=nd)
            await asyncio.gather(*_broker_tasks[initial:], return_exceptions=True)

        asyncio.run(_run())
        assert "nd/2" in captured["b"]
        topic_cfg = captured["b"]["nd/2"]
        assert topic_cfg.decoder == "json"
        assert any(v.json_key == "temperature" for v in topic_cfg.values)

    def test_no_display_plain_topic_written_to_influx(self):
        """A no_display topic converted to topic_map entry is written to InfluxDB by run_broker."""
        writer = _make_writer()
        topic_cfg = TopicConfig(broker_id="b", topic="nd/1", decoder="plain")
        client = _client_mock([_mock_message("nd/1", b"42.0")])

        async def _run():
            with patch("asyncio.sleep", side_effect=asyncio.CancelledError):
                with pytest.raises(asyncio.CancelledError):
                    await run_broker(_make_broker_cfg(), {"nd/1": topic_cfg}, writer, [])

        with patch.object(_aiomqtt_mock, "Client", return_value=client):
            asyncio.run(_run())

        writer.write_value.assert_called_once()
        args = writer.write_value.call_args.args
        assert args[0] == "b"
        assert args[1] == "nd/1"

    def test_none_no_display_defaults_to_empty(self):
        """start_all with no_display=None works without error."""
        brokers = [BrokerConfig(id="b", name="B", host="localhost")]
        captured: dict[str, dict] = {}

        async def fake_run_broker(broker, topic_map, writer, subscribers):
            captured[broker.id] = topic_map

        async def _run():
            initial = len(_broker_tasks)
            with patch("mqtt_manager.run_broker", side_effect=fake_run_broker):
                start_all(brokers, [], _make_writer(), [], no_display=None)
            await asyncio.gather(*_broker_tasks[initial:], return_exceptions=True)

        asyncio.run(_run())
        assert captured["b"] == {}


# ── Tests: _build_client_kwargs ───────────────────────────────────────────────

class TestBuildClientKwargs:
    def test_tls_true_adds_tls_params(self):
        """broker.tls=True → tls_params kwarg passed to aiomqtt.Client."""
        broker = BrokerConfig(id="b", name="B", host="localhost", tls=True)
        client = _client_mock([])
        client_cls = MagicMock(return_value=client)

        async def _run():
            with patch("asyncio.sleep", side_effect=asyncio.CancelledError):
                with pytest.raises(asyncio.CancelledError):
                    await run_broker(broker, _make_topic_map("t/1"), _make_writer(), [])

        with patch.object(_aiomqtt_mock, "Client", client_cls):
            asyncio.run(_run())

        assert "tls_params" in client_cls.call_args.kwargs

    def test_port_8883_without_tls_logs_warning(self, caplog):
        """port=8883 with tls=False → warning about missing TLS is logged."""
        import logging
        broker = BrokerConfig(id="b", name="B", host="host", port=8883, tls=False)
        client = _client_mock([])

        async def _run():
            with patch("asyncio.sleep", side_effect=asyncio.CancelledError):
                with pytest.raises(asyncio.CancelledError):
                    await run_broker(broker, _make_topic_map("t/1"), _make_writer(), [])

        with patch.object(_aiomqtt_mock, "Client", return_value=client), \
             caplog.at_level(logging.WARNING, logger="mqtt_manager"):
            asyncio.run(_run())

        assert any("8883" in r.message and "TLS" in r.message for r in caplog.records)


# ── Tests: _attempt_connect error paths ───────────────────────────────────────

class TestAttemptConnect:
    """Each test verifies that a specific __aenter__ exception triggers sleep+retry."""

    def _run_connect_error(self, exc: BaseException) -> list[int]:
        """
        Run run_broker with a client whose __aenter__ always raises *exc*.

        Uses a counter mock for asyncio.sleep: first call succeeds (so
        _attempt_connect returns None and `if client is None: continue` is
        exercised), second call raises CancelledError to stop the loop.
        """
        sleep_calls: list[int] = []

        def _mock_sleep(n: int) -> None:
            sleep_calls.append(n)
            if len(sleep_calls) >= 2:
                raise asyncio.CancelledError

        client = MagicMock()
        client.__aenter__ = AsyncMock(side_effect=exc)
        client.__aexit__ = AsyncMock(return_value=False)

        async def _run():
            with pytest.raises(asyncio.CancelledError):
                await run_broker(_make_broker_cfg(), _make_topic_map("t/1"), _make_writer(), [])

        with patch.object(_aiomqtt_mock, "Client", return_value=client), \
             patch("asyncio.sleep", AsyncMock(side_effect=_mock_sleep)):
            asyncio.run(_run())

        return sleep_calls

    def test_timeout_error_sleeps_and_retries(self):
        assert self._run_connect_error(TimeoutError())[0] == 5

    def test_ssl_error_sleeps_and_retries(self):
        assert self._run_connect_error(ssl.SSLError("handshake failed"))[0] == 5

    def test_os_error_sleeps_and_retries(self):
        assert self._run_connect_error(OSError("connection refused"))[0] == 5

    def test_mqtt_error_sleeps_and_retries(self):
        assert self._run_connect_error(_FakeMqttError("connect failed"))[0] == 5

    def test_unexpected_error_sleeps_and_retries(self):
        assert self._run_connect_error(ValueError("unexpected"))[0] == 5

    def test_none_return_triggers_continue_no_extra_sleep(self):
        """_attempt_connect returning None causes `continue`; no extra sleep between retries."""
        calls = self._run_connect_error(OSError("refused"))
        assert len(calls) == 2
        assert all(s == 5 for s in calls)


# ── Tests: _disconnect ────────────────────────────────────────────────────────

class TestDisconnect:
    def test_aexit_exception_is_suppressed(self):
        """_disconnect swallows any exception raised by client.__aexit__."""
        client = MagicMock()
        client.__aexit__ = AsyncMock(side_effect=RuntimeError("close error"))
        asyncio.run(_disconnect(client))  # must not raise

    def test_aexit_called_with_none_args(self):
        """_disconnect calls __aexit__(None, None, None)."""
        client = MagicMock()
        client.__aexit__ = AsyncMock(return_value=False)
        asyncio.run(_disconnect(client))
        client.__aexit__.assert_called_once_with(None, None, None)


# ── Tests: stop_all ───────────────────────────────────────────────────────────

class TestStopAll:
    def test_cancels_tasks_and_clears_list(self):
        """stop_all cancels every broker task and empties _broker_tasks."""
        async def _run():
            _broker_tasks.clear()

            async def _never_done():
                await asyncio.sleep(3600)

            task = asyncio.create_task(_never_done(), name="mqtt-test")
            _broker_tasks.append(task)

            await stop_all()

            assert _broker_tasks == []
            assert task.cancelled()

        asyncio.run(_run())

    def test_empty_list_no_error(self):
        """stop_all on an empty task list completes without error."""
        async def _run():
            _broker_tasks.clear()
            await stop_all()

        asyncio.run(_run())
