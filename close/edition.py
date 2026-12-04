import json
from dataclasses import dataclass

from issue.permits import PermitRecord
from service import new_id
from station.receipts import ApplyReceipt, decode_outcome, encode_outcome
from wall.layouts import WallRevision
from wall.windows import window_order


@dataclass(frozen=True)
class BookEntry:
    artwork: str
    revision: str
    receipt: ApplyReceipt

    def to_dict(self):
        return {'artwork': self.artwork, 'revision': self.revision,
                'window': self.receipt.window, 'permit_id': self.receipt.permit_id,
                'receipt': encode_outcome(self.receipt)}


@dataclass(frozen=True)
class WallBook:
    book_id: str
    event: str
    wall: str
    entries: tuple[BookEntry, ...]

    def to_dict(self):
        return {'status': 'closed', 'book_id': self.book_id, 'event': self.event, 'wall': self.wall,
                'entries': [entry.to_dict() for entry in self.entries]}


def build_entries(layout: WallRevision, records: tuple[PermitRecord, ...]) -> tuple[BookEntry, ...]:
    order = window_order(layout.windows)
    entries = [BookEntry(record.permit.artwork, record.permit.revision, record.outcome)
               for record in records if isinstance(record.outcome, ApplyReceipt)]
    entries.sort(key=lambda entry: order[entry.receipt.window])
    return tuple(entries)


class BookStore:
    def __init__(self, connection):
        self.connection = connection

    def initialize(self):
        self.connection.execute('''
            CREATE TABLE IF NOT EXISTS wall_books (
                book_id TEXT PRIMARY KEY,
                event TEXT NOT NULL,
                wall TEXT NOT NULL REFERENCES layouts(wall),
                entries TEXT NOT NULL,
                UNIQUE (event, wall)
            )
        ''')

    def freeze(self, event: str, wall: str, entries: tuple[BookEntry, ...]) -> WallBook:
        book = WallBook(new_id('book'), event, wall, entries)
        self.connection.execute('''
            INSERT INTO wall_books (book_id, event, wall, entries) VALUES (?, ?, ?, ?)
        ''', (book.book_id, event, wall, json.dumps(book.to_dict()['entries'])))
        return book

    def find_for_event(self, event: str, wall: str) -> WallBook | None:
        row = self.connection.execute('''
            SELECT * FROM wall_books WHERE event = ? AND wall = ?
        ''', (event, wall)).fetchone()
        return self._read(row) if row is not None else None

    def get(self, book_id: str) -> WallBook | None:
        row = self.connection.execute('SELECT * FROM wall_books WHERE book_id = ?', (book_id,)).fetchone()
        return self._read(row) if row is not None else None

    @staticmethod
    def _read(row) -> WallBook:
        entries = []
        for item in json.loads(row['entries']):
            receipt = decode_outcome(item['receipt'])
            if not isinstance(receipt, ApplyReceipt):
                raise ValueError('frozen book contains a non-application receipt')
            entries.append(BookEntry(item['artwork'], item['revision'], receipt))
        return WallBook(row['book_id'], row['event'], row['wall'], tuple(entries))
