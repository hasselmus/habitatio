"""Run one Habitatio sensor service."""

import argparse
import asyncio
import logging
import signal
import ssl
from pathlib import Path

from .config import Config, load_config
from .service import LatestReading, monitor_radar, publish_mqtt

LOG = logging.getLogger(__name__)


async def run(config: Config, tls: ssl.SSLContext | None) -> None:
    latest = LatestReading()
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)
    async with asyncio.TaskGroup() as tasks:
        radar = tasks.create_task(monitor_radar(config, latest))
        mqtt = tasks.create_task(publish_mqtt(config, latest, tls))
        await stop.wait()
        radar.cancel()
        mqtt.cancel()


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Publish LD2410C radar reports to MQTT"
    )
    parser.add_argument(
        "--config", type=Path, required=True, help="path to the radar's TOML file"
    )
    parser.add_argument(
        "--check-config", action="store_true", help="validate configuration and exit"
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
        if config.radar.transport == "ble":
            try:
                import bleak  # noqa: F401
            except ImportError as error:
                raise ValueError("BLE requires the Habitatio ble extra") from error
    except (OSError, ValueError, TypeError) as error:
        LOG.error("%s: %s", args.config, error)
        return 2
    if args.check_config:
        LOG.info("Configuration valid for %s (%s)", config.id, config.radar.transport)
    else:
        asyncio.run(run(config, tls))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
