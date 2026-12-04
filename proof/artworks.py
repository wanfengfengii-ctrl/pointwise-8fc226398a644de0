from dataclasses import asdict, dataclass

from service import ServiceError, identifier


@dataclass(frozen=True)
class Artwork:
    artwork: str
    title: str

    def to_dict(self):
        return asdict(self)


class ArtworkCatalog:
    def __init__(self, connection):
        self.connection = connection

    def initialize(self):
        self.connection.execute('''
            CREATE TABLE IF NOT EXISTS artworks (
                artwork TEXT PRIMARY KEY,
                title TEXT NOT NULL
            )
        ''')

    def register(self, artwork, title) -> Artwork:
        item = Artwork(identifier(artwork, 'artwork'), identifier(title, 'title'))
        self.connection.execute('''
            INSERT INTO artworks (artwork, title) VALUES (?, ?)
            ON CONFLICT(artwork) DO NOTHING
        ''', (item.artwork, item.title))
        stored = self.get(item.artwork)
        if stored != item:
            raise ServiceError(409, 'ARTWORK_EXISTS', artwork=item.artwork)
        return stored

    def get(self, artwork: str) -> Artwork:
        row = self.connection.execute('SELECT * FROM artworks WHERE artwork = ?', (artwork,)).fetchone()
        if row is None:
            raise ServiceError(404, 'ARTWORK_NOT_FOUND', artwork=artwork)
        return Artwork(row['artwork'], row['title'])
