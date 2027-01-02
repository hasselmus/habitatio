"""Run the central hub: record all sensors and serve the web page."""

import argparse
import asyncio
import logging
import re
import signal
import sqlite3
import ssl
import time
import tomllib
from collections.abc import Coroutine
from contextlib import suppress
from dataclasses import dataclass, field
from importlib.util import find_spec
from pathlib import Path

import aiomqtt

from ..config import MqttConfig, check_mqtt
from .matter import pair, watch
from .plan import Plan
from .store import Store
from .web import Web, WebError

LOG = logging.getLogger("habitatio-hub")
TOPICS = [
    ("presence/+/state", 1),
    ("presence/+/availability", 1),
    ("habitatio/+/radar", 0),
    ("habitatio/+/number/+/state", 0),
    ("habitatio/+/switch/+/state", 0),
]
FLUSH = 30
RETRY_DETAILS = 60
COLLECT = 2  # Seconds for the broker to send a sensor's retained messages.


@dataclass(frozen=True)
class WebConfig:
    host: str = "0.0.0.0"
    port: int = 8095
    username: str = "habitatio"
    password: str = field(default="", repr=False)


@dataclass(frozen=True)
class HubConfig:
    mqtt: MqttConfig
    web: WebConfig
    database: str = "/var/lib/habitatio-hub/hub.db"
    detail_days: float = 30
    gate_details: bool = True
    names: dict[str, str] = field(default_factory=dict)
    map: str = ""
    matter: str = ""


def load_config(path: Path) -> HubConfig:
    with path.open("rb") as file:
        data = tomllib.load(file)
    mqtt = MqttConfig(**data.pop("mqtt", {}))
    web = WebConfig(**data.pop("web", {}))
    config = HubConfig(**data, mqtt=mqtt, web=web)
    check_mqtt(mqtt)
    if not isinstance(web.host, str) or not web.host:
        raise ValueError("web.host must be an address to listen on")
    if type(web.port) is not int or not 1 <= web.port <= 65535:
        raise ValueError("web.port must be between 1 and 65535")
    if not isinstance(web.username, str) or not web.username or ":" in web.username:
        raise ValueError("web.username must be a name without a colon")
    if not isinstance(web.password, str) or web.password in ("", "replace-me"):
        raise ValueError("web.password must be set to a password of your own")
    if type(config.detail_days) not in (int, float) or not config.detail_days > 0:
        raise ValueError("detail_days must be a positive number")
    if type(config.gate_details) is not bool:
        raise ValueError("gate_details must be true or false")
    if not isinstance(config.map, str):
        raise ValueError("map must be the path to a map.toml file")
    if not isinstance(config.matter, str) or not re.match(r"$|wss?://", config.matter):
        raise ValueError("matter must be a ws:// address")
    if config.matter and find_spec("websockets") is None:
        raise ValueError("matter requires the Habitatio matter extra")
    if not isinstance(config.names, dict) or not all(
        isinstance(name, str) for name in config.names.values()
    ):
        raise ValueError("names must map sensor IDs to display names")
    return config


def connect(
    config: MqttConfig, tls: ssl.SSLContext | None, identifier: str
) -> aiomqtt.Client:
    return aiomqtt.Client(
        config.host,
        port=config.port,
        username=config.username,
        password=config.password,
        tls_context=tls,
        identifier=identifier,
        clean_session=True,
        keepalive=15,
        timeout=4,
    )


async def clear_retained(
    config: MqttConfig, tls: ssl.SSLContext | None, name: str
) -> None:
    """Delete everything that the broker still keeps for one sensor."""
    async with connect(config, tls, "habitatio-hub-remove") as client:
        await client.subscribe([(f"presence/{name}/#", 1), (f"habitatio/{name}/#", 1)])
        topics = set()
        with suppress(TimeoutError):
            async with asyncio.timeout(COLLECT):
                async for message in client.messages:
                    if message.retain:
                        topics.add(message.topic.value)
        for topic in topics:
            await client.publish(topic, b"", qos=1, retain=True)


class Commands:
    """Lets web threads use MQTT from the hub's event loop."""

    def __init__(
        self,
        loop: asyncio.AbstractEventLoop,
        config: MqttConfig,
        tls: ssl.SSLContext | None,
    ) -> None:
        self.loop, self.config, self.tls = loop, config, tls
        self.client: aiomqtt.Client | None = None

    def send(self, topics: dict[str, str]) -> None:
        client = self.client
        if client is None:
            raise ConnectionError("not connected to the MQTT broker")

        async def publish() -> None:
            for topic, payload in topics.items():
                await client.publish(topic, payload, qos=1)

        self._wait(publish())

    def clear(self, name: str) -> None:
        self._wait(clear_retained(self.config, self.tls, name))

    def _wait(self, work: Coroutine) -> None:
        try:
            asyncio.run_coroutine_threadsafe(work, self.loop).result(15)
        except (aiomqtt.MqttError, TimeoutError) as error:
            raise ConnectionError(f"MQTT: {error}") from error


async def record(
    config: HubConfig, store: Store, commands: Commands, tls: ssl.SSLContext | None
) -> None:
    backoff = 1
    while True:
        try:
            async with connect(config.mqtt, tls, "habitatio-hub") as client:
                await client.subscribe(TOPICS)
                LOG.info("Connected to MQTT broker at %s", config.mqtt.host)
                backoff = 1
                commands.client = client
                asked: dict[str, float] = {}
                async for message in client.messages:
                    topic, payload = message.topic.value, message.payload
                    if not isinstance(payload, bytes):
                        continue
                    store.observe(topic, payload, bool(message.retain), time.time())
                    # Gate details switch off whenever a radar restarts.
                    if (
                        config.gate_details
                        and topic.endswith("/radar")
                        and b"still_gates" not in payload
                        and time.monotonic() - asked.get(topic, -RETRY_DETAILS)
                        >= RETRY_DETAILS
                    ):
                        asked[topic] = time.monotonic()
                        await client.publish(
                            topic.removesuffix("radar") + "switch/gate_details/command",
                            "ON",
                            qos=1,
                        )
        except aiomqtt.MqttError as error:
            LOG.warning("MQTT: %s; retrying in %s s", error, backoff)
        finally:
            commands.client = None
        await asyncio.sleep(backoff)
        backoff = min(backoff * 2, 30)


async def maintain(config: HubConfig, store: Store) -> None:
    pruned = None
    while True:
        try:
            store.flush()
            if pruned is None or time.monotonic() - pruned >= 3600:
                store.prune(time.time() - config.detail_days * 86400)
                pruned = time.monotonic()
        except sqlite3.Error as error:  # A full disk must not end the service.
            LOG.error("Database: %s", error)
        await asyncio.sleep(FLUSH)


async def run(config: HubConfig, tls: ssl.SSLContext | None, plan) -> None:
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)
    store = Store(config.database)
    commands = Commands(loop, config.mqtt, tls)
    labels: dict[str, str] = {}
    web = Web(
        config.web, config.names, labels, store, commands.send, commands.clear, plan
    )
    web.start()
    LOG.info("Web page on port %s", config.web.port)
    try:
        async with asyncio.TaskGroup() as tasks:
            jobs = [
                tasks.create_task(record(config, store, commands, tls)),
                tasks.create_task(maintain(config, store)),
            ]
            if config.matter:
                jobs.append(tasks.create_task(watch(config.matter, store, labels)))
            await stop.wait()
            for job in jobs:
                job.cancel()
    finally:
        web.stop()
        store.close()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, required=True, help="path to hub.toml")
    parser.add_argument(
        "--check-config", action="store_true", help="validate configuration and exit"
    )
    parser.add_argument(
        "--pair", metavar="CODE", help="pair a Matter device or bridge, then exit"
    )
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    try:
        config = load_config(args.config)
        tls = (
            ssl.create_default_context(cafile=config.mqtt.ca_file)
            if config.mqtt.ca_file
            else None
        )
        plan = (
            Plan(Path(config.map), Path(config.database).with_name("map.json"))
            if config.map
            else None
        )
        if args.pair and not config.matter:
            raise ValueError("set matter to the Matter Server's address first")
    except (OSError, ValueError, TypeError, LookupError) as error:
        LOG.error("%s: %s", args.config, error)
        return 2
    if args.pair:
        LOG.info("Pairing. This can take a few minutes")
        try:
            found = asyncio.run(pair(config.matter, args.pair))
        except (OSError, TimeoutError) as error:
            LOG.error("Pairing failed: %s", error or "no answer in time")
            return 1
        for name, label in found.items():
            LOG.info("Found %s (%s)", name, label)
        if not found:
            LOG.warning("Paired, but it has no motion sensors")
        return 0
    if args.check_config:
        LOG.info("Configuration valid")
    else:
        try:
            asyncio.run(run(config, tls, plan))
        except WebError as error:
            LOG.error("%s", error)
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
