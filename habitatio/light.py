"""Read a VEML7700 on the Pi's I²C bus."""

import asyncio
import logging

from .config import Config
from .service import LatestReading

LOG = logging.getLogger(__name__)
ADDRESS = 0x10
ALS_CONFIG = 0x00
ALS_DATA = 0x04
GAIN_EIGHTH_INTEGRATION_100MS = 0x1000
LUX_PER_COUNT = 0.5376
MIN_LUX = 0.0001
MAX_LUX = 100_000.0


def illuminance(counts: int) -> float:
    # Vishay app note 84323, 1/8 gain and 100 ms integration. At higher
    # levels use its low-gain correction. Bound the result to HomeKit's range.
    lux = counts * LUX_PER_COUNT
    if lux >= 100:
        lux = lux * (1.0023 + lux * (8.1488e-5 + lux * (-9.3924e-9 + lux * 6.0135e-13)))
    return round(min(MAX_LUX, max(MIN_LUX, lux)), 4)


def configure_sensor(bus_number: int) -> None:
    from smbus2 import SMBus

    with SMBus(bus_number) as bus:
        bus.write_word_data(ADDRESS, ALS_CONFIG, GAIN_EIGHTH_INTEGRATION_100MS | 1)
        bus.write_word_data(ADDRESS, ALS_CONFIG, GAIN_EIGHTH_INTEGRATION_100MS)


def read_lux(bus_number: int) -> float:
    from smbus2 import SMBus

    with SMBus(bus_number) as bus:
        if bus.read_word_data(ADDRESS, ALS_CONFIG) != GAIN_EIGHTH_INTEGRATION_100MS:
            raise OSError("sensor configuration changed; it may have lost power")
        return illuminance(bus.read_word_data(ADDRESS, ALS_DATA))


async def monitor_light(config: Config, latest: LatestReading) -> None:
    light = config.light
    assert light is not None
    loop = asyncio.get_running_loop()
    backoff = 1
    while True:
        try:
            await asyncio.to_thread(configure_sensor, light.bus)
            await asyncio.sleep(0.2)  # Allow the first integration to complete.
            while True:
                lux = await asyncio.to_thread(read_lux, light.bus)
                if latest.reading is None:
                    LOG.info("Receiving VEML7700 readings from /dev/i2c-%s", light.bus)
                latest.update(lux, loop.time() + 2 * light.interval + 1)
                backoff = 1
                await asyncio.sleep(light.interval)
        except OSError as error:
            latest.clear()
            LOG.warning("VEML7700 I²C: %s; retrying in %s s", error, backoff)
        await asyncio.sleep(backoff)
        backoff = min(backoff * 2, 30)
