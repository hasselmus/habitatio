#!/usr/bin/env python3
"""Read-only central MQTT watchdog for ESP32 Habitatio radar nodes."""
from dataclasses import dataclass
import argparse
import json
import logging
import re
import threading
import time
import tomllib

LOG = logging.getLogger("habitatio-supervisor")
EXPIRY = 45.0  # Three missed 15-second heartbeats.


@dataclass
class Node:
    availability: str | None = None
    state_at: float | None = None
    health_at: float | None = None
    radar_valid: bool | None = None

    def observe(self, channel, payload, retained, now):
        if channel == "availability":
            if payload in (b"online", b"offline"):
                self.availability = payload.decode()
                if payload == b"offline":
                    self.state_at = None
            return
        if retained:
            return  # A snapshot never proves liveness.
        try:
            body = json.loads(payload)
            if not isinstance(body, dict):
                return
            if channel == "state" and type(body.get("occupied")) is bool and type(body.get("moving")) is bool:
                if body["moving"] and not body["occupied"]:
                    return
                self.state_at = now
            elif channel == "health" and type(body.get("radar_valid")) is bool:
                self.health_at = now
                self.radar_valid = body["radar_valid"]
        except (ValueError, UnicodeError):
            return

    def status(self, now, started):
        if self.health_at is None or now - self.health_at >= EXPIRY:
            if self.health_at is None and now - started < EXPIRY:
                return "waiting for live heartbeat"
            return "node silent (power, Wi-Fi, MQTT or firmware)"
        if not self.radar_valid:
            return "radar invalid (UART or radar)"
        if self.availability != "online":
            return "radar not online (waiting for availability)"
        if self.state_at is None or now - self.state_at >= EXPIRY:
            return "presence state stale or missing"
        return "healthy"


def main():
    import paho.mqtt.client as mqtt

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("config", help="supervisor TOML")
    args = parser.parse_args()
    with open(args.config, "rb") as f:
        cfg = tomllib.load(f)
    ids = cfg["ids"]
    if not ids or not all(isinstance(x, str) and re.fullmatch(r"[a-z0-9][a-z0-9_-]*", x) for x in ids):
        raise SystemExit("Set ids to a nonempty list of Habitatio sensor IDs")
    if len(set(ids)) != len(ids):
        raise SystemExit("Sensor IDs must be unique")
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    lock = threading.Lock()
    nodes = {key: Node() for key in ids}
    connected = False
    started = time.monotonic()
    previous = {}
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, clean_session=True)
    broker = cfg["mqtt"]
    client.username_pw_set(broker["username"], broker["password"])
    if broker.get("ca_file"):
        client.tls_set(ca_certs=broker["ca_file"])

    def on_connect(client, userdata, flags, reason, properties):
        nonlocal connected, started
        if reason.is_failure:
            LOG.warning("Broker rejected connection: %s", reason)
            return
        with lock:
            nodes.update({key: Node() for key in ids})
            started = time.monotonic()
            connected = True
        LOG.info("Broker connected; waiting for fresh heartbeats")
        topics = []
        for key in ids:
            topics.extend([(f"presence/{key}/state", 1),
                           (f"presence/{key}/availability", 1),
                           (f"habitatio/{key}/health", 0)])
        client.subscribe(topics)

    def on_disconnect(client, userdata, flags, reason, properties):
        nonlocal connected
        with lock:
            connected = False
        LOG.warning("Broker disconnected: %s", reason)

    def on_message(client, userdata, message):
        parts = message.topic.split("/")
        if len(parts) != 3 or parts[1] not in nodes:
            return
        with lock:
            nodes[parts[1]].observe(parts[2], message.payload, message.retain, time.monotonic())

    client.on_connect = on_connect
    client.on_disconnect = on_disconnect
    client.on_message = on_message
    client.reconnect_delay_set(1, 30)
    client.connect_async(broker.get("host", "localhost"), broker.get("port", 1883), 15)
    client.loop_start()
    try:
        while True:
            with lock:
                now = time.monotonic()
                statuses = {key: node.status(now, started) if connected else "broker unavailable"
                            for key, node in nodes.items()}
            for key, status in statuses.items():
                if previous.get(key) != status:
                    (LOG.info if status == "healthy" or status.startswith("waiting") else LOG.warning)(
                        "%s: %s", key, status)
                    previous[key] = status
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        client.disconnect()
        client.loop_stop()


if __name__ == "__main__":
    main()
