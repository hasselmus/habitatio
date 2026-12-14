import asyncio
import json
import sys
import unittest
from contextlib import suppress
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, call, patch

from test_service import FakeBroker

from habitatio.config import load_config
from habitatio.light import configure_sensor, illuminance, read_lux
from habitatio.service import LatestReading, publish_session


class IlluminanceTests(unittest.TestCase):
    def test_darkness_and_dim_light(self):
        self.assertEqual(illuminance(0), 0.0001)
        self.assertAlmostEqual(illuminance(100), 53.76)

    def test_low_gain_correction_and_upper_limit(self):
        self.assertAlmostEqual(illuminance(2790), 1658, delta=1)
        self.assertEqual(illuminance(65535), 100_000)


class LightI2CTests(unittest.TestCase):
    def test_setup_read_and_sensor_reset(self):
        smbus = MagicMock()
        bus = smbus.return_value.__enter__.return_value
        bus.read_word_data.side_effect = [0x1000, 100, 1]
        with patch.dict(sys.modules, {"smbus2": SimpleNamespace(SMBus=smbus)}):
            configure_sensor(1)
            self.assertEqual(read_lux(1), 53.76)
            with self.assertRaisesRegex(OSError, "lost power"):
                read_lux(1)
        self.assertEqual(
            bus.write_word_data.call_args_list,
            [
                call(0x10, 0x00, 0x1001),
                call(0x10, 0x00, 0x1000),
            ],
        )
        self.assertEqual(
            bus.read_word_data.call_args_list,
            [
                call(0x10, 0x00),
                call(0x10, 0x04),
                call(0x10, 0x00),
            ],
        )


class LightMQTTTests(unittest.IsolatedAsyncioTestCase):
    async def test_plain_lux_on_own_topic_and_offline(self):
        config = load_config(Path("examples/tigger.toml"))
        self.assertIsNone(config.radar)
        self.assertEqual(config.light.bus, 1)
        latest = LatestReading()
        latest.update(23.4, asyncio.get_running_loop().time() + 10)
        broker = FakeBroker()
        publisher = asyncio.create_task(publish_session(broker, config, latest))
        try:
            self.assertEqual(
                await broker.next(), ("light/tigger/availability", "offline", 1, True)
            )
            topic, payload, qos, retain = await broker.next()
            self.assertEqual((topic, qos, retain), ("light/tigger/lux", 1, False))
            self.assertEqual(json.loads(payload), 23.4)
            self.assertEqual(
                await broker.next(), ("light/tigger/availability", "online", 1, True)
            )
            latest.clear()
            self.assertEqual(
                await broker.next(), ("light/tigger/availability", "offline", 1, True)
            )
        finally:
            publisher.cancel()
            with suppress(asyncio.CancelledError):
                await publisher
