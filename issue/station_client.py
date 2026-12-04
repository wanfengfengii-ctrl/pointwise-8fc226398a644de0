"""Desk-side HTTP client for the cross-service issuance evidence protocol.

Every call targets one posting station. A fresh connection is used for each
call because the test relays close their side of the socket; reusing a pooled
keep-alive connection would report a false transport failure. Transport errors
are returned as an ``unreachable`` result so the desk keeps uncertain windows
protected rather than guessing that an issuance never established.
"""
import json
from dataclasses import dataclass
from http.client import HTTPConnection, HTTPException

from station.evidence import sign_envelope


@dataclass(frozen=True)
class StationCallResult:
    reachable: bool
    status: int | None
    body: dict | None


class StationEvidenceClient:
    def __init__(self, stations):
        self.stations = stations

    def _exchange(self, seat: str, method: str, path: str, payload: dict | None,
                  query: str = '') -> StationCallResult:
        link = self.stations.get(seat)
        if link is None:
            return StationCallResult(False, None, None)
        data = json.dumps(payload).encode('utf-8') if payload is not None else None
        target = f'{path}?{query}' if query else path
        connection = HTTPConnection('127.0.0.1', link.port, timeout=5)
        try:
            headers = {'Connection': 'close'}
            if data is not None:
                headers['Content-Type'] = 'application/json'
            connection.request(method, target, body=data, headers=headers)
            response = connection.getresponse()
            body = json.loads(response.read())
            status = response.status
        except (OSError, HTTPException, ValueError):
            return StationCallResult(False, None, None)
        finally:
            connection.close()
        if not isinstance(body, dict):
            return StationCallResult(True, status, None)
        return StationCallResult(True, status, body)

    def submit_evidence(self, seat: str, *, wall, request_id, permit_id, designated_seat,
                        ticket, source_seat, recovery_id=None) -> StationCallResult:
        link = self.stations.get(seat)
        if link is None:
            return StationCallResult(False, None, None)
        payload = {'wall': wall, 'request_id': request_id, 'permit_id': permit_id,
                   'seat': designated_seat, 'ticket': ticket, 'source_seat': source_seat,
                   'recovery_id': recovery_id}
        payload['signature'] = sign_envelope(link.key, payload)
        return self._exchange(seat, 'POST', '/issuance-evidence', payload)

    def fetch_evidence(self, seat: str, wall: str) -> StationCallResult:
        from urllib.parse import urlencode
        return self._exchange(seat, 'GET', '/issuance-evidence', None,
                              query=urlencode({'wall': wall}))

    def install_fence(self, seat: str, wall: str, recovery_id: str) -> StationCallResult:
        link = self.stations.get(seat)
        if link is None:
            return StationCallResult(False, None, None)
        payload = {'wall': wall, 'recovery_id': recovery_id}
        payload['signature'] = sign_envelope(link.key, payload)
        return self._exchange(seat, 'POST', '/recovery-fence', payload)
