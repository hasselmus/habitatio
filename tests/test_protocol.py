import unittest

from habitatio.protocol import Reading, ReportDecoder, ble_auth_command
from habitatio.transports import authenticate

BASIC = bytes.fromhex(
    "f4 f3 f2 f1 0d 00 02 aa 02 51 00 00 00 00 3b 00 00 55 00 f8 f7 f6 f5"
)
ENGINEERING = bytes.fromhex(
    "f4 f3 f2 f1 23 00 01 aa 03 1e 00 3c 00 00 39 00 00 08 08"
    " 3c 22 05 03 03 04 03 06 05 00 00 39 10 13 06 06 08 04 03 05 55 00 f8 f7 f6 f5"
)


def report(status: int) -> bytes:
    return BASIC[:8] + bytes([status]) + BASIC[9:]


class ReportTests(unittest.TestCase):
    def test_all_target_states(self):
        decoder = ReportDecoder()
        values = decoder.feed(b"".join(report(status) for status in range(4)))
        self.assertEqual(
            values,
            [
                Reading(False, False),
                Reading(True, True),
                Reading(True, False),
                Reading(True, True),
            ],
        )

    def test_frames_split_at_every_byte(self):
        for frame, expected in (
            (BASIC, Reading(True, False)),
            (ENGINEERING, Reading(True, True)),
        ):
            for split in range(1, len(frame)):
                with self.subTest(length=len(frame), split=split):
                    decoder = ReportDecoder()
                    self.assertEqual(decoder.feed(b"noise" + frame[:split]), [])
                    self.assertEqual(decoder.feed(frame[split:]), [expected])

    def test_corruption_and_calibration_never_report_vacancy(self):
        decoder = ReportDecoder()
        corrupt = BASIC[:-1] + b"\x00"
        oversize = BASIC[:4] + b"\xff\xff"
        self.assertEqual(
            decoder.feed(corrupt + oversize + report(4) + report(5) + report(6)), []
        )
        self.assertEqual(decoder.feed(report(1)), [Reading(True, True)])

    def test_sustained_noise_keeps_buffer_bounded(self):
        decoder = ReportDecoder()
        for _ in range(200):
            self.assertEqual(decoder.feed(b"!" * 512), [])
        self.assertEqual(len(decoder.buffer), 3)


class BluetoothAuthTests(unittest.IsolatedAsyncioTestCase):
    async def test_password_command_and_fragmented_ack(self):
        self.assertEqual(
            ble_auth_command("HiLink"),
            bytes.fromhex("fd fc fb fa 08 00 a8 00 48 69 4c 69 6e 6b 04 03 02 01"),
        )
        chunks = iter(
            [
                bytes.fromhex("fd fc fb"),
                bytes.fromhex("fa 04 00 a8 01 00 00 04 03 02 01") + BASIC[:10],
            ]
        )

        async def read():
            return next(chunks, b"")

        self.assertEqual(await authenticate(read), BASIC[:10])

    async def test_rejected_password_is_an_error(self):
        async def read():
            return bytes.fromhex("fd fc fb fa 04 00 a8 01 01 00 04 03 02 01")

        with self.assertRaisesRegex(ConnectionError, "rejected the password"):
            await authenticate(read)
