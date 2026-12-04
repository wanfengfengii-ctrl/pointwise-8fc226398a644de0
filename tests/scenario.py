import json
from contextlib import ExitStack
from dataclasses import dataclass, field
from http.client import HTTPConnection, HTTPException, RemoteDisconnected
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Lock, Thread
from urllib.parse import urlencode, urlsplit

from issue.http import StationLink, initialize_desk, serve_desk
from station.http import initialize_station, serve_station


SAMPLE = Path(__file__).resolve().parents[1] / 'examples' / 'festival.json'
SEAT_KEYS = {'A': bytes.fromhex('11' * 32), 'B': bytes.fromhex('22' * 32)}


def require_equal(actual, expected):
    if actual != expected:
        raise AssertionError(f'expected {expected!r}, got {actual!r}')


def exchange(port, method, target, payload=None):
    connection = HTTPConnection('127.0.0.1', port, timeout=12)
    try:
        headers = {'Content-Type': 'application/json'} if payload is not None else {}
        connection.request(method, target, body=payload, headers=headers)
        response = connection.getresponse()
        return response.status, response.read()
    finally:
        connection.close()


def request(port, method, path, body=None, **query):
    target = f'{path}?{urlencode(query)}' if query else path
    payload = json.dumps(body).encode('utf-8') if body is not None else None
    status, data = exchange(port, method, target, payload)
    return status, json.loads(data)


def expect_status(result, expected):
    status, value = result
    if status != expected:
        raise AssertionError(f'expected HTTP {expected}, got {status}: {value!r}')
    return value


def permit_id(ticket):
    return ticket['permit']['permit_id']


class RunningServer:
    def __init__(self, server):
        self.server = server
        self.thread = Thread(target=server.serve_forever, kwargs={'poll_interval': 0.025}, daemon=True)
        self.thread.start()

    @property
    def port(self):
        return self.server.server_address[1]

    def close(self):
        if self.thread.is_alive():
            self.server.shutdown()
            self.thread.join()
            self.server.server_close()


@dataclass
class DeliveryRule:
    action: str
    arrived: Event = field(default_factory=Event)
    release: Event = field(default_factory=Event)


class RelayHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.forward('GET')

    def do_POST(self):
        self.forward('POST')

    def forward(self, method):
        self.close_connection = True
        length = int(self.headers.get('Content-Length', '0'))
        payload = self.rfile.read(length) if method == 'POST' else None
        port, rule = self.server.link.select(method, urlsplit(self.path).path)
        if rule is not None and rule.action == 'cut':
            return
        if rule is not None and rule.action == 'hold':
            rule.arrived.set()
            if not rule.release.wait(timeout=9):
                self.send_error(504, 'The test did not release the held request')
                return
        try:
            status, result = exchange(port, method, self.path, payload)
        except (OSError, HTTPException):
            self.send_error(502, 'The station socket failed')
            return
        if rule is not None and rule.action == 'drop_reply':
            return
        self.send_response(status)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(result)))
        self.end_headers()
        self.wfile.write(result)

    def log_message(self, format, *args):
        pass


class SeatRelay:
    def __init__(self, target):
        self.target = target
        self.rules = {}
        self.lock = Lock()
        server = ThreadingHTTPServer(('127.0.0.1', 0), RelayHandler)
        server.link = self
        self.running = RunningServer(server)

    def select(self, method, path):
        with self.lock:
            return self.target, self.rules.pop((method, path), None)

    def arm(self, method, path, action):
        rule = DeliveryRule(action)
        with self.lock:
            key = method, path
            if key in self.rules:
                raise AssertionError(f'already holding a rule for {key!r}')
            self.rules[key] = rule
        return rule

    def retarget(self, port):
        with self.lock:
            self.target = port


class Festival:
    def __init__(self, *, seed=True):
        self.seed = seed
        self.resources = ExitStack()
        self.stations = {}
        self.relays = {}
        self.proofs = {}

    def __enter__(self):
        try:
            directory = self.resources.enter_context(TemporaryDirectory(prefix='mural-festival-'))
            self.root = Path(directory)
            for seat in SEAT_KEYS:
                self.start_station(seat)
                relay = SeatRelay(self.stations[seat].port)
                self.relays[seat] = relay
                self.resources.callback(relay.running.close)
            self.start_desk()
            self.sample = json.loads(SAMPLE.read_text(encoding='utf-8'))
            if self.seed:
                self.load_day()
            return self
        except BaseException:
            self.resources.close()
            raise

    def __exit__(self, *exc):
        return self.resources.__exit__(*exc)

    def station_path(self, seat):
        return self.root / f'seat-{seat}.sqlite'

    @property
    def desk_path(self):
        return self.root / 'desk.sqlite'

    def start_station(self, seat):
        running = RunningServer(serve_station(self.station_path(seat), seat, SEAT_KEYS[seat]))
        self.stations[seat] = running
        self.resources.callback(running.close)

    def start_desk(self):
        links = {seat: StationLink(self.relays[seat].running.port, key) for seat, key in SEAT_KEYS.items()}
        self.desk = RunningServer(serve_desk(self.desk_path, links))
        self.resources.callback(self.desk.close)

    def restart_station(self, seat):
        self.stations[seat].close()
        self.start_station(seat)
        self.relays[seat].retarget(self.stations[seat].port)

    def restart_desk(self):
        self.desk.close()
        self.start_desk()

    def initialize_again(self):
        initialize_desk(self.desk_path)
        for seat, key in SEAT_KEYS.items():
            initialize_station(self.station_path(seat), seat, key)

    def load_day(self):
        expect_status(self.post('/open', self.sample['wall']), 201)
        for work in self.sample['works']:
            artwork = work['artwork']
            expect_status(self.post('/artworks', {'artwork': artwork, 'title': work['title']}), 201)
            expect_status(self.post('/revisions', {'artwork': artwork, 'revision': work['revision'],
                                                   'required_cells': work['required_cells']}), 201)
            proof = self.approve('W1', artwork, work['revision'], self.sample['orientation'])
            self.proofs[artwork] = expect_status(proof, 201)

    def post(self, path, body):
        return request(self.desk.port, 'POST', path, body)

    def get(self, path, **query):
        return request(self.desk.port, 'GET', path, **query)

    def approve(self, wall, artwork, revision, orientation):
        return self.post('/proof', {'wall': wall, 'artwork': artwork,
                                    'revision': revision, 'orientation': orientation})

    def issue(self, seat, windows, *, artwork='swallow', revision='r1', wall='W1', proof_id=None):
        if proof_id is None:
            proof_id = self.proofs[artwork]['proof_id']
        return self.post('/issue', {'wall': wall, 'artwork': artwork, 'revision': revision,
                                    'proof_id': proof_id, 'seat': seat, 'windows': windows})

    def station(self, seat, path, body):
        return request(self.relays[seat].running.port, 'POST', path, body)

    def outcome(self, seat, ticket):
        return request(self.stations[seat].port, 'GET', '/outcome', permit_id=permit_id(ticket))

    def apply(self, seat, ticket, window):
        return self.station(seat, '/apply', {'ticket': ticket, 'window': window})

    def give_back(self, seat, ticket):
        return self.station(seat, '/return', {'ticket': ticket})

    def lookup(self, ticket):
        return self.get('/lookup', permit_id=permit_id(ticket))

    def close_wall(self, event='festival', wall='W1'):
        return self.post('/close', {'event': event, 'wall': wall})


def demo():
    with Festival() as festival:
        a = expect_status(festival.issue('A', ['left', 'middle']), 201)
        overlap_status, overlap = festival.issue('B', ['middle', 'right'], artwork='wave')
        require_equal((overlap_status, overlap), (409, {'error': 'WINDOW_CONFLICT', 'windows': ['middle']}))
        b = expect_status(festival.issue('B', ['right'], artwork='wave'), 201)
        expect_status(festival.station('A', '/intake', {'ticket': a}), 200)
        festival.relays['A'].arm('POST', '/apply', 'drop_reply')
        try:
            festival.apply('A', a, 'middle')
        except RemoteDisconnected:
            pass
        else:
            raise AssertionError('the station response should have been lost')
        actual_receipt = expect_status(festival.outcome('A', a), 200)['outcome']
        require_equal((actual_receipt['permit_id'], actual_receipt['window']), (permit_id(a), 'middle'))
        festival.relays['A'].arm('GET', '/outcome', 'cut')
        require_equal(expect_status(festival.lookup(a), 200)['status'], 'pending')
        require_equal(expect_status(festival.lookup(a), 200)['outcome'], actual_receipt)
        expect_status(festival.give_back('B', b), 200)
        book = expect_status(festival.close_wall(), 200)
        festival.restart_desk()
        festival.restart_station('A')
        original_book = expect_status(festival.get('/read', book_id=book['book_id']), 200)
        require_equal(original_book, book)
        replay = expect_status(festival.apply('A', a, 'middle'), 200)
        expected = ['left', 'middle', 'right']
        actual = festival.proofs['swallow']['windows']
        downstream_expected = {'overlap': 409, 'book_windows': ['middle'], 'book_artworks': ['swallow'],
                               'same_receipt': True}
        downstream_actual = {'overlap': overlap_status,
                             'book_windows': [entry['window'] for entry in original_book['entries']],
                             'book_artworks': [entry['artwork'] for entry in original_book['entries']],
                             'same_receipt': replay == original_book['entries'][0]['receipt'] == actual_receipt}
        require_equal(actual, expected)
        require_equal(downstream_actual, downstream_expected)
        scenario = {'case_id': 'V4.SecondChoice', 'input': festival.sample,
                    'expected': expected, 'actual': actual, 'downstream_expected': downstream_expected,
                    'downstream_actual': downstream_actual,
                    'code_paths': ['proof/orientation.py', 'proof/fit.py', 'issue/availability.py',
                                   'station/apply.py', 'issue/reconcile.py', 'close/edition.py'],
                    'oracle': '手算顺时针旋转后只占每窗底部两格。中窗同时在甲的原单及乙的请求中。实际提交选择中窗，册页和复投均核对本席首次保存的首执。'}
        print('POINTWISE_SCENARIO ' + json.dumps(scenario, ensure_ascii=False, sort_keys=True))


if __name__ == '__main__':
    demo()
