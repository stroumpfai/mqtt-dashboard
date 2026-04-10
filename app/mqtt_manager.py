from __future__ import annotations

import asyncio
import logging
from datetime import datetime

import aiomqtt

from config import BrokerConfig

logger = logging.getLogger(__name__)

# message_store[(broker_id, topic)] = (payload_str, received_at)
MessageStore = dict[tuple[str, str], tuple[str, datetime]]


async def run_broker(broker: BrokerConfig, store: MessageStore) -> None:
    topics = [t.topic for area in broker.areas for t in area.topics]
    if not topics:
        return

    reconnect_interval = 5

    while True:
        try:
            kwargs: dict = dict(hostname=broker.host, port=broker.port)
            if broker.username:
                kwargs["username"] = broker.username
            if broker.password:
                kwargs["password"] = broker.password

            async with aiomqtt.Client(**kwargs) as client:
                logger.info("Connected to broker '%s' (%s:%d)", broker.name, broker.host, broker.port)
                for topic in topics:
                    await client.subscribe(topic)

                async for message in client.messages:
                    topic_str = str(message.topic)
                    payload = message.payload.decode(errors="replace") if isinstance(message.payload, (bytes, bytearray)) else str(message.payload)
                    store[(broker.id, topic_str)] = (payload, datetime.now())

        except aiomqtt.MqttError as e:
            logger.warning("Broker '%s' connection error: %s — reconnecting in %ds", broker.name, e, reconnect_interval)
            await asyncio.sleep(reconnect_interval)
        except Exception:
            logger.exception("Unexpected error for broker '%s' — reconnecting in %ds", broker.name, reconnect_interval)
            await asyncio.sleep(reconnect_interval)


_broker_tasks: list[asyncio.Task] = []


async def start_all(brokers: list[BrokerConfig], store: MessageStore) -> None:
    for broker in brokers:
        task = asyncio.create_task(run_broker(broker, store), name=f"mqtt-{broker.id}")
        _broker_tasks.append(task)
        logger.info("Started MQTT task for broker '%s'", broker.name)
