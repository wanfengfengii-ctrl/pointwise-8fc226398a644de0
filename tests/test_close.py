import unittest
from concurrent.futures import ThreadPoolExecutor

from tests.scenario import Festival, expect_status, permit_id


class CloseTests(unittest.TestCase):
    def setUp(self):
        self.festival = self.enterContext(Festival())

    def test_pending_permit_blocks_book(self):
        done = expect_status(self.festival.issue('A', ['left']), 201)
        receipt = expect_status(self.festival.apply('A', done, 'left'), 200)
        expect_status(self.festival.lookup(done), 200)
        ticket = expect_status(self.festival.issue('B', ['middle', 'right']), 201)
        blocked = expect_status(self.festival.close_wall(), 202)
        self.assertEqual(blocked, {'status': 'pending', 'event': 'festival', 'wall': 'W1',
                                   'pending': [permit_id(ticket)]})
        self.assertTrue(expect_status(self.festival.get('/wall', wall='W1'), 200)['is_open'])
        expect_status(self.festival.give_back('B', ticket), 200)
        book = expect_status(self.festival.close_wall(), 200)
        self.assertEqual([entry['receipt'] for entry in book['entries']], [receipt])
        self.assertFalse(expect_status(self.festival.get('/wall', wall='W1'), 200)['is_open'])
        self.assertEqual(expect_status(self.festival.issue('B', ['middle']), 409)['error'], 'WALL_CLOSED')

    def test_close_rechecks_pending_before_freezing(self):
        first = expect_status(self.festival.issue('A', ['left']), 201)
        receipt = expect_status(self.festival.apply('A', first, 'left'), 200)
        rule = self.festival.relays['A'].arm('GET', '/outcome', 'hold')
        with ThreadPoolExecutor(max_workers=1) as threads:
            closing = threads.submit(self.festival.close_wall)
            try:
                self.assertTrue(rule.arrived.wait(4), 'the initial close check did not reach the relay')
                later = expect_status(self.festival.issue('B', ['right'], artwork='wave'), 201)
            finally:
                rule.release.set()
            result = expect_status(closing.result(timeout=6), 202)
        self.assertEqual(result, {'status': 'pending', 'event': 'festival', 'wall': 'W1',
                                  'pending': [permit_id(later)]})
        self.assertEqual(expect_status(self.festival.lookup(first), 200)['outcome'], receipt)
        expect_status(self.festival.give_back('B', later), 200)
        book = expect_status(self.festival.close_wall(), 200)
        self.assertEqual([entry['receipt'] for entry in book['entries']], [receipt])

    def test_book_reads_original_outcomes(self):
        a = expect_status(self.festival.issue('A', ['left', 'middle']), 201)
        b = expect_status(self.festival.issue('B', ['right'], artwork='wave'), 201)
        receipt = expect_status(self.festival.apply('A', a, 'middle'), 200)
        expect_status(self.festival.give_back('B', b), 200)
        self.assertEqual(expect_status(self.festival.close_wall(event='wrong'), 404)['error'],
                         'WALL_EVENT_NOT_FOUND')
        book = expect_status(self.festival.close_wall(), 200)
        self.assertEqual(book['entries'], [{'artwork': 'swallow', 'revision': 'r1', 'window': 'middle',
                                           'permit_id': permit_id(a), 'receipt': receipt}])
        self.festival.restart_desk()
        self.assertEqual(expect_status(self.festival.get('/read', book_id=book['book_id']), 200), book)
        self.assertEqual(expect_status(self.festival.close_wall(), 200), book)
        self.assertEqual(expect_status(self.festival.get('/read', book_id='missing'), 404)['error'],
                         'BOOK_NOT_FOUND')

    def test_book_order_follows_layout_even_after_another_event(self):
        layout = dict(self.festival.sample['wall'], event='evening', wall='W-order')
        initial = layout['windows']
        layout['windows'] = [initial[1], initial[0], initial[2]]
        expect_status(self.festival.post('/open', layout), 201)
        proof = expect_status(self.festival.approve('W-order', 'swallow', 'r1', 90), 201)
        self.assertEqual(proof['windows'], ['middle', 'left', 'right'])
        key = proof['proof_id']
        right = expect_status(self.festival.issue('A', ['right'], wall='W-order', proof_id=key), 201)
        left = expect_status(self.festival.issue('A', ['left', 'middle'], wall='W-order', proof_id=key), 201)
        receipt_right = expect_status(self.festival.apply('A', right, 'right'), 200)
        receipt_left = expect_status(self.festival.apply('A', left, 'left'), 200)
        self.assertLess(receipt_right['sequence'], receipt_left['sequence'])
        book = expect_status(self.festival.close_wall(event='evening', wall='W-order'), 200)
        self.assertEqual([entry['window'] for entry in book['entries']], ['left', 'right'])
        self.assertEqual([entry['receipt'] for entry in book['entries']], [receipt_left, receipt_right])
        self.festival.initialize_again()
        self.festival.restart_desk()
        next_ticket = expect_status(self.festival.issue('B', ['middle'], artwork='wave'), 201)
        next_receipt = expect_status(self.festival.apply('B', next_ticket, 'middle'), 200)
        next_book = expect_status(self.festival.close_wall(), 200)
        self.assertNotEqual(next_book['book_id'], book['book_id'])
        self.assertEqual([entry['receipt'] for entry in next_book['entries']], [next_receipt])
        self.assertEqual(expect_status(self.festival.get('/read', book_id=book['book_id']), 200), book)
