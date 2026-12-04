import json

from service import ServiceError

PENDING = 'pending'
COMPLETED = 'completed'


class RecoveryStore:
    """Persistent state of a trial-wall backup recovery on the issuing desk."""

    def __init__(self, connection):
        self.connection = connection

    def initialize(self):
        self.connection.execute('''
            CREATE TABLE IF NOT EXISTS issuance_recoveries (
                recovery_id TEXT PRIMARY KEY,
                wall TEXT NOT NULL UNIQUE,
                status TEXT NOT NULL CHECK (status IN ('pending', 'completed')),
                restored_permits TEXT NOT NULL
            )
        ''')

    def get(self, recovery_id: str):
        row = self.connection.execute('''
            SELECT recovery_id, wall, status, restored_permits
            FROM issuance_recoveries WHERE recovery_id = ?
        ''', (recovery_id,)).fetchone()
        if row is None:
            return None
        return {'recovery_id': row['recovery_id'], 'wall': row['wall'], 'status': row['status'],
                'restored_permits': json.loads(row['restored_permits'])}

    def find_for_wall(self, wall: str):
        row = self.connection.execute('''
            SELECT recovery_id, wall, status, restored_permits
            FROM issuance_recoveries WHERE wall = ?
        ''', (wall,)).fetchone()
        if row is None:
            return None
        return {'recovery_id': row['recovery_id'], 'wall': row['wall'], 'status': row['status'],
                'restored_permits': json.loads(row['restored_permits'])}

    def insert_pending(self, recovery_id: str, wall: str):
        inserted = self.connection.execute('''
            INSERT INTO issuance_recoveries (recovery_id, wall, status, restored_permits)
            VALUES (?, ?, ?, ?) ON CONFLICT(recovery_id) DO NOTHING
        ''', (recovery_id, wall, PENDING, json.dumps([])))
        if not inserted.rowcount:
            raise ServiceError(409, 'RECOVERY_EXISTS', recovery_id=recovery_id)

    def complete(self, recovery_id: str, restored_permits):
        self.connection.execute('''
            UPDATE issuance_recoveries SET status = ?, restored_permits = ?
            WHERE recovery_id = ?
        ''', (COMPLETED, json.dumps(sorted(set(restored_permits))), recovery_id))
