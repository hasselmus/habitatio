import unittest
from importlib.util import find_spec
from unittest.mock import patch

from test_protocol import BASIC

from habitatio.config import RadarConfig
from habitatio.protocol import Reading, ReportDecoder, ble_auth_command
from habitatio.transports import NOTIFY, WRITE, open_ble


@unittest.skipUnless(find_spec("bleak"), "BLE extra is required")
class BleTransportTests(unittest.IsolatedAsyncioTestCase):
    async def test_authenticated_notification_stream_and_disconnect(self):
        device = object()
        config = RadarConfig(transport="ble", address="12:34:56:78:9A:BC")
        self.addCleanup(patch.stopall)
        find = patch(
            "bleak.BleakScanner.find_device_by_address", return_value=device
        ).start()
        session = None

        class FakeBleakClient:
            def __init__(self, _device, *, timeout, disconnected_callback):
                nonlocal session
                session = self
                self.disconnected_callback = disconnected_callback
                self.closed = False

            async def __aenter__(self):
                return self

            async def __aexit__(self, *exc):
                self.closed = True

            async def start_notify(self, characteristic, callback):
                self.characteristic = characteristic
                self.callback = callback

            async def write_gatt_char(self, characteristic, data, *, response):
                self.write = (characteristic, data, response)
                ack = bytes.fromhex("fd fc fb fa 04 00 a8 01 00 00 04 03 02 01")
                self.callback(NOTIFY, bytearray(ack + BASIC[:5]))
                self.callback(NOTIFY, bytearray(BASIC[5:]))

        with patch("bleak.BleakClient", FakeBleakClient):
            async with open_ble(config) as read:
                find.assert_awaited_once_with(config.address, timeout=8)
                self.assertEqual(session.characteristic, NOTIFY)
                self.assertEqual(
                    session.write, (WRITE, ble_auth_command("HiLink"), False)
                )
                decoder = ReportDecoder()
                self.assertEqual(decoder.feed(await read()), [])
                self.assertEqual(decoder.feed(await read()), [Reading(True, False)])
                session.disconnected_callback(session)
                self.assertEqual(await read(), b"")
        self.assertTrue(session.closed)
