"""The floor plan: an image, room outlines and where each sensor looks.

Rooms come from map.toml. What is changed on the page is saved next to the database,
since the service may not write to /etc.
"""

import json
import logging
import re
import threading
import tomllib
from pathlib import Path

LOG = logging.getLogger("habitatio-hub")
IMAGES = {".png": "image/png", ".jpg": "image/jpeg", ".svg": "image/svg+xml"}
OPENING = 120  # Degrees that an LD2410C sees.
LIMITS = {
    "x": (-1e5, 1e5),
    "y": (-1e5, 1e5),
    "facing": (-360, 360),
    "range": (0.1, 15),
    "opening": (5, 350),
}


def number(value, low: float, high: float) -> bool:
    return type(value) in (int, float) and low <= value <= high


def check_scale(value) -> float:
    if not number(value, 1, 5000):
        raise ValueError("map pixels_per_metre must be a positive number")
    return value


def check_sensors(sensors: dict) -> dict[str, dict]:
    result = {}
    for key, sensor in sensors.items():
        if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,62}", key):
            raise ValueError(f"map: {key} is not a sensor ID")
        place = {"opening": OPENING} | sensor
        if not all(number(place.get(name), *LIMITS[name]) for name in LIMITS):
            raise ValueError(f"map sensor {key}: needs x, y, facing and range")
        result[key] = {name: place[name] for name in LIMITS}
    return result


def check_image(image: dict | None) -> dict | None:
    """Where the image lies: its top left corner, and plan pixels per image pixel."""
    if image is None:
        return None
    x, y, scale = image["x"], image["y"], image["scale"]
    if not (number(x, -1e5, 1e5) and number(y, -1e5, 1e5) and number(scale, 0.01, 100)):
        raise ValueError("map image: needs x, y and scale")
    return {"x": x, "y": y, "scale": scale}


def load_plan(path: Path) -> tuple[dict, bytes, str]:
    """Return the plan for the page, its image and the image's type."""
    with path.open("rb") as file:
        data = tomllib.load(file)
    image = path.parent / data["image"]
    kind = IMAGES.get(image.suffix.lower())
    if kind is None:
        raise ValueError("map image must be a .png, .jpg or .svg file")
    size = data["size"]
    if len(size) != 2 or not all(number(side, 1, 20000) for side in size):
        raise ValueError("map size must be [width, height] in image pixels")
    for key, room in data["rooms"].items():
        outline = room["outline"]
        if len(outline) < 3 or not all(
            len(point) == 2 and all(number(value, -1e5, 1e5) for value in point)
            for point in outline
        ):
            raise ValueError(f"map room {key}: outline needs three or more [x, y]")
        if not all(isinstance(sensor, str) for sensor in room["sensors"]):
            raise ValueError(f"map room {key}: sensors must be a list of sensor IDs")
    plan = {
        "size": size,
        "scale": check_scale(data["pixels_per_metre"]),
        "image": None,  # Fitted to the size.
        "rooms": {
            key: {
                "name": str(room.get("name", key)),
                "outline": room["outline"],
                "sensors": room["sensors"],
            }
            for key, room in data["rooms"].items()
        },
        "sensors": check_sensors(data.get("radars", {}) | data.get("pirs", {})),
    }
    return plan, image.read_bytes(), kind


class Plan:
    def __init__(self, path: Path, saved: Path) -> None:
        self.original, self.image, self.kind = load_plan(path)
        self.saved = saved
        self.lock = threading.Lock()
        self.changes: dict = {}
        try:
            self.changes = self._check(json.loads(saved.read_bytes()))
            LOG.info("Using the map changes saved on the page, in %s", saved)
        except FileNotFoundError:
            pass
        except (OSError, ValueError, TypeError, LookupError, AttributeError) as error:
            LOG.warning("Ignoring %s: %s", saved, error)

    @staticmethod
    def _check(changes: dict) -> dict:
        return {
            "scale": check_scale(changes["scale"]),
            "image": check_image(changes["image"]),
            "sensors": check_sensors(changes["sensors"]),
        }

    def current(self) -> dict:
        return self.original | self.changes | {"edited": bool(self.changes)}

    def save(self, changes: dict | None) -> None:
        """Keep changes made on the page. None goes back to map.toml."""
        with self.lock:
            if changes is None:
                self.saved.unlink(missing_ok=True)
                self.changes = {}
                return
            checked = self._check(changes)
            draft = self.saved.with_suffix(".tmp")
            draft.write_text(json.dumps(checked, indent=1))
            draft.replace(self.saved)
            self.changes = checked
