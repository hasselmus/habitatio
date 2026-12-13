"""Configuration for a single radar."""

import math
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path


@dataclass(frozen=True)
class RadarConfig:
    transport: str = "uart"
    port: str = "/dev/serial0"
    baudrate: int = 256000
    address: str = ""
    password: str = field(default="HiLink", repr=False)


@dataclass(frozen=True)
class MqttConfig:
    host: str = "pi.local"
    port: int = 1883
    username: str | None = None
    password: str | None = field(default=None, repr=False)
    ca_file: str | None = None


@dataclass(frozen=True)
class Config:
    id: str
    radar: RadarConfig
    mqtt: MqttConfig
    heartbeat: float = 15
    radar_timeout: float = 5

    @property
    def topic(self) -> str:
        return f"presence/{self.id}"


def load_config(path: Path) -> Config:
    with path.open("rb") as file:
        data = tomllib.load(file)
    radar = RadarConfig(**data.pop("radar", {}))
    mqtt = MqttConfig(**data.pop("mqtt", {}))
    config = Config(**data, radar=radar, mqtt=mqtt)

    if not isinstance(config.id, str) or not re.fullmatch(
        r"[a-z0-9][a-z0-9_-]{0,62}", config.id
    ):
        raise ValueError("id must be a lowercase MQTT topic segment, such as kitchen")
    for option in ("heartbeat", "radar_timeout"):
        value = getattr(config, option)
        if type(value) not in (int, float) or not 0 < value < math.inf:
            raise ValueError(f"{option} must be a positive number of seconds")

    if radar.transport == "uart":
        if not isinstance(radar.port, str) or not radar.port.startswith("/dev/"):
            raise ValueError("radar.port must be a device path under /dev/")
        if type(radar.baudrate) is not int or radar.baudrate < 1:
            raise ValueError("radar.baudrate must be a positive integer")
    elif radar.transport == "ble":
        if not isinstance(radar.address, str) or not re.fullmatch(
            r"(?:[\da-fA-F]{2}:){5}[\da-fA-F]{2}", radar.address, re.ASCII
        ):
            raise ValueError("radar.address must be a Bluetooth MAC address")
        if (
            not isinstance(radar.password, str)
            or len(radar.password) != 6
            or not radar.password.isascii()
        ):
            raise ValueError("radar.password must be six ASCII characters")
    else:
        raise ValueError("radar.transport must be uart or ble")

    if not isinstance(mqtt.host, str) or not mqtt.host.strip():
        raise ValueError("mqtt.host must be a hostname or IP address")
    if type(mqtt.port) is not int or not 1 <= mqtt.port <= 65535:
        raise ValueError("mqtt.port must be between 1 and 65535")
    for option in ("username", "password", "ca_file"):
        value = getattr(mqtt, option)
        if value is not None and (not isinstance(value, str) or not value):
            raise ValueError(f"mqtt.{option} must be a non-empty string when set")
    if mqtt.password and not mqtt.username:
        raise ValueError("mqtt.password requires mqtt.username")
    return config
