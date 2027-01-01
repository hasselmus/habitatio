"""Read motion sensors from a Matter Server running on the same Pi.

The Matter Server (github.com/matter-js/matterjs-server) is the Matter controller.
This only follows its WebSocket API: occupancy from motion sensors, whether they are
paired directly or behind a bridge such as an Aqara hub.
"""

import asyncio
import json
import logging
import time

from .store import MOVING, VACANT, Store

LOG = logging.getLogger("habitatio-hub")
OCCUPANCY = "1030/0"  # Occupancy Sensing cluster, Occupancy attribute.
REACHABLE = "57/17"  # Of a bridged device. Its name and product follow.
LABELS = ("57/5", "57/3")
NODE_LABELS = ("0/40/5", "0/40/3")
REPORT = 15  # Like a radar's heartbeat.
PAIR_TIMEOUT = 180


def sensors(node: dict) -> dict[str, tuple[str, int | None]]:
    """Map sensor ID to (name, state). The state is None for an unreachable sensor."""
    attributes = node["attributes"]
    parents = node.get("endpoint_parents") or {}
    result = {}
    for path, value in attributes.items():
        endpoint, _, attribute = path.partition("/")
        if attribute != OCCUPANCY:
            continue
        name = f"pir-{node['node_id']}-{endpoint}"
        # A bridge may describe the device on an endpoint above the sensor's own.
        chain, above = [endpoint], parents.get(endpoint)
        while above is not None and str(above) not in ("0", *chain):
            chain.append(str(above))
            above = parents.get(str(above))
        keys = [f"{one}/{key}" for one in chain for key in LABELS] + list(NODE_LABELS)
        label = next((attributes[key] for key in keys if attributes.get(key)), name)
        alive = node["available"] and all(
            attributes.get(f"{one}/{REACHABLE}", True) for one in chain
        )
        state = (
            (MOVING if value & 1 else VACANT) if alive and value is not None else None
        )
        result[name] = (str(label), state)
    return result


class Nodes:
    """The Matter Server's devices, kept current from its messages."""

    def __init__(self) -> None:
        self.nodes: dict[int, dict] = {}

    def apply(self, message: dict) -> None:
        event, data = message.get("event"), message.get("data")
        if event in ("node_added", "node_updated"):
            self.nodes[data["node_id"]] = data
        elif event == "node_removed":
            self.nodes.pop(data, None)
        elif event == "attribute_updated":
            node, path, value = data
            if node in self.nodes:
                self.nodes[node]["attributes"][path] = value
        elif message.get("message_id") == "listen":
            if "result" not in message:
                raise ConnectionError(f"Matter Server: {message.get('details')}")
            self.nodes = {node["node_id"]: node for node in message["result"]}

    def report(self, store: Store, labels: dict[str, str], now: float) -> None:
        for node in self.nodes.values():
            for name, (label, state) in sensors(node).items():
                labels[name] = label
                store.report(name, state, now)


async def watch(url: str, store: Store, labels: dict[str, str]) -> None:
    import websockets

    backoff = 1
    while True:
        try:
            async with websockets.connect(url, max_size=None) as socket:
                await socket.send(
                    json.dumps({"message_id": "listen", "command": "start_listening"})
                )
                LOG.info("Connected to the Matter Server")
                backoff = 1
                nodes = Nodes()
                while True:
                    try:
                        async with asyncio.timeout(REPORT):
                            nodes.apply(json.loads(await socket.recv()))
                    except TimeoutError:
                        pass
                    nodes.report(store, labels, time.time())
        except (OSError, websockets.WebSocketException) as error:
            LOG.warning(
                "No Matter Server at %s (%s). Switch off the matter line in hub.toml "
                "if you do not use one. Retrying in %s s",
                url,
                error,
                backoff,
            )
        except (KeyError, TypeError, ValueError) as error:
            LOG.warning("Matter Server sent something unexpected: %r", error)
        await asyncio.sleep(backoff)
        backoff = min(backoff * 2, 60)


async def pair(url: str, code: str) -> dict[str, str]:
    """Pair a device or bridge that is already on the network. Returns its sensors."""
    import websockets

    async with asyncio.timeout(PAIR_TIMEOUT):
        async with websockets.connect(url, max_size=None) as socket:
            await socket.send(
                json.dumps(
                    {
                        "message_id": "pair",
                        "command": "commission_with_code",
                        "args": {"code": code, "network_only": True},
                    }
                )
            )
            async for raw in socket:
                message = json.loads(raw)
                if message.get("message_id") != "pair":
                    continue
                if "result" not in message:
                    raise ConnectionError(message.get("details") or "pairing failed")
                found = sensors(message["result"])
                return {name: label for name, (label, _) in found.items()}
    raise ConnectionError("the Matter Server closed the connection")
