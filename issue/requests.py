from dataclasses import dataclass

from service import ServiceError

UNCERTAIN = 'uncertain'
ESTABLISHED = 'established'
REQUEST_STATES = (UNCERTAIN, ESTABLISHED)


@dataclass(frozen=True)
class IssuanceRequest:
    request_id: str
    wall: str
    permit_id: str
    seat: str
    window: str
    artwork: str
    revision: str
    proof_id: str
    status: str

    def to_dict(self):
        return {'request_id': self.request_id, 'wall': self.wall, 'permit_id': self.permit_id,
                'seat': self.seat, 'window': self.window, 'artwork': self.artwork,
                'revision': self.revision, 'proof_id': self.proof_id, 'status': self.status}


class IssuanceRequestStore:
    """Trial-wall application bindings held by the issuing desk.

    ``uncertain`` rows are requests whose durable evidence could not yet be
    confirmed at any posting station. Their window stays protected while the
    answer is unverified. Recovery clears and rebuilds this table from the
    stations' independent evidence.
    """

    def __init__(self, connection):
        self.connection = connection

    def initialize(self):
        self.connection.execute('''
            CREATE TABLE IF NOT EXISTS issuance_requests (
                request_id TEXT NOT NULL,
                wall TEXT NOT NULL REFERENCES layouts(wall),
                permit_id TEXT NOT NULL UNIQUE,
                seat TEXT NOT NULL,
                window TEXT NOT NULL,
                artwork TEXT NOT NULL,
                revision TEXT NOT NULL,
                proof_id TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN ('uncertain', 'established')),
                PRIMARY KEY (wall, request_id)
            )
        ''')
        self.connection.execute('''
            CREATE INDEX IF NOT EXISTS issuance_requests_by_wall
            ON issuance_requests(wall, request_id)
        ''')

    def insert(self, request: IssuanceRequest):
        self.connection.execute('''
            INSERT INTO issuance_requests (request_id, wall, permit_id, seat, window,
                                           artwork, revision, proof_id, status)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        ''', (request.request_id, request.wall, request.permit_id, request.seat, request.window,
              request.artwork, request.revision, request.proof_id, request.status))

    def get(self, wall: str, request_id: str) -> IssuanceRequest | None:
        row = self.connection.execute('''
            SELECT * FROM issuance_requests WHERE wall = ? AND request_id = ?
        ''', (wall, request_id)).fetchone()
        return self._row(row) if row is not None else None

    def get_by_permit(self, permit_id: str) -> IssuanceRequest | None:
        row = self.connection.execute('''
            SELECT * FROM issuance_requests WHERE permit_id = ?
        ''', (permit_id,)).fetchone()
        return self._row(row) if row is not None else None

    def mark_established(self, permit_id: str):
        updated = self.connection.execute('''
            UPDATE issuance_requests SET status = ? WHERE permit_id = ?
        ''', (ESTABLISHED, permit_id))
        if updated.rowcount != 1:
            raise ServiceError(409, 'REQUEST_NOT_FOUND', permit_id=permit_id)

    def list_for_wall(self, wall: str) -> tuple[IssuanceRequest, ...]:
        rows = self.connection.execute('''
            SELECT * FROM issuance_requests WHERE wall = ? ORDER BY rowid
        ''', (wall,))
        return tuple(self._row(row) for row in rows)

    def clear_wall(self, wall: str):
        self.connection.execute('DELETE FROM issuance_requests WHERE wall = ?', (wall,))

    @staticmethod
    def _row(row) -> IssuanceRequest:
        return IssuanceRequest(row['request_id'], row['wall'], row['permit_id'], row['seat'],
                               row['window'], row['artwork'], row['revision'], row['proof_id'],
                               row['status'])
