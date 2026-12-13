import asyncio
import json
import unittest
from contextlib import asynccontextmanager, suppress
from unittest.mock import patch

from test_protocol import report

from habitatio.config import Config, MqttConfig, RadarConfig
from habitatio.protocol import Reading
from habitatio.service import LatestReading, monitor_radar, publish_session


class FakeBroker:
    def __init__(self):
        self.messages = asyncio.Queue()

    async def publish(self, topic, payload, *, qos, retain=False):
        await self.messages.put((topic, payload, qos, retain))

    async def next(self):
        return await asyncio.wait_for(self.messages.get(), 1)


class ServiceTests(unittest.IsolatedAsyncioTestCase):
    async def test_frames_and_loss_through_publisher(self):
        config = Config(
            "kitchen", RadarConfig(), MqttConfig(), heartbeat=60, radar_timeout=0.2
        )
        broker = FakeBroker()
        latest = LatestReading()
        chunks = asyncio.Queue()

        @asynccontextmanager
        async def open_radar(_config):
            yield chunks.get

        with patch("habitatio.service.open_uart", open_radar):
            radar = asyncio.create_task(monitor_radar(config, latest))
            publisher = asyncio.create_task(publish_session(broker, config, latest))
            try:
                self.assertEqual(
                    await broker.next(),
                    ("presence/kitchen/availability", "offline", 1, True),
                )
                chunks.put_nowait(report(2))
                topic, payload, qos, retain = await broker.next()
                self.assertEqual(
                    (topic, qos, retain), ("presence/kitchen/state", 1, False)
                )
                self.assertEqual(
                    json.loads(payload), {"occupied": True, "moving": False}
                )
                self.assertEqual(
                    await broker.next(),
                    ("presence/kitchen/availability", "online", 1, True),
                )
                # Silence is an offline transition. Vacancy would be a different state message.
                self.assertEqual(
                    await broker.next(),
                    ("presence/kitchen/availability", "offline", 1, True),
                )
            finally:
                radar.cancel()
                publisher.cancel()
                await asyncio.gather(radar, publisher, return_exceptions=True)

    async def test_reconnect_skips_expired_state(self):
        config = Config("kitchen", RadarConfig(), MqttConfig())
        broker = FakeBroker()
        latest = LatestReading()
        latest.update(Reading(False, False), asyncio.get_running_loop().time() - 1)
        publisher = asyncio.create_task(publish_session(broker, config, latest))
        try:
            self.assertEqual(
                await broker.next(),
                ("presence/kitchen/availability", "offline", 1, True),
            )
            with self.assertRaises(TimeoutError):
                await asyncio.wait_for(broker.next(), 0.05)
        finally:
            publisher.cancel()
            with suppress(asyncio.CancelledError):
                await publisher

    async def test_heartbeat_and_graceful_stop(self):
        config = Config("kitchen", RadarConfig(), MqttConfig(), heartbeat=0.05)
        broker = FakeBroker()
        latest = LatestReading()
        latest.update(Reading(True, True), asyncio.get_running_loop().time() + 10)
        publisher = asyncio.create_task(publish_session(broker, config, latest))
        try:
            await broker.next()  # initial offline
            state = await broker.next()
            self.assertEqual(
                await broker.next(),
                ("presence/kitchen/availability", "online", 1, True),
            )
            self.assertEqual(await broker.next(), state)  # unchanged state heartbeat
        finally:
            publisher.cancel()
            with suppress(asyncio.CancelledError):
                await publisher
        self.assertEqual(
            await broker.next(), ("presence/kitchen/availability", "offline", 1, True)
        )
