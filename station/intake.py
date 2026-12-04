import hmac
import json
from dataclasses import dataclass

from issue.permits import Permit
from service import ServiceError


@dataclass(frozen=True)
class ReceivedPermit:
    permit: Permit
    signature: str


class IntakeStore:
    def __init__(self, connection, seat: str, key: bytes):
        self.connection = connection
        self.seat = seat
        self.key = key

    def initialize(self):
        self.connection.execute('''
            CREATE TABLE IF NOT EXISTS station_intake (
                permit_id TEXT PRIMARY KEY,
                seat TEXT NOT NULL,
                permit TEXT NOT NULL,
                signature TEXT NOT NULL
            )
        ''')

    def accept(self, ticket) -> ReceivedPermit:
        if not isinstance(ticket, dict):
            raise ServiceError(400, 'INVALID_TICKET')
        permit = Permit.from_dict(ticket.get('permit'))
        if permit.seat != self.seat:
            raise ServiceError(403, 'WRONG_SEAT', seat=self.seat)
        signature = ticket.get('signature')
        if not isinstance(signature, str) or not hmac.compare_digest(permit.sign(self.key).encode('ascii'),
                                                                      signature.encode('ascii', 'replace')):
            raise ServiceError(403, 'INVALID_PERMIT_SIGNATURE')
        received = ReceivedPermit(permit, signature)
        self.connection.execute('''
            INSERT INTO station_intake (permit_id, seat, permit, signature) VALUES (?, ?, ?, ?)
            ON CONFLICT(permit_id) DO NOTHING
        ''', (permit.permit_id, permit.seat, json.dumps(permit.to_dict()), signature))
        stored = self.get(permit.permit_id)
        if stored != received:
            raise ServiceError(409, 'INTAKE_BINDING_MISMATCH', permit_id=permit.permit_id)
        return stored

    def get(self, permit_id: str) -> ReceivedPermit | None:
        row = self.connection.execute('''
            SELECT permit, signature FROM station_intake WHERE permit_id = ?
        ''', (permit_id,)).fetchone()
        if row is None:
            return None
        return ReceivedPermit(Permit.from_dict(json.loads(row['permit'])), row['signature'])
