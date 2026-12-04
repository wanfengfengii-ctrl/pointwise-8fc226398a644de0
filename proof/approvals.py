import json
from dataclasses import dataclass

from proof.fit import find_fitting_windows
from proof.orientation import parse_orientation
from proof.revisions import RevisionStore
from service import ServiceError, identifier, new_id
from wall.layouts import LayoutStore


@dataclass(frozen=True)
class ProofResult:
    proof_id: str
    wall: str
    artwork: str
    revision: str
    orientation: int
    windows: tuple[str, ...]

    def to_dict(self):
        return {'proof_id': self.proof_id, 'wall': self.wall, 'artwork': self.artwork,
                'revision': self.revision, 'orientation': self.orientation, 'windows': list(self.windows)}


class ProofService:
    def __init__(self, connection, layouts: LayoutStore, revisions: RevisionStore):
        self.connection = connection
        self.layouts = layouts
        self.revisions = revisions

    def initialize(self):
        self.connection.execute('''
            CREATE TABLE IF NOT EXISTS proofs (
                proof_id TEXT PRIMARY KEY,
                wall TEXT NOT NULL REFERENCES layouts(wall),
                artwork TEXT NOT NULL,
                revision TEXT NOT NULL,
                orientation INTEGER NOT NULL,
                windows TEXT NOT NULL,
                FOREIGN KEY (artwork, revision) REFERENCES revisions(artwork, revision)
            )
        ''')

    def approve(self, wall, artwork, revision, orientation) -> ProofResult:
        layout = self.layouts.get(identifier(wall, 'wall'))
        paper = self.revisions.get(identifier(artwork, 'artwork'), identifier(revision, 'revision'))
        direction = parse_orientation(orientation)
        fitting = find_fitting_windows(layout, paper, direction)
        proof = ProofResult(new_id('proof'), wall, artwork, revision, direction, fitting)
        self.connection.execute('''
            INSERT INTO proofs (proof_id, wall, artwork, revision, orientation, windows)
            VALUES (?, ?, ?, ?, ?, ?)
        ''', (proof.proof_id, wall, artwork, revision, direction, json.dumps(fitting)))
        return proof

    def get(self, proof_id: str) -> ProofResult:
        row = self.connection.execute('SELECT * FROM proofs WHERE proof_id = ?', (proof_id,)).fetchone()
        if row is None:
            raise ServiceError(404, 'PROOF_NOT_FOUND', proof_id=proof_id)
        return ProofResult(row['proof_id'], row['wall'], row['artwork'], row['revision'],
                           row['orientation'], tuple(json.loads(row['windows'])))
