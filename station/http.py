import argparse
import hashlib
from http.server import ThreadingHTTPServer

from service import (JsonHandler, ServiceError, database, identifier, key_from_hex,
                     query_identifier, write_transaction)
from station.apply import apply_permit
from station.evidence import IssuanceEvidenceStore
from station.intake import IntakeStore
from station.outcomes import OutcomeStore
from station.receipts import encode_outcome
from station.returns import return_permit


def initialize_station(path, seat: str, key: bytes):
    fingerprint = hashlib.sha256(key).hexdigest()
    with database(path) as connection, write_transaction(connection):
        connection.execute('''
            CREATE TABLE IF NOT EXISTS station_identity (
                singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
                seat TEXT NOT NULL,
                key_fingerprint TEXT NOT NULL
            )
        ''')
        connection.execute('''
            INSERT INTO station_identity (singleton, seat, key_fingerprint) VALUES (1, ?, ?)
            ON CONFLICT(singleton) DO NOTHING
        ''', (seat, fingerprint))
        stored = connection.execute('SELECT seat, key_fingerprint FROM station_identity').fetchone()
        if (stored['seat'], stored['key_fingerprint']) != (seat, fingerprint):
            raise ValueError('the database belongs to a different station configuration')
        IntakeStore(connection, seat, key).initialize()
        OutcomeStore(connection).initialize()
        IssuanceEvidenceStore(connection, seat, key).initialize()


class StationHandler(JsonHandler):
    def dispatch(self, method, path, query, body):
        seat, key = self.server.seat, self.server.key
        with database(self.server.database_path) as connection:
            evidence = IssuanceEvidenceStore(connection, seat, key)
            match method, path:
                case 'POST', '/intake':
                    with write_transaction(connection):
                        item = IntakeStore(connection, seat, key).accept(body.get('ticket'))
                    return 200, {'permit_id': item.permit.permit_id, 'status': 'received'}
                case 'POST', '/apply':
                    receipt = apply_permit(connection, seat, key, body.get('ticket'), body.get('window'))
                    return 200, encode_outcome(receipt)
                case 'POST', '/return':
                    receipt = return_permit(connection, seat, key, body.get('ticket'))
                    return 200, encode_outcome(receipt)
                case 'GET', '/outcome':
                    permit_id = query_identifier(query, 'permit_id')
                    outcome = OutcomeStore(connection).get(permit_id)
                    return 200, {'outcome': encode_outcome(outcome) if outcome is not None else None}
                case 'POST', '/issuance-evidence':
                    with write_transaction(connection):
                        record = evidence.accept_evidence(body)
                    return 200, record
                case 'GET', '/issuance-evidence':
                    wall = query_identifier(query, 'wall')
                    return 200, {'wall': wall, 'evidence': evidence.list_wall(wall)}
                case 'POST', '/recovery-fence':
                    with write_transaction(connection):
                        result = evidence.install_fence(body)
                    return 200, result
                case _:
                    raise ServiceError(404, 'ENDPOINT_NOT_FOUND')


def serve_station(path, seat: str, key: bytes, port=0):
    initialize_station(path, seat, key)
    server = ThreadingHTTPServer(('127.0.0.1', port), StationHandler)
    server.database_path = path
    server.seat = seat
    server.key = key
    return server


def main():
    parser = argparse.ArgumentParser(description='Run a mural festival posting station')
    parser.add_argument('--db', required=True)
    parser.add_argument('--seat', required=True)
    parser.add_argument('--key', required=True)
    parser.add_argument('--port', required=True, type=int)
    args = parser.parse_args()
    try:
        seat = identifier(args.seat, 'seat')
        key = key_from_hex(args.key)
        server = serve_station(args.db, seat, key, args.port)
    except (ValueError, ServiceError) as error:
        parser.error(str(error))
    with server:
        server.serve_forever()


if __name__ == '__main__':
    main()
