import hashlib
import hmac
import json

from service import ServiceError


def _canonical(value) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(',', ':')).encode('ascii')


def sign_envelope(seat_key: bytes, payload: dict) -> str:
    return hmac.digest(seat_key, _canonical(payload), 'sha256').hex()


def _require_signature(seat_key: bytes, payload: dict, signature, code: str):
    if not isinstance(signature, str) or not hmac.compare_digest(
            sign_envelope(seat_key, payload).encode('ascii'),
            signature.encode('ascii', 'replace')):
        raise ServiceError(403, code)


class IssuanceEvidenceStore:
    """Durable issuance evidence kept by a posting station.

    The evidence is independent of the issuing desk's database: a station can
    hold the proof of an established issuance while the desk has been swapped
    back to a pre-issuance backup. Entries are written only after the desk's
    envelope signature has been verified with this seat's key.
    """

    def __init__(self, connection, seat: str, key: bytes):
        self.connection = connection
        self.seat = seat
        self.key = key

    def initialize(self):
        self.connection.execute('''
            CREATE TABLE IF NOT EXISTS station_issuance_evidence (
                evidence_id INTEGER PRIMARY KEY,
                wall TEXT NOT NULL,
                request_id TEXT NOT NULL,
                permit_id TEXT NOT NULL UNIQUE,
                seat TEXT NOT NULL,
                ticket TEXT NOT NULL,
                source_seat TEXT NOT NULL,
                recovery_id TEXT,
                UNIQUE (wall, request_id)
            )
        ''')
        self.connection.execute('''
            CREATE TABLE IF NOT EXISTS station_recovery_fences (
                wall TEXT PRIMARY KEY,
                recovery_id TEXT NOT NULL
            )
        ''')

    def accept_evidence(self, envelope):
        if not isinstance(envelope, dict):
            raise ServiceError(400, 'INVALID_EVIDENCE')
        fields = ('wall', 'request_id', 'permit_id', 'seat', 'ticket', 'source_seat')
        payload = {field: envelope.get(field) for field in fields}
        payload['recovery_id'] = envelope.get('recovery_id')
        signature = envelope.get('signature')
        _require_signature(self.key, payload, signature, 'INVALID_EVIDENCE_SIGNATURE')
        wall = self._identifier(payload['wall'], 'wall')
        request_id = self._identifier(payload['request_id'], 'request_id')
        permit_id = self._identifier(payload['permit_id'], 'permit_id')
        seat = self._identifier(payload['seat'], 'seat')
        source_seat = self._identifier(payload['source_seat'], 'source_seat')
        recovery_id = payload['recovery_id']
        if recovery_id is not None:
            self._identifier(recovery_id, 'recovery_id')
        if not isinstance(payload['ticket'], dict):
            raise ServiceError(400, 'INVALID_TICKET')
        fence = self.get_fence(wall)
        if fence is not None and recovery_id != fence:
            # A late request from the old issuing process cannot create a new
            # effective ticket once this wall's recovery cutoff is installed.
            raise ServiceError(409, 'RECOVERY_FENCE_CLOSED', wall=wall, recovery_id=fence)
        ticket_text = json.dumps(payload['ticket'], sort_keys=True, separators=(',', ':'))
        self.connection.execute('''
            INSERT INTO station_issuance_evidence (wall, request_id, permit_id, seat, ticket,
                                                   source_seat, recovery_id)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(permit_id) DO NOTHING
        ''', (wall, request_id, permit_id, seat, ticket_text, source_seat, recovery_id))
        stored = self.get_permit(permit_id)
        if stored is None or stored['wall'] != wall or stored['request_id'] != request_id \
                or stored['seat'] != seat or stored['source_seat'] != source_seat \
                or stored['recovery_id'] != recovery_id \
                or stored['ticket'] != payload['ticket']:
            raise ServiceError(409, 'EVIDENCE_BINDING_MISMATCH', permit_id=permit_id)
        return stored

    def list_wall(self, wall: str):
        rows = self.connection.execute('''
            SELECT wall, request_id, permit_id, seat, ticket, source_seat, recovery_id
            FROM station_issuance_evidence WHERE wall = ? ORDER BY evidence_id
        ''', (wall,)).fetchall()
        return [self._row(row) for row in rows]

    def get_permit(self, permit_id: str):
        row = self.connection.execute('''
            SELECT wall, request_id, permit_id, seat, ticket, source_seat, recovery_id
            FROM station_issuance_evidence WHERE permit_id = ?
        ''', (permit_id,)).fetchone()
        return self._row(row) if row is not None else None

    def install_fence(self, envelope):
        if not isinstance(envelope, dict):
            raise ServiceError(400, 'INVALID_RECOVERY_FENCE')
        payload = {'wall': envelope.get('wall'), 'recovery_id': envelope.get('recovery_id')}
        _require_signature(self.key, payload, envelope.get('signature'),
                           'INVALID_RECOVERY_FENCE_SIGNATURE')
        wall = self._identifier(payload['wall'], 'wall')
        recovery_id = self._identifier(payload['recovery_id'], 'recovery_id')
        existing = self.get_fence(wall)
        if existing is not None:
            if existing != recovery_id:
                raise ServiceError(409, 'RECOVERY_FENCE_CONFLICT', wall=wall, recovery_id=existing)
            return {'wall': wall, 'recovery_id': existing}
        self.connection.execute('''
            INSERT INTO station_recovery_fences (wall, recovery_id) VALUES (?, ?)
        ''', (wall, recovery_id))
        return {'wall': wall, 'recovery_id': recovery_id}

    def get_fence(self, wall: str) -> str | None:
        row = self.connection.execute('''
            SELECT recovery_id FROM station_recovery_fences WHERE wall = ?
        ''', (wall,)).fetchone()
        return row['recovery_id'] if row is not None else None

    @staticmethod
    def _identifier(value, field: str) -> str:
        if not isinstance(value, str) or not value or value.strip() != value:
            raise ServiceError(400, 'INVALID_IDENTIFIER', field=field)
        return value

    @staticmethod
    def _row(row):
        return {'wall': row['wall'], 'request_id': row['request_id'], 'permit_id': row['permit_id'],
                'seat': row['seat'], 'ticket': json.loads(row['ticket']),
                'source_seat': row['source_seat'], 'recovery_id': row['recovery_id']}
