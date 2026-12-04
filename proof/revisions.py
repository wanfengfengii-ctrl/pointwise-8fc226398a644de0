import json
from dataclasses import dataclass

from proof.artworks import ArtworkCatalog
from service import ServiceError, identifier
from wall.grid import Cell, parse_cells


@dataclass(frozen=True)
class ArtworkRevision:
    artwork: str
    revision: str
    required_cells: frozenset[Cell]

    def to_dict(self):
        return {'artwork': self.artwork, 'revision': self.revision,
                'required_cells': [list(cell) for cell in sorted(self.required_cells)]}


class RevisionStore:
    def __init__(self, connection, catalog: ArtworkCatalog):
        self.connection = connection
        self.catalog = catalog

    def initialize(self):
        self.connection.execute('''
            CREATE TABLE IF NOT EXISTS revisions (
                artwork TEXT NOT NULL REFERENCES artworks(artwork),
                revision TEXT NOT NULL,
                required_cells TEXT NOT NULL,
                PRIMARY KEY (artwork, revision)
            )
        ''')

    def register(self, artwork, revision, required_cells) -> ArtworkRevision:
        item = ArtworkRevision(identifier(artwork, 'artwork'), identifier(revision, 'revision'),
                               parse_cells(required_cells))
        self.catalog.get(item.artwork)
        self.connection.execute('''
            INSERT INTO revisions (artwork, revision, required_cells) VALUES (?, ?, ?)
            ON CONFLICT(artwork, revision) DO NOTHING
        ''', (item.artwork, item.revision, json.dumps(item.to_dict()['required_cells'])))
        stored = self.get(item.artwork, item.revision)
        if stored != item:
            raise ServiceError(409, 'REVISION_EXISTS', artwork=item.artwork, revision=item.revision)
        return stored

    def get(self, artwork: str, revision: str) -> ArtworkRevision:
        row = self.connection.execute('''
            SELECT required_cells FROM revisions WHERE artwork = ? AND revision = ?
        ''', (artwork, revision)).fetchone()
        if row is None:
            raise ServiceError(404, 'REVISION_NOT_FOUND', artwork=artwork, revision=revision)
        return ArtworkRevision(artwork, revision, parse_cells(json.loads(row['required_cells'])))
