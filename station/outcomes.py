from service import new_id
from station.intake import ReceivedPermit
from station.receipts import ApplyReceipt, Outcome, ReturnReceipt


class OutcomeStore:
    def __init__(self, connection):
        self.connection = connection

    def initialize(self):
        self.connection.execute('''
            CREATE TABLE IF NOT EXISTS station_outcomes (
                sequence INTEGER PRIMARY KEY,
                permit_id TEXT NOT NULL UNIQUE REFERENCES station_intake(permit_id),
                state TEXT NOT NULL CHECK (state IN ('applied', 'returned')),
                window TEXT,
                receipt_id TEXT NOT NULL UNIQUE,
                CHECK ((state = 'applied' AND window IS NOT NULL)
                    OR (state = 'returned' AND window IS NULL))
            )
        ''')

    def get(self, permit_id: str) -> Outcome | None:
        row = self.connection.execute('''
            SELECT o.sequence, o.state, o.window, o.receipt_id, i.seat
            FROM station_outcomes AS o JOIN station_intake AS i USING (permit_id)
            WHERE o.permit_id = ?
        ''', (permit_id,)).fetchone()
        if row is None:
            return None
        if row['state'] == 'applied':
            return ApplyReceipt(permit_id, row['seat'], row['window'], row['receipt_id'], row['sequence'])
        return ReturnReceipt(permit_id, row['seat'], row['receipt_id'], row['sequence'])

    def record_first(self, received: ReceivedPermit, window: str | None) -> Outcome:
        permit = received.permit
        state = 'returned' if window is None else 'applied'
        receipt_id = new_id('return' if window is None else 'receipt')
        inserted = self.connection.execute('''
            INSERT INTO station_outcomes (permit_id, state, window, receipt_id) VALUES (?, ?, ?, ?)
        ''', (permit.permit_id, state, window, receipt_id))
        if window is None:
            return ReturnReceipt(permit.permit_id, permit.seat, receipt_id, inserted.lastrowid)
        return ApplyReceipt(permit.permit_id, permit.seat, window, receipt_id, inserted.lastrowid)
