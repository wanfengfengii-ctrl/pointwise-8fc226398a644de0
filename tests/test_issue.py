import unittest
from concurrent.futures import ThreadPoolExecutor

from tests.scenario import Festival, expect_status, permit_id


class IssueTests(unittest.TestCase):
    def setUp(self):
        self.festival = self.enterContext(Festival())

    def test_single_window_offline_apply(self):
        ticket = expect_status(self.festival.issue('A', ['left']), 201)
        expect_status(self.festival.station('A', '/intake', {'ticket': ticket}), 200)
        self.festival.desk.close()
        receipt = expect_status(self.festival.apply('A', ticket, 'left'), 200)
        self.assertEqual((receipt['permit_id'], receipt['seat'], receipt['window'], receipt['state']),
                         (permit_id(ticket), 'A', 'left', 'applied'))
        self.festival.restart_station('A')
        self.festival.restart_desk()
        self.assertEqual(expect_status(self.festival.apply('A', ticket, 'left'), 200), receipt)
        self.assertEqual(expect_status(self.festival.lookup(ticket), 200),
                         {'permit_id': permit_id(ticket), 'status': 'applied', 'outcome': receipt})
        self.assertEqual(expect_status(self.festival.outcome('A', ticket), 200), {'outcome': receipt})

    def test_wrong_seat_and_outside_window_do_not_spend_ticket(self):
        ticket = expect_status(self.festival.issue('A', ['left']), 201)
        wrong = expect_status(self.festival.apply('B', ticket, 'left'), 403)
        self.assertEqual(wrong['error'], 'WRONG_SEAT')
        unknown = expect_status(self.festival.apply('A', ticket, 'right'), 409)
        self.assertEqual(unknown['error'], 'WINDOW_NOT_AUTHORIZED')
        self.assertEqual(expect_status(self.festival.outcome('A', ticket), 200), {'outcome': None})
        self.assertEqual(expect_status(self.festival.outcome('B', ticket), 200), {'outcome': None})
        tampered = {**ticket, 'permit': {**ticket['permit'], 'windows': ['left', 'middle']}}
        error = expect_status(self.festival.apply('A', tampered, 'middle'), 403)
        self.assertEqual(error['error'], 'INVALID_PERMIT_SIGNATURE')
        expect_status(self.festival.apply('A', ticket, 'left'), 200)

    def test_initialization_replay_preserves_issued_and_station_records(self):
        ticket = expect_status(self.festival.issue('A', ['left']), 201)
        receipt = expect_status(self.festival.apply('A', ticket, 'left'), 200)
        other = expect_status(self.festival.issue('B', ['right']), 201)
        intake = expect_status(self.festival.station('B', '/intake', {'ticket': other}), 200)
        self.festival.initialize_again()
        self.festival.restart_desk()
        self.festival.restart_station('A')
        self.festival.restart_station('B')
        self.assertEqual(expect_status(self.festival.station('B', '/intake', {'ticket': other}), 200), intake)
        self.assertEqual(expect_status(self.festival.lookup(other), 200)['reason'], 'station_pending')
        self.assertEqual(self.festival.issue('B', ['left'])[0], 409)
        self.assertEqual(expect_status(self.festival.outcome('A', ticket), 200)['outcome'], receipt)
        self.assertEqual(expect_status(self.festival.lookup(ticket), 200)['outcome'], receipt)
        return_receipt = expect_status(self.festival.give_back('B', other), 200)
        self.assertEqual(expect_status(self.festival.lookup(other), 200)['outcome'], return_receipt)

    def test_overlap_blocks_second_permit(self):
        a = expect_status(self.festival.issue('A', ['left', 'middle']), 201)
        self.assertEqual(a['permit']['windows'], ['left', 'middle'])
        for choices in (['middle'], ['middle', 'right']):
            with self.subTest(choices=choices):
                status, result = self.festival.issue('B', choices, artwork='wave')
                self.assertNotEqual(status, 201, 'WALL_WINDOW_OVERBOOKED')
                self.assertEqual((status, result), (409, {'error': 'WINDOW_CONFLICT', 'windows': ['middle']}))
        expect_status(self.festival.issue('B', ['right'], artwork='wave'), 201)

    def test_non_preview_window_can_be_first_application(self):
        ticket = expect_status(self.festival.issue('A', ['left', 'middle']), 201)
        self.assertEqual(ticket['permit']['preview'], 'left')
        self.festival.desk.close()
        receipt = expect_status(self.festival.apply('A', ticket, 'middle'), 200)
        self.assertEqual(receipt['window'], 'middle')
        self.festival.restart_station('A')
        self.festival.restart_desk()
        self.assertEqual(expect_status(self.festival.lookup(ticket), 200)['outcome'], receipt)
        self.assertEqual(expect_status(self.festival.apply('A', ticket, 'middle'), 200), receipt)
        self.assertEqual(expect_status(self.festival.apply('A', ticket, 'left'), 409)['error'],
                         'PERMIT_ALREADY_APPLIED')
        expect_status(self.festival.issue('B', ['left']), 201)
        self.assertEqual(self.festival.issue('B', ['middle'])[0], 409)

    def test_concurrent_conflicting_issues_do_not_both_commit(self):
        with ThreadPoolExecutor(max_workers=2) as threads:
            first = threads.submit(self.festival.issue, 'A', ['left', 'middle'])
            second = threads.submit(self.festival.issue, 'B', ['middle'], artwork='wave')
            replies = [first.result(), second.result()]
        self.assertEqual(sorted(status for status, _ in replies), [201, 409])
        self.assertEqual(next(result for status, result in replies if status == 409),
                         {'error': 'WINDOW_CONFLICT', 'windows': ['middle']})
        expect_status(self.festival.issue('B', ['right']), 201)
