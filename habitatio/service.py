"""Track sensor health independently of the connection to the MQTT broker."""

import asyncio
import json
import logging
import ssl
from contextlib import suppress
from dataclasses import asdict

import aiomqtt

from .config import Config
from .protocol import Reading, ReportDecoder
from .transports import open_ble, open_uart

LOG = logging.getLogger(__name__)


class LatestReading:
    def __init__(self) -> None:
        self.changed = asyncio.Event()
        self.expiry = 0.0
        self.reading: Reading | float | None = None

    def update(self, reading: Reading | float, expiry: float) -> None:
        self.expiry = expiry
        if self.reading != reading:
            self.reading = reading
            self.changed.set()

    def clear(self) -> None:
        if self.reading is not None:
            self.reading = None
            self.changed.set()

    def current(self) -> Reading | float | None:
        if asyncio.get_running_loop().time() < self.expiry:
            return self.reading
        return None


async def monitor_radar(config: Config, latest: LatestReading) -> None:
    loop = asyncio.get_running_loop()
    radar = config.radar
    assert radar is not None
    open_radar = open_uart if radar.transport == "uart" else open_ble
    backoff = 1
    while True:
        try:
            async with open_radar(radar) as read:
                decoder = ReportDecoder()
                deadline = loop.time() + config.radar_timeout
                try:
                    while True:
                        async with asyncio.timeout_at(deadline):
                            chunk = await read()
                        if not chunk:
                            raise ConnectionError("radar stream closed")
                        for reading in decoder.feed(chunk):
                            if latest.reading is None:
                                LOG.info(
                                    "Receiving valid radar reports over %s",
                                    radar.transport,
                                )
                            deadline = loop.time() + config.radar_timeout
                            latest.update(reading, deadline)
                            backoff = 1
                finally:
                    latest.clear()
        except TimeoutError:
            LOG.warning(
                "No valid radar report for %s seconds; retrying in %s s",
                config.radar_timeout,
                backoff,
            )
        except OSError as error:
            LOG.warning("Radar connection: %s; retrying in %s s", error, backoff)
        await asyncio.sleep(backoff)
        backoff = min(backoff * 2, 30)


async def publish_session(
    client: aiomqtt.Client, config: Config, latest: LatestReading
) -> None:
    availability = f"{config.topic}/availability"
    online = False
    await client.publish(availability, "offline", qos=1, retain=True)
    try:
        while True:
            latest.changed.clear()
            reading = latest.current()
            if reading is None:
                if online:
                    await client.publish(availability, "offline", qos=1, retain=True)
                    online = False
            else:
                await client.publish(
                    config.state_topic,
                    json.dumps(
                        asdict(reading) if isinstance(reading, Reading) else reading
                    ),
                    qos=1,
                )
                if not online and latest.current() == reading:
                    await client.publish(availability, "online", qos=1, retain=True)
                    online = True
            with suppress(TimeoutError):
                await asyncio.wait_for(latest.changed.wait(), config.heartbeat)
    finally:
        with suppress(aiomqtt.MqttError):
            await client.publish(availability, "offline", qos=1, retain=True)


async def publish_mqtt(
    config: Config, latest: LatestReading, tls: ssl.SSLContext | None
) -> None:
    backoff = 1
    while True:
        try:
            # Start a new clean session so queued states can never replay after a reconnect.
            async with aiomqtt.Client(
                config.mqtt.host,
                port=config.mqtt.port,
                username=config.mqtt.username,
                password=config.mqtt.password,
                tls_context=tls,
                identifier=(
                    f"habitatio-light-{config.id}"
                    if config.light
                    else f"habitatio-{config.id}"
                ),
                clean_session=True,
                keepalive=15,
                timeout=4,
                will=aiomqtt.Will(
                    f"{config.topic}/availability", "offline", qos=1, retain=True
                ),
            ) as client:
                LOG.info("Connected to MQTT broker at %s", config.mqtt.host)
                backoff = 1
                await publish_session(client, config, latest)
        except aiomqtt.MqttError as error:
            LOG.warning("MQTT: %s; retrying in %s s", error, backoff)
        await asyncio.sleep(backoff)
        backoff = min(backoff * 2, 30)
