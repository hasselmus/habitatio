"""The floor plan: an image, room outlines and where each radar looks."""

import tomllib
from pathlib import Path

IMAGES = {".png": "image/png", ".jpg": "image/jpeg", ".svg": "image/svg+xml"}


def number(value, low: float, high: float) -> bool:
    return type(value) in (int, float) and low <= value <= high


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
    if not number(data["pixels_per_metre"], 1, 5000):
        raise ValueError("map pixels_per_metre must be a positive number")
    for key, room in data["rooms"].items():
        outline = room["outline"]
        if len(outline) < 3 or not all(
            len(point) == 2 and all(number(value, -1e5, 1e5) for value in point)
            for point in outline
        ):
            raise ValueError(f"map room {key}: outline needs three or more [x, y]")
        if not all(isinstance(sensor, str) for sensor in room["sensors"]):
            raise ValueError(f"map room {key}: sensors must be a list of sensor IDs")
    for key, radar in data.get("radars", {}).items():
        if not (
            all(number(radar[name], -1e5, 1e5) for name in ("x", "y"))
            and number(radar["facing"], -360, 360)
            and number(radar["range"], 0.1, 10)
        ):
            raise ValueError(f"map radar {key}: needs x, y, facing and range")
    plan = {
        "size": size,
        "scale": data["pixels_per_metre"],
        "rooms": {
            key: {
                "name": str(room.get("name", key)),
                "outline": room["outline"],
                "sensors": room["sensors"],
            }
            for key, room in data["rooms"].items()
        },
        "radars": {
            key: {name: radar[name] for name in ("x", "y", "facing", "range")}
            for key, radar in data.get("radars", {}).items()
        },
    }
    return plan, image.read_bytes(), kind
