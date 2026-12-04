import json
from dataclasses import dataclass

from service import ServiceError
from wall.exclusions import parse_exclusions
from wall.grid import Cell
from wall.windows import WallWindow, validate_windows


@dataclass(frozen=True)
class WallRevision:
    wall: str
    event: str
    windows: tuple[WallWindow, ...]
    exclusions: frozenset[Cell]
    is_open: bool
    recoverable_issuance: bool = False

    def to_dict(self):
        return {
            'wall': self.wall,
            'event': self.event,
            'windows': [window.to_dict() for window in self.windows],
            'exclusions': [list(cell) for cell in sorted(self.exclusions)],
            'is_open': self.is_open,
            'recoverable_issuance': self.recoverable_issuance,
        }


class LayoutStore:
    def __init__(self, connection):
        self.connection = connection

    def initialize(self):
        self.connection.execute('''
            CREATE TABLE IF NOT EXISTS layouts (
                wall TEXT PRIMARY KEY,
                event TEXT NOT NULL,
                windows TEXT NOT NULL,
                exclusions TEXT NOT NULL,
                is_open INTEGER NOT NULL CHECK (is_open IN (0, 1))
            )
        ''')
        columns = {row['name'] for row in self.connection.execute('PRAGMA table_info(layouts)')}
        if 'recoverable_issuance' not in columns:
            self.connection.execute(
                'ALTER TABLE layouts ADD COLUMN recoverable_issuance INTEGER NOT NULL DEFAULT 0')

    def insert(self, revision: WallRevision):
        data = revision.to_dict()
        inserted = self.connection.execute('''
            INSERT INTO layouts (wall, event, windows, exclusions, is_open, recoverable_issuance)
            VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(wall) DO NOTHING
        ''', (revision.wall, revision.event, json.dumps(data['windows']),
              json.dumps(data['exclusions']), revision.is_open,
              1 if revision.recoverable_issuance else 0))
        if not inserted.rowcount:
            raise ServiceError(409, 'WALL_EXISTS', wall=revision.wall)
        return revision

    def get(self, wall: str) -> WallRevision:
        row = self.connection.execute('SELECT * FROM layouts WHERE wall = ?', (wall,)).fetchone()
        if row is None:
            raise ServiceError(404, 'WALL_NOT_FOUND', wall=wall)
        keys = row.keys()
        recoverable = bool(row['recoverable_issuance']) if 'recoverable_issuance' in keys else False
        return WallRevision(row['wall'], row['event'], validate_windows(json.loads(row['windows'])),
                            parse_exclusions(json.loads(row['exclusions'])), bool(row['is_open']),
                            recoverable)

    def mark_closed(self, wall: str):
        updated = self.connection.execute('''
            UPDATE layouts SET is_open = 0 WHERE wall = ? AND is_open = 1
        ''', (wall,))
        if not updated.rowcount:
            raise ServiceError(409, 'WALL_CLOSED', wall=wall)
