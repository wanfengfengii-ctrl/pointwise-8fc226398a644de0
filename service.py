import json
import sqlite3
from contextlib import closing, contextmanager
from http.server import BaseHTTPRequestHandler
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4


class ServiceError(Exception):
    def __init__(self, status, code, **details):
        super().__init__(code)
        self.status = status
        self.body = {'error': code, **details}


def identifier(value, field):
    if not isinstance(value, str) or not value or value.strip() != value:
        raise ServiceError(400, 'INVALID_IDENTIFIER', field=field)
    return value


def query_identifier(query, field):
    values = query.get(field, [])
    if len(values) != 1:
        raise ServiceError(400, 'INVALID_QUERY', field=field)
    return identifier(values[0], field)


def key_from_hex(value):
    if len(value) != 64:
        raise ValueError('seat key must contain 64 hexadecimal digits')
    key = bytes.fromhex(value)
    if len(key) != 32:
        raise ValueError('seat key must contain 64 hexadecimal digits')
    return key


def new_id(prefix):
    return f'{prefix}-{uuid4().hex}'


@contextmanager
def database(path):
    with closing(sqlite3.connect(path, isolation_level=None, timeout=8)) as connection:
        connection.row_factory = sqlite3.Row
        connection.execute('PRAGMA foreign_keys = ON')
        yield connection


@contextmanager
def write_transaction(connection):
    connection.execute('BEGIN IMMEDIATE')
    with connection:
        yield


class JsonHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.handle_json('GET')

    def do_POST(self):
        self.handle_json('POST')

    def handle_json(self, method):
        try:
            target = urlsplit(self.path)
            query = parse_qs(target.query, keep_blank_values=True)
            body = self.read_object() if method == 'POST' else {}
            status, response = self.dispatch(method, target.path, query, body)
        except ServiceError as error:
            status, response = error.status, error.body
        self.send_json(status, response)

    def read_object(self):
        try:
            length = int(self.headers.get('Content-Length', '0'))
            if not 0 < length <= 1024 * 1024:
                raise ValueError('invalid body length')
            body = json.loads(self.rfile.read(length))
        except ValueError as error:
            raise ServiceError(400, 'INVALID_JSON') from error
        if not isinstance(body, dict):
            raise ServiceError(400, 'INVALID_JSON_OBJECT')
        return body

    def send_json(self, status, value):
        data = json.dumps(value, ensure_ascii=True).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, format, *args):
        pass
