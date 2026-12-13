"""Decode the LD2410C binary protocol shared by UART and BLE."""

from dataclasses import dataclass

REPORT_HEADER = bytes.fromhex("f4 f3 f2 f1")
REPORT_FOOTER = bytes.fromhex("f8 f7 f6 f5")
COMMAND_HEADER = bytes.fromhex("fd fc fb fa")
COMMAND_FOOTER = bytes.fromhex("04 03 02 01")
AUTH_REPLY = bytes.fromhex("a8 01")


@dataclass(frozen=True)
class Reading:
    occupied: bool
    moving: bool


def ble_auth_command(password: str) -> bytes:
    return (
        COMMAND_HEADER + b"\x08\x00\xa8\x00" + password.encode("ascii") + COMMAND_FOOTER
    )


class ReportDecoder:
    """Handle chunks that split or combine frames, and recover from corrupt input."""

    def __init__(self) -> None:
        self.buffer = bytearray()

    def feed(self, chunk: bytes) -> list[Reading]:
        self.buffer.extend(chunk)
        readings = []
        while True:
            start = self.buffer.find(REPORT_HEADER)
            if start == -1:
                # The last three bytes may begin a header split across reads.
                del self.buffer[:-3]
                return readings
            del self.buffer[:start]
            if len(self.buffer) < 6:
                return readings
            length = int.from_bytes(self.buffer[4:6], "little")
            if not 13 <= length <= 64:
                del self.buffer[0]
                continue
            end = 6 + length
            if len(self.buffer) < end + 4:
                return readings
            if self.buffer[end : end + 4] != REPORT_FOOTER:
                del self.buffer[0]
                continue
            body = self.buffer[6:end]
            del self.buffer[: end + 4]
            basic = body[:2] == b"\x02\xaa" and length == 13
            engineering = body[:2] == b"\x01\xaa" and length > 13
            if (basic or engineering) and body[-2:] == b"\x55\x00":
                status = body[2]
                # Other status codes include calibration. They give no occupancy reading.
                if 0 <= status <= 3:
                    readings.append(
                        Reading(occupied=status != 0, moving=bool(status & 1))
                    )
