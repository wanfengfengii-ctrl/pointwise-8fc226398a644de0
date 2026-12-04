import hmac
import json
from dataclasses import dataclass

from service import ServiceError, identifier
from station.receipts import Outcome, decode_outcome, encode_outcome


def parse_choices(value) -> tuple[str, ...]:
    if not isinstance(value, list) or not 1 <= len(value) <= 2:
        raise ServiceError(400, 'INVALID_CHOICES')
    choices = tuple(identifier(window, 'window') for window in value)
    if len(set(choices)) != len(choices):
        raise ServiceError(400, 'DUPLICATE_CHOICE')
    return choices


@dataclass(frozen=True)
class Permit:
    permit_id: str
    wall: str
    artwork: str
    revision: str
    proof_id: str
    seat: str
    windows: tuple[str, ...]

    def to_dict(self):
        return {'permit_id': self.permit_id, 'wall': self.wall, 'artwork': self.artwork,
                'revision': self.revision, 'proof_id': self.proof_id, 'seat': self.seat,
                'windows': list(self.windows), 'preview': self.windows[0]}

    @classmethod
    def from_dict(cls, value):
        if not isinstance(value, dict):
            raise ServiceError(400, 'INVALID_PERMIT')
        fields = ('permit_id', 'wall', 'artwork', 'revision', 'proof_id', 'seat')
        names = {field: identifier(value.get(field), field) for field in fields}
        permit = cls(**names, windows=parse_choices(value.get('windows')))
        if value != permit.to_dict():
            raise ServiceError(400, 'INVALID_PERMIT')
        return permit

    def sign(self, key: bytes) -> str:
        data = json.dumps(self.to_dict(), sort_keys=True, separators=(',', ':')).encode('ascii')
        return hmac.digest(key, data, 'sha256').hex()

    def ticket(self, key: bytes):
        return {'permit': self.to_dict(), 'signature': self.sign(key)}


@dataclass(frozen=True)
class PermitRecord:
    permit: Permit
    outcome: Outcome | None


class PermitStore:
    def __init__(self, connection):
        self.connection = connection

    def initialize(self):
        self.connection.execute('''
            CREATE TABLE IF NOT EXISTS permits (
                issuance INTEGER PRIMARY KEY,
                permit_id TEXT NOT NULL UNIQUE,
                wall TEXT NOT NULL REFERENCES layouts(wall),
                permit TEXT NOT NULL,
                outcome TEXT
            )
        ''')
        self.connection.execute('CREATE INDEX IF NOT EXISTS permits_by_wall ON permits(wall, issuance)')

    def insert(self, permit: Permit):
        self.connection.execute('''
            INSERT INTO permits (permit_id, wall, permit) VALUES (?, ?, ?)
        ''', (permit.permit_id, permit.wall, json.dumps(permit.to_dict())))

    def get(self, permit_id: str) -> PermitRecord:
        row = self.connection.execute('''
            SELECT permit, outcome FROM permits WHERE permit_id = ?
        ''', (permit_id,)).fetchone()
        if row is None:
            raise ServiceError(404, 'PERMIT_NOT_FOUND', permit_id=permit_id)
        return self._record(row)

    def list_for_wall(self, wall: str) -> tuple[PermitRecord, ...]:
        rows = self.connection.execute('''
            SELECT permit, outcome FROM permits WHERE wall = ? ORDER BY issuance
        ''', (wall,))
        return tuple(self._record(row) for row in rows)

    def record_outcome(self, permit_id: str, outcome: Outcome):
        updated = self.connection.execute('''
            UPDATE permits SET outcome = ? WHERE permit_id = ? AND outcome IS NULL
        ''', (json.dumps(encode_outcome(outcome)), permit_id))
        if updated.rowcount != 1:
            raise ServiceError(409, 'PERMIT_ALREADY_SETTLED', permit_id=permit_id)

    @staticmethod
    def _record(row) -> PermitRecord:
        permit = Permit.from_dict(json.loads(row['permit']))
        outcome = decode_outcome(json.loads(row['outcome'])) if row['outcome'] is not None else None
        return PermitRecord(permit, outcome)
