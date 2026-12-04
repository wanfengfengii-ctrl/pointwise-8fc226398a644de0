import argparse
import json
from dataclasses import dataclass
from functools import partial
from http.client import HTTPException
from http.server import ThreadingHTTPServer
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, ProxyHandler, build_opener

from close.edition import BookStore
from close.readback import read_book
from close.review import ClosingService
from issue.desk import IssuingDesk
from issue.permits import PermitStore
from issue.recovery import IssuanceRecoveryService
from issue.recovery_store import PENDING, RecoveryStore
from issue.requests import IssuanceRequestStore
from issue.station_client import StationEvidenceClient
from proof.approvals import ProofService
from proof.artworks import ArtworkCatalog
from proof.revisions import RevisionStore
from service import (JsonHandler, ServiceError, database, identifier, key_from_hex,
                     query_identifier, write_transaction)
from wall.layouts import LayoutStore
from wall.opening import WallOpening


@dataclass(frozen=True)
class StationLink:
    port: int
    key: bytes


class NoRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def fetch_station_outcome(stations, seat: str, permit_id: str):
    link = stations.get(seat)
    if link is None:
        return None
    params = urlencode({'permit_id': permit_id})
    url = f'http://127.0.0.1:{link.port}/outcome?{params}'
    opener = build_opener(ProxyHandler({}), NoRedirects())
    try:
        with opener.open(url, timeout=5) as reply:
            return json.load(reply)
    except (OSError, HTTPException, ValueError):
        return None


def initialize_desk(path):
    with database(path) as connection, write_transaction(connection):
        layouts = LayoutStore(connection)
        catalog = ArtworkCatalog(connection)
        revisions = RevisionStore(connection, catalog)
        stores = (layouts, catalog, revisions, ProofService(connection, layouts, revisions),
                  PermitStore(connection), BookStore(connection),
                  IssuanceRequestStore(connection), RecoveryStore(connection))
        for store in stores:
            store.initialize()


class DeskHandler(JsonHandler):
    def dispatch(self, method, path, query, body):
        with database(self.server.database_path) as connection:
            return self.route(connection, method, path, query, body)

    def route(self, connection, method, path, query, body):
        layouts = LayoutStore(connection)
        opening = WallOpening(layouts)
        catalog = ArtworkCatalog(connection)
        revisions = RevisionStore(connection, catalog)
        proofs = ProofService(connection, layouts, revisions)
        stations = self.server.stations
        evidence_client = StationEvidenceClient(stations)
        desk = IssuingDesk(connection, opening, proofs, stations,
                           partial(fetch_station_outcome, stations), evidence_client)
        recovery_service = IssuanceRecoveryService(connection, layouts, proofs,
                                                   desk.permits, stations, evidence_client)
        match method, path:
            case 'POST', '/open':
                with write_transaction(connection):
                    wall = opening.open(body.get('event'), body.get('wall'), body.get('windows'),
                                        body.get('exclusions', []),
                                        body.get('recoverable_issuance', False))
                return 201, wall.to_dict()
            case 'GET', '/wall':
                return 200, layouts.get(query_identifier(query, 'wall')).to_dict()
            case 'POST', '/artworks':
                with write_transaction(connection):
                    artwork = catalog.register(body.get('artwork'), body.get('title'))
                return 201, artwork.to_dict()
            case 'POST', '/revisions':
                with write_transaction(connection):
                    revision = revisions.register(body.get('artwork'), body.get('revision'),
                                                  body.get('required_cells'))
                return 201, revision.to_dict()
            case 'POST', '/proof':
                with write_transaction(connection):
                    proof = proofs.approve(body.get('wall'), body.get('artwork'), body.get('revision'),
                                           body.get('orientation'))
                return 201, proof.to_dict()
            case 'GET', '/proof':
                return 200, proofs.get(query_identifier(query, 'proof_id')).to_dict()
            case 'POST', '/issue':
                self._require_recovery_not_pending(connection, layouts, body.get('wall'))
                permit, replayed = desk.issue(body.get('wall'), body.get('artwork'), body.get('revision'),
                                              body.get('proof_id'), body.get('seat'), body.get('windows'),
                                              body.get('request_id'))
                status = 200 if replayed else 201
                return status, permit.ticket(stations[permit.seat].key)
            case 'GET', '/lookup':
                return 200, desk.lookup(query_identifier(query, 'permit_id')).to_dict()
            case 'POST', '/close':
                closing = ClosingService(connection, desk, layouts, opening)
                result = closing.close(identifier(body.get('event'), 'event'),
                                       identifier(body.get('wall'), 'wall'))
                return (202 if result['status'] == 'pending' else 200), result
            case 'GET', '/read':
                return 200, read_book(BookStore(connection), query_identifier(query, 'book_id')).to_dict()
            case 'POST', '/recover-issuance':
                return recovery_service.request_recovery(body.get('wall'), body.get('recovery_id'))
            case 'GET', '/recover-issuance':
                _status, recovery = recovery_service.get_recovery(
                    query_identifier(query, 'recovery_id'))
                return 200, recovery
            case _:
                raise ServiceError(404, 'ENDPOINT_NOT_FOUND')

    @staticmethod
    def _require_recovery_not_pending(connection, layouts, wall_value):
        try:
            wall = identifier(wall_value, 'wall')
            layout = layouts.get(wall)
        except ServiceError as error:
            if error.status == 404:
                raise
            raise
        if not layout.recoverable_issuance:
            return
        recovery = RecoveryStore(connection).find_for_wall(wall)
        if recovery is not None and recovery['status'] == PENDING:
            raise ServiceError(202, 'RECOVERY_PENDING', wall=wall,
                               recovery_id=recovery['recovery_id'])


def serve_desk(path, stations, port=0):
    initialize_desk(path)
    server = ThreadingHTTPServer(('127.0.0.1', port), DeskHandler)
    server.database_path = path
    server.stations = dict(stations)
    return server


def main():
    parser = argparse.ArgumentParser(description='Run the mural festival issuing desk')
    parser.add_argument('--db', required=True)
    parser.add_argument('--port', required=True, type=int)
    parser.add_argument('--seat', action='append', nargs=3, metavar=('NAME', 'PORT', 'KEY_HEX'), required=True)
    args = parser.parse_args()
    stations = {}
    for name, station_port, secret in args.seat:
        try:
            identifier(name, 'seat')
            number = int(station_port)
            if name in stations or not 1 <= number <= 65535:
                raise ValueError('seat names must be unique and station ports must be valid')
            stations[name] = StationLink(number, key_from_hex(secret))
        except (ValueError, ServiceError) as error:
            parser.error(str(error))
    with serve_desk(args.db, stations, args.port) as server:
        server.serve_forever()


if __name__ == '__main__':
    main()
