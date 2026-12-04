import json
import sqlite3
from contextlib import closing
from dataclasses import dataclass, field
from http.client import HTTPConnection, HTTPException, RemoteDisconnected
from http.server import ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Lock
from urllib.parse import urlsplit

from tests.scenario import (
    SAMPLE, SEAT_KEYS, DeliveryRule, Festival, RelayHandler, RunningServer,
    SeatRelay, expect_status, permit_id, require_equal,
)


@dataclass(frozen=True)
class WireCall:
    method: str
    target: str
    body: bytes | None
    headers: dict[str, str]

    def send(self, port):
        conn = HTTPConnection("127.0.0.1", port, timeout=12)
        try:
            conn.request(self.method, self.target, self.body, self.headers)
            response = conn.getresponse()
            return response.status, response.read()
        finally:
            conn.close()


@dataclass
class ObservedRule(DeliveryRule):
    call: WireCall | None = None
    response: tuple[int, bytes] | None = None
    forwarded: Event = field(default_factory=Event)


class RecoveryRelayHandler(RelayHandler):
    def forward(self, method):
        self.close_connection = True
        length = int(self.headers.get("Content-Length", "0"))
        body = self.rfile.read(length) if method == "POST" else None
        headers = {k: v for k, v in self.headers.items()
                   if k.lower() not in {"host", "connection", "content-length", "transfer-encoding"}}
        call = WireCall(method, self.path, body, headers)
        port, rule = self.server.link.select(method, urlsplit(self.path).path)
        if port is None:
            return
        if rule is not None:
            rule.call = call
            rule.arrived.set()
            if rule.action in {"cut", "defer"}:
                return
            if rule.action == "hold" and not rule.release.wait(timeout=9):
                self.send_error(504, "Held request was not released")
                return
        try:
            status, result = call.send(port)
        except (OSError, HTTPException):
            self.send_error(502, "Station socket failed")
            return
        if rule is not None:
            rule.response = (status, result)
            rule.forwarded.set()
            if rule.action == "drop_reply":
                return
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(result)))
        self.end_headers()
        self.wfile.write(result)


class RecoveryRelay(SeatRelay):
    def __init__(self, target):
        self.target = target
        self.rules = {}
        self.lock = Lock()
        self.available = True
        server = ThreadingHTTPServer(("127.0.0.1", 0), RecoveryRelayHandler)
        server.link = self
        self.running = RunningServer(server)

    def set_available(self, available):
        with self.lock:
            self.available = available

    def select(self, method, path):
        with self.lock:
            if not self.available:
                return None, None
            return self.target, self.rules.pop((method, path), None)

    def arm(self, method, path, action):
        if action not in {"cut", "defer", "hold", "drop_reply"}:
            raise ValueError("Unknown delivery action")
        rule = ObservedRule(action)
        with self.lock:
            key = method, path
            if key in self.rules:
                raise ValueError("A rule is already armed for that route")
            self.rules[key] = rule
        return rule

    def replay(self, rule):
        if rule.action != "defer" or rule.call is None:
            raise ValueError("No deferred request to deliver")
        with self.lock:
            target = self.target
        return rule.call.send(target)


class RecoveryFestival(Festival):
    def __enter__(self):
        try:
            folder = self.resources.enter_context(TemporaryDirectory(prefix="mural-recovery-"))
            self.root = Path(folder)
            self.sample = json.loads(SAMPLE.read_text(encoding="utf-8"))
            for seat in SEAT_KEYS:
                self.start_station(seat)
                relay = RecoveryRelay(self.stations[seat].port)
                self.relays[seat] = relay
                self.resources.callback(relay.running.close)
            self.start_desk()
            if self.seed:
                self.load_day()
            return self
        except BaseException:
            self.resources.close()
            raise

    def load_trial(self):
        self.sample["wall"]["recoverable_issuance"] = True
        self.load_day()

    def save_image(self):
        image = self.root / "desk-before.sqlite"
        if image.exists():
            raise ValueError("A before-image is already saved")
        with closing(sqlite3.connect(self.desk_path)) as source, closing(sqlite3.connect(image)) as target:
            source.backup(target)
        return image

    def restore_image(self, image):
        if not image.is_file():
            raise ValueError("Before-image is missing")
        self.desk.close()
        with closing(sqlite3.connect(image)) as source, closing(sqlite3.connect(self.desk_path)) as target:
            source.backup(target)
        self.start_desk()

    def trial_issue(self, request_id, seat, window, artwork="swallow"):
        return self.post("/issue", {"wall": "W1", "artwork": artwork, "revision": "r1",
                                    "proof_id": self.proofs[artwork]["proof_id"], "seat": seat,
                                    "windows": [window], "request_id": request_id})

    def recover(self, recovery_id):
        return self.post("/recover-issuance", {"wall": "W1", "recovery_id": recovery_id})


def ordinary_comparison():
    with RecoveryFestival() as festival:
        image = festival.save_image()
        p = expect_status(festival.issue("A", ["left"]), 201)
        require_equal(expect_status(festival.outcome("A", p), 200), {"outcome": None})
        festival.restore_image(image)
        lookup_status = festival.lookup(p)[0]
        issue_status, q = festival.issue("B", ["left"], artwork="wave")
        require_equal((lookup_status, issue_status), (404, 201))
        relay = festival.relays["A"]
        rule = relay.arm("POST", "/apply", "defer")
        try:
            festival.apply("A", p, "left")
        except RemoteDisconnected:
            pass
        else:
            raise AssertionError("Expected the delayed request to lose its response")
        require_equal(rule.arrived.is_set(), True)
        require_equal(expect_status(festival.outcome("A", p), 200), {"outcome": None})
        status, data = relay.replay(rule)
        first = expect_status((status, json.loads(data)), 200)
        second = expect_status(festival.apply("B", q, "left"), 200)
        require_equal([first["window"], second["window"]], ["left", "left"])
        require_equal([first["permit_id"], second["permit_id"]], [permit_id(p), permit_id(q)])
        print(json.dumps({"case": "ordinary-before-image", "old_lookup": lookup_status,
                          "new_issue": issue_status, "receipts": [first, second]}, ensure_ascii=False))


if __name__ == "__main__":
    ordinary_comparison()
