"""SQLite history of what every sensor reported.

Occupancy is stored as spans that only reach as far as the last live report, so
time without a working sensor stays a gap and is never mistaken for an empty room.
"""

import json
import re
import sqlite3
import threading
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path

VACANT, STILL, MOVING = 0, 1, 2
EXPIRY = 45.0  # Three missed 15-second heartbeats.
FLICKER = 2.0  # A shorter still spell between movements counts as movement.
REMOVABLE = 3600.0  # Silent for this long before it can be removed.
GATES = 9

SCHEMA = """
CREATE TABLE IF NOT EXISTS sensor (id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL);
CREATE TABLE IF NOT EXISTS span (
  id INTEGER PRIMARY KEY, sensor INTEGER NOT NULL, state INTEGER NOT NULL,
  start REAL NOT NULL, end REAL NOT NULL);
CREATE INDEX IF NOT EXISTS span_end ON span (sensor, end);
CREATE TABLE IF NOT EXISTS detail (
  sensor INTEGER NOT NULL, ts REAL NOT NULL, target INTEGER NOT NULL,
  moving_cm INTEGER, moving_signal INTEGER, still_cm INTEGER, still_signal INTEGER,
  moving_gates BLOB, still_gates BLOB,
  PRIMARY KEY (sensor, ts)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS setting (
  sensor INTEGER NOT NULL, ts REAL NOT NULL, name TEXT NOT NULL, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS measurement (
  id INTEGER PRIMARY KEY, sensor INTEGER NOT NULL, kind TEXT NOT NULL,
  start REAL NOT NULL, end REAL NOT NULL);
"""


@dataclass
class Span:
    state: int
    start: float
    end: float
    row: int | None = None


@dataclass
class Sensor:
    id: int
    online: bool = False
    seen: float = 0.0
    span: Span | None = None  # Still growing.
    before: Span | None = None  # The one directly before it.
    unsaved: list[Span] = field(default_factory=list)
    detail: dict | None = None
    detail_at: float = 0.0
    settings: dict[str, str] = field(default_factory=dict)


class Store:
    """One connection shared by the MQTT loop and the web threads."""

    def __init__(self, path: Path | str) -> None:
        self.lock = threading.RLock()
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=NORMAL")
        self.db.executescript(SCHEMA)
        self.details: list[tuple] = []
        self.sensors = {
            name: Sensor(key) for key, name in self.db.execute("SELECT * FROM sensor")
        }
        names = {sensor.id: sensor for sensor in self.sensors.values()}
        for key, name, value in self.db.execute(
            "SELECT sensor, name, value FROM setting ORDER BY ts, rowid"
        ):
            names[key].settings[name] = value
        for key, seen in self.db.execute(
            "SELECT sensor, max(end) FROM span GROUP BY sensor"
        ):
            names[key].seen = seen

    def _sensor(self, name: str) -> Sensor:
        if name not in self.sensors:
            with self.db:
                key = self.db.execute(
                    "INSERT INTO sensor (name) VALUES (?)", (name,)
                ).lastrowid
            self.sensors[name] = Sensor(key)
        return self.sensors[name]

    def observe(self, topic: str, payload: bytes, retained: bool, now: float) -> None:
        """Record one MQTT message. Anything malformed is ignored."""
        parts = topic.split("/")
        if len(parts) < 3 or not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,62}", parts[1]):
            return
        if not payload:
            return  # Clears a retained message, for example in remove().
        name, channel = parts[1], "/".join([parts[0], *parts[2:]])
        with self.lock, suppress(ValueError, KeyError, TypeError):
            if channel == "presence/availability":
                if payload in (b"online", b"offline"):
                    sensor = self._sensor(name)
                    sensor.online = payload == b"online"
                    if not sensor.online:
                        self._close(sensor)
            elif parts[0] == "habitatio" and parts[2] in ("number", "switch"):
                if len(parts) == 5 and parts[4] == "state":
                    self._setting(name, parts[3], payload.decode()[:32], now)
            elif retained:
                return  # An old reading says nothing about now.
            elif channel == "presence/state":
                body = json.loads(payload)
                occupied, moving = body["occupied"], body["moving"]
                valid = type(occupied) is bool and type(moving) is bool
                if valid and (occupied or not moving):
                    self._presence(name, occupied + moving, now)
            elif channel == "habitatio/radar":
                self._detail(name, json.loads(payload), now)

    def report(self, name: str, state: int | None, now: float) -> None:
        """Record a sensor whose liveness is already known. None means no data."""
        with self.lock:
            sensor = self._sensor(name)
            sensor.online = state is not None
            if state is None:
                self._close(sensor)
            else:
                self._presence(name, state, now)

    def _close(self, sensor: Sensor) -> None:
        sensor.span = sensor.before = None

    def _presence(self, name: str, state: int, now: float) -> None:
        sensor = self._sensor(name)
        sensor.seen = now
        span = sensor.span
        if span and not 0 <= now - span.end < EXPIRY:
            self._close(sensor)
            span = None
        if span:
            span.end = now
            if state == span.state:
                self._touch(sensor, span)
                return
            before = sensor.before
            if (
                before
                and state == before.state == MOVING
                and span.state == STILL
                and now - span.start < FLICKER
            ):
                if span in sensor.unsaved:
                    sensor.unsaved.remove(span)
                if span.row:
                    with self.db:
                        self.db.execute("DELETE FROM span WHERE id = ?", (span.row,))
                before.end = now
                sensor.span, sensor.before = before, None
                self._touch(sensor, before)
                return
            self._touch(sensor, span)
        sensor.before, sensor.span = span, Span(state, now, now)
        self._touch(sensor, sensor.span)

    @staticmethod
    def _touch(sensor: Sensor, span: Span) -> None:
        if not any(other is span for other in sensor.unsaved):
            sensor.unsaved.append(span)

    def _detail(self, name: str, body: dict, now: float) -> None:
        numbers = [
            int(body[key])
            for key in ("moving_cm", "moving_signal", "still_cm", "still_signal")
        ]
        gates = [None, None]
        if "still_gates" in body:
            gates = [bytes(body["moving_gates"]), bytes(body["still_gates"])]
            if any(len(values) != GATES for values in gates):
                return
        target = (body["moving"] is True) + 2 * (body["still"] is True)
        sensor = self._sensor(name)
        sensor.detail, sensor.detail_at = body, now
        self.details.append((sensor.id, now, target, *numbers, *gates))

    def _setting(self, name: str, key: str, value: str, now: float) -> None:
        sensor = self._sensor(name)
        if sensor.settings.get(key) != value:
            sensor.settings[key] = value
            with self.db:
                self.db.execute(
                    "INSERT INTO setting VALUES (?, ?, ?, ?)",
                    (sensor.id, now, key, value),
                )

    def flush(self) -> None:
        """Write everything in one transaction, to spare the SD card."""
        with self.lock, self.db:
            self.db.executemany(
                "INSERT OR REPLACE INTO detail VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                self.details,
            )
            self.details.clear()
            for sensor in self.sensors.values():
                for span in sensor.unsaved:
                    if span.row:
                        self.db.execute(
                            "UPDATE span SET end = ? WHERE id = ?", (span.end, span.row)
                        )
                    else:
                        span.row = self.db.execute(
                            "INSERT INTO span (sensor, state, start, end)"
                            " VALUES (?, ?, ?, ?)",
                            (sensor.id, span.state, span.start, span.end),
                        ).lastrowid
                sensor.unsaved.clear()

    def prune(self, before: float) -> None:
        """Drop old second-by-second details. Spans are small and kept for good."""
        with self.lock, self.db:
            for sensor in self.sensors.values():
                self.db.execute(
                    "DELETE FROM detail WHERE sensor = ? AND ts < ?",
                    (sensor.id, before),
                )

    def removable(self, name: str, now: float) -> bool:
        with self.lock:
            return now - self.sensors[name].seen > REMOVABLE

    def remove(self, name: str) -> None:
        """Forget a sensor and its history."""
        with self.lock:
            key = self.sensors[name].id
            with self.db:
                for table in ("span", "detail", "setting", "measurement"):
                    self.db.execute(f"DELETE FROM {table} WHERE sensor = ?", (key,))
                self.db.execute("DELETE FROM sensor WHERE id = ?", (key,))
            self.details = [row for row in self.details if row[0] != key]
            del self.sensors[name]

    @staticmethod
    def _reach(sensor: Sensor) -> float | None:
        """How many metres the radar itself is set to."""
        try:
            return 0.75 * max(
                float(sensor.settings[name])
                for name in ("max_move_gate", "max_still_gate")
            )
        except (KeyError, ValueError):
            return None

    def live(self, now: float) -> dict[str, dict]:
        with self.lock:
            result = {}
            for name, sensor in sorted(self.sensors.items()):
                span = sensor.span
                fresh = bool(sensor.online and span and now - span.end < EXPIRY)
                detail = sensor.detail if now - sensor.detail_at < 5 else None
                result[name] = {
                    "kind": "pir" if name.startswith("pir-") else "radar",
                    "state": span.state if fresh else None,
                    "since": span.start if fresh else None,
                    "seen": sensor.seen or None,
                    "detail": detail if fresh else None,
                    "reach": self._reach(sensor),
                    "removable": self.removable(name, now),
                    # Leaves out old names, which only the broker still remembers.
                    "tunable": "gate_2_still_threshold" in sensor.settings
                    and not self.removable(name, now),
                }
            return result

    def spans(self, name: str, start: float, end: float) -> list[tuple]:
        with self.lock:
            self.flush()
            return [
                (state, max(first, start), min(last, end))
                for state, first, last in self.db.execute(
                    "SELECT state, start, end FROM span"
                    " WHERE sensor = ? AND end > ? AND start < ? AND end > start"
                    " ORDER BY start",
                    (self.sensors[name].id, start, end),
                )
            ]

    def obstacle(self, name: str, now: float) -> str | None:
        """Why a measurement of this sensor would record nothing, if it would."""
        with self.lock:
            sensor = self.sensors[name]
            if now - sensor.detail_at >= 5:
                return (
                    f"{name} is not sending radar readings. Check that it is the right "
                    "sensor and that it is online."
                )
            if "still_gates" not in sensor.detail:
                return (
                    f"{name} sends readings without gate details, which the hub switches "
                    "on by itself. Try again in two minutes. If this stays, the radar "
                    "ignores commands: check the wire to its RX pin."
                )
            return None

    def measure(self, name: str, kind: str, start: float, end: float) -> None:
        with self.lock, self.db:
            self.db.execute(
                "INSERT INTO measurement (sensor, kind, start, end)"
                " VALUES (?, ?, ?, ?)",
                (self.sensors[name].id, kind, start, end),
            )

    def measurement(self, name: str, kind: str) -> tuple[float, float] | None:
        """The newest measurement of this kind."""
        with self.lock:
            return self.db.execute(
                "SELECT start, end FROM measurement WHERE sensor = ? AND kind = ?"
                " ORDER BY id DESC LIMIT 1",
                (self.sensors[name].id, kind),
            ).fetchone()

    def gates(self, name: str, start: float, end: float) -> list[tuple]:
        """Rows of (time, moving signals, still signals) with gate details."""
        with self.lock:
            self.flush()
            return self.db.execute(
                "SELECT ts, moving_gates, still_gates FROM detail WHERE sensor = ?"
                " AND ts BETWEEN ? AND ? AND still_gates IS NOT NULL ORDER BY ts",
                (self.sensors[name].id, start, end),
            ).fetchall()

    def settings(self, name: str) -> dict[str, str]:
        with self.lock:
            return dict(self.sensors[name].settings)

    def close(self) -> None:
        with self.lock:
            self.flush()
            self.db.close()


def timeline(spans: list[tuple], start: float, end: float, buckets: int) -> list[list]:
    """Spans as [state, start, end] runs at screen resolution.

    Each bucket shows the most active state seen in it, so short visits stay visible.
    """
    width = (end - start) / buckets
    states: list[int | None] = [None] * buckets
    for state, first, last in spans:
        low = min(int((first - start) / width), buckets - 1)
        high = min(int((last - start) / width), buckets - 1)
        for i in range(low, high + 1):
            if states[i] is None or states[i] < state:
                states[i] = state
    runs: list[list] = []
    for i, state in enumerate(states):
        if state is None:
            continue
        left, right = start + i * width, start + (i + 1) * width
        if runs and runs[-1][0] == state and abs(runs[-1][2] - left) < width / 2:
            runs[-1][2] = right
        else:
            runs.append([state, left, right])
    return runs


def totals(spans: list[tuple]) -> list[float]:
    """Seconds spent vacant, still and moving."""
    result = [0.0, 0.0, 0.0]
    for state, first, last in spans:
        result[state] += last - first
    return result
