"""Open a radar connection and return a coroutine for reading byte chunks."""

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

from serial_asyncio_fast import open_serial_connection

from .config import RadarConfig
from .protocol import AUTH_REPLY, COMMAND_FOOTER, COMMAND_HEADER, ble_auth_command

NOTIFY = "0000fff1-0000-1000-8000-00805f9b34fb"
WRITE = "0000fff2-0000-1000-8000-00805f9b34fb"
ReadChunk = Callable[[], Awaitable[bytes]]


@asynccontextmanager
async def open_uart(config: RadarConfig) -> AsyncIterator[ReadChunk]:
    reader, writer = await open_serial_connection(
        url=config.port,
        baudrate=config.baudrate,
        exclusive=True,
        limit=4096,
    )

    async def read() -> bytes:
        return await reader.read(512)

    try:
        yield read
    finally:
        writer.close()
        await writer.wait_closed()


@asynccontextmanager
async def open_ble(config: RadarConfig) -> AsyncIterator[ReadChunk]:
    from bleak import BleakClient, BleakScanner
    from bleak.exc import BleakError

    # Notifications arrive on the asyncio event loop. Fail the session on
    # overflow so truncated data cannot be interpreted as a complete report.
    notifications: asyncio.Queue[bytes] = asyncio.Queue(maxsize=64)
    disconnected = False

    def stop_receiving() -> None:
        nonlocal disconnected
        if not disconnected:
            disconnected = True
            if not notifications.full():
                notifications.put_nowait(b"")

    def notify(_characteristic: object, data: bytearray) -> None:
        if data and not disconnected:
            if notifications.full():
                stop_receiving()
            else:
                notifications.put_nowait(bytes(data))

    async def receive() -> bytes:
        if disconnected:
            return b""
        chunk = await notifications.get()
        return b"" if disconnected else chunk

    try:
        device = await BleakScanner.find_device_by_address(config.address, timeout=8)
        if device is None:
            raise ConnectionError(f"BLE radar {config.address} was not found")
        async with BleakClient(
            device, timeout=10, disconnected_callback=lambda _: stop_receiving()
        ) as client:
            await client.start_notify(NOTIFY, notify)
            await client.write_gatt_char(
                WRITE, ble_auth_command(config.password), response=False
            )
            try:
                async with asyncio.timeout(5):
                    pending = await authenticate(receive)
            except TimeoutError as error:
                raise ConnectionError(
                    "BLE radar did not acknowledge authentication"
                ) from error

            async def read() -> bytes:
                nonlocal pending
                if pending and not disconnected:
                    chunk, pending = pending, b""
                    return chunk
                return await receive()

            yield read
    except BleakError as error:
        raise ConnectionError(f"BLE: {error}") from error


async def authenticate(read: ReadChunk) -> bytes:
    """Wait for the authentication ACK, retaining a coalesced first report."""
    reply_header = COMMAND_HEADER + b"\x04\x00" + AUTH_REPLY
    buffer = bytearray()
    while chunk := await read():
        buffer.extend(chunk)
        while True:
            start = buffer.find(reply_header)
            if start == -1:
                del buffer[:-7]
                break
            del buffer[:start]
            if len(buffer) < 14:
                break
            if buffer[10:14] != COMMAND_FOOTER:
                del buffer[0]
                continue
            if buffer[8:10] != b"\x00\x00":
                raise ConnectionError("BLE radar rejected the password")
            return bytes(buffer[14:])
    raise ConnectionError("BLE radar disconnected during authentication")
