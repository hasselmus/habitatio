"""The hub's web page and the small JSON interface behind it."""

import base64
import hmac
import json
import logging
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.resources import files
from urllib.parse import parse_qs, urlsplit

from .store import timeline, totals
from .tuning import suggest

LOG = logging.getLogger("habitatio-hub")
BUCKETS = 720
LEAD = 30  # Seconds to leave the room or settle down before measuring.
MEASURE = 120


class WebError(Exception):
    pass


class Web:
    def __init__(self, config, names, labels, store, send, clear, plan=None) -> None:
        self.names, self.labels = names, labels
        self.store, self.send, self.clear, self.plan = store, send, clear, plan
        self.page = files(__package__).joinpath("page.html").read_bytes()
        login = f"{config.username}:{config.password}".encode()
        self.login = b"Basic " + base64.b64encode(login)
        handler = type("Handler", (Handler,), {"web": self})
        try:
            self.server = ThreadingHTTPServer((config.host, config.port), handler)
        except OSError as error:
            raise WebError(
                f"Cannot open the web page on {config.host}:{config.port}: "
                f"{error.strerror}. If another program uses the port, "
                "choose another one under [web] in hub.toml"
            ) from error
        self.server.daemon_threads = True

    def start(self) -> None:
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def stop(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    def get(self, path: str, query: dict[str, str]) -> dict | tuple[bytes, str]:
        now = time.time()
        if path == "/api/live":
            sensors = self.store.live(now)
            for key, sensor in sensors.items():
                sensor["name"] = self.names.get(key) or self.labels.get(key, key)
            return {"now": now, "sensors": sensors}
        if path == "/api/map":
            return {"map": self.plan.current() if self.plan else None}
        if path == "/map-image" and self.plan:
            return self.plan.image, self.plan.kind
        if path == "/api/history":
            hours = min(max(float(query.get("hours", 24)), 1), 24 * 31)
            start = now - hours * 3600
            result = {}
            for key in self.store.live(now):
                spans = self.store.spans(key, start, now)
                result[key] = {
                    "runs": timeline(spans, start, now, BUCKETS),
                    "totals": totals(spans),
                }
            return {"start": start, "end": now, "sensors": result}
        if path == "/api/tuning":
            return self.tuning(self.known(query.get("sensor")), now)
        raise LookupError(path)

    def post(self, path: str, body: dict) -> dict:
        if path == "/api/map" and self.plan:
            try:
                self.plan.save(body["map"])
            except (LookupError, AttributeError) as error:
                raise ValueError("The map is incomplete") from error
            return {"map": self.plan.current()}
        now = time.time()
        name = self.known(body.get("sensor"))
        if path == "/api/measure":
            if body.get("kind") not in ("empty", "still"):
                raise ValueError("kind must be empty or still")
            if obstacle := self.store.obstacle(name, now):
                raise ValueError(obstacle)
            self.store.measure(name, body["kind"], now + LEAD, now + LEAD + MEASURE)
            return self.tuning(name, now)
        if path == "/api/remove":
            if not self.store.removable(name, now):
                raise ValueError("This sensor was heard within the last hour.")
            # The broker first, or its old messages would bring the sensor back.
            self.clear(name)
            self.store.remove(name)
            LOG.info("Removed %s", name)
            return {"removed": name}
        if path == "/api/apply":
            changes = (self.tuning(name, now).get("result") or {}).get("changes")
            # Apply exactly what the page showed, or nothing.
            if not changes or changes != body.get("changes"):
                raise ValueError("The suggestion has changed. Reload the page.")
            self.send(
                {
                    f"habitatio/{name}/number/{setting}/command": f"{value:g}"
                    for setting, (_, value) in changes.items()
                }
            )
            LOG.info("Applied to %s: %s", name, changes)
            return {"applied": changes}
        raise LookupError(path)

    def known(self, name) -> str:
        if not isinstance(name, str) or name not in self.store.sensors:
            raise LookupError("unknown sensor")
        return name

    def tuning(self, name: str, now: float) -> dict:
        windows = {
            kind: self.store.measurement(name, kind) for kind in ("empty", "still")
        }
        result = None
        if all(window and window[1] <= now for window in windows.values()):
            result = suggest(
                self.store.gates(name, *windows["empty"]),
                self.store.gates(name, *windows["still"]),
                self.store.settings(name),
            )
        return {"now": now, "measurements": windows, "result": result}


class Handler(BaseHTTPRequestHandler):
    web: Web
    timeout = 30

    def log_message(self, *args) -> None:
        pass

    def reply(self, status: int, body: bytes, kind: str, **headers: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Frame-Options", "DENY")
        for name, value in headers.items():
            self.send_header(name.replace("_", "-"), value)
        self.end_headers()
        self.wfile.write(body)

    def answer(self, work) -> None:
        given = self.headers.get("Authorization", "").encode("latin-1", "replace")
        if not hmac.compare_digest(given, self.web.login):
            self.reply(
                401,
                b"Login required",
                "text/plain",
                WWW_Authenticate='Basic realm="Habitatio", charset="UTF-8"',
            )
            return
        try:
            result, status = work(), 200
        except LookupError as error:
            result, status = {"error": f"Not found: {error}"}, 404
        except (ValueError, TypeError) as error:
            result, status = {"error": str(error)}, 400
        except ConnectionError as error:
            result, status = {"error": str(error)}, 503
        except Exception:
            LOG.exception("Web request failed")
            result, status = {"error": "Internal error, see the system log"}, 500
        if isinstance(result, tuple):
            self.reply(status, *result)
        else:
            self.reply(status, json.dumps(result).encode(), "application/json")

    def do_GET(self) -> None:
        url = urlsplit(self.path)
        if url.path == "/":
            self.answer(lambda: (self.web.page, "text/html; charset=utf-8"))
            return
        query = {key: values[-1] for key, values in parse_qs(url.query).items()}
        self.answer(lambda: self.web.get(url.path, query))

    def do_POST(self) -> None:
        # Another website cannot send this content type with the saved login.
        length = self.headers.get("Content-Length", "")
        if (
            self.headers.get("Content-Type") != "application/json"
            or not length.isdigit()
            or int(length) > 10000
        ):
            self.close_connection = True
            self.reply(400, b"JSON required", "text/plain")
            return
        raw = self.rfile.read(int(length))

        def work() -> dict:
            body = json.loads(raw)
            if not isinstance(body, dict):
                raise ValueError("expected a JSON object")
            return self.web.post(self.path, body)

        self.answer(work)
