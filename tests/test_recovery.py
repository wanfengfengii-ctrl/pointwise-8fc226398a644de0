import unittest
from concurrent.futures import ThreadPoolExecutor
from http.client import RemoteDisconnected

from issue.permits import Permit
from issue.reconcile import check_station_outcome
from tests.scenario import Festival, expect_status, permit_id


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.festival = self.enterContext(Festival())

    def issue_a(self):
        return expect_status(self.festival.issue('A', ['left', 'middle']), 201)

    def assert_uncertain_windows(self):
        for window in ('left', 'middle'):
            conflict = expect_status(self.festival.issue('B', [window], artwork='wave'), 409)
            self.assertEqual(conflict, {'error': 'WINDOW_CONFLICT', 'windows': [window]})
        return expect_status(self.festival.issue('B', ['right'], artwork='wave'), 201)

    def test_lost_apply_reply_frees_only_unused_window(self):
        ticket = self.issue_a()
        self.festival.relays['A'].arm('POST', '/apply', 'drop_reply')
        with self.assertRaises(RemoteDisconnected):
            self.festival.apply('A', ticket, 'left')
        original = expect_status(self.festival.outcome('A', ticket), 200)['outcome']
        self.assertEqual((original['permit_id'], original['window']), (permit_id(ticket), 'left'))
        right = self.assert_uncertain_windows()
        self.festival.relays['A'].arm('GET', '/outcome', 'cut')
        pending = expect_status(self.festival.lookup(ticket), 200)
        self.assertEqual((pending['status'], pending['reason'], pending['outcome']),
                         ('pending', 'station_unreachable', None))
        for window in ('left', 'middle'):
            self.assertEqual(self.festival.issue('B', [window], artwork='wave')[0], 409)
        self.assertEqual(expect_status(self.festival.lookup(ticket), 200)['outcome'], original)
        self.assertEqual(self.festival.issue('B', ['left'], artwork='wave')[0], 409)
        middle = expect_status(self.festival.issue('B', ['middle'], artwork='wave'), 201)
        for unused in (right, middle):
            expect_status(self.festival.give_back('B', unused), 200)
        self.festival.restart_station('A')
        self.festival.restart_desk()
        self.assertEqual(expect_status(self.festival.apply('A', ticket, 'left'), 200), original)
        self.assertEqual(expect_status(self.festival.apply('A', ticket, 'middle'), 409)['error'],
                         'PERMIT_ALREADY_APPLIED')
        book = expect_status(self.festival.close_wall(), 200)
        self.assertEqual(book['entries'], [{'artwork': 'swallow', 'revision': 'r1', 'window': 'left',
                                           'permit_id': permit_id(ticket), 'receipt': original}])

    def test_request_held_before_commit_keeps_full_choice(self):
        ticket = self.issue_a()
        rule = self.festival.relays['A'].arm('POST', '/apply', 'hold')
        with ThreadPoolExecutor(max_workers=1) as threads:
            delayed = threads.submit(self.festival.apply, 'A', ticket, 'middle')
            try:
                self.assertTrue(rule.arrived.wait(4), 'apply request did not reach the relay')
                self.assertEqual(expect_status(self.festival.outcome('A', ticket), 200), {'outcome': None})
                pending = expect_status(self.festival.lookup(ticket), 200)
                self.assertEqual((pending['status'], pending['reason']), ('pending', 'station_pending'))
                self.assert_uncertain_windows()
            finally:
                rule.release.set()
            receipt = expect_status(delayed.result(timeout=6), 200)
        self.assertEqual(receipt['window'], 'middle')
        self.assertEqual(self.festival.issue('B', ['left'])[0], 409)
        self.assertEqual(expect_status(self.festival.lookup(ticket), 200)['outcome'], receipt)
        expect_status(self.festival.issue('B', ['left']), 201)
        self.assertEqual(self.festival.issue('B', ['middle'])[0], 409)

    def test_return_beats_delayed_apply(self):
        ticket = self.issue_a()
        rule = self.festival.relays['A'].arm('POST', '/apply', 'hold')
        with ThreadPoolExecutor(max_workers=1) as threads:
            delayed = threads.submit(self.festival.apply, 'A', ticket, 'middle')
            try:
                self.assertTrue(rule.arrived.wait(4), 'apply request did not reach the relay')
                returned = expect_status(self.festival.give_back('A', ticket), 200)
                self.assertEqual(returned['state'], 'returned')
                self.assertEqual(self.festival.issue('B', ['middle'])[0], 409)
                self.assertEqual(expect_status(self.festival.lookup(ticket), 200)['outcome'], returned)
                expect_status(self.festival.issue('B', ['left', 'middle'], artwork='wave'), 201)
            finally:
                rule.release.set()
            rejection = expect_status(delayed.result(timeout=6), 409)
        self.assertEqual(rejection['error'], 'PERMIT_RETURNED')
        self.festival.restart_station('A')
        self.assertEqual(expect_status(self.festival.give_back('A', ticket), 200), returned)
        self.assertEqual(expect_status(self.festival.outcome('A', ticket), 200)['outcome'], returned)
        self.assertEqual(expect_status(self.festival.lookup(ticket), 200)['outcome'], returned)

    def test_apply_first_wins_over_delayed_return(self):
        ticket = self.issue_a()
        rule = self.festival.relays['A'].arm('POST', '/return', 'hold')
        with ThreadPoolExecutor(max_workers=1) as threads:
            delayed = threads.submit(self.festival.give_back, 'A', ticket)
            try:
                self.assertTrue(rule.arrived.wait(4), 'return request did not reach the relay')
                receipt = expect_status(self.festival.apply('A', ticket, 'middle'), 200)
                self.assertEqual(expect_status(self.festival.lookup(ticket), 200)['outcome'], receipt)
                expect_status(self.festival.issue('B', ['left']), 201)
                self.assertEqual(self.festival.issue('B', ['middle'])[0], 409)
            finally:
                rule.release.set()
            self.assertEqual(expect_status(delayed.result(timeout=6), 200), receipt)
        self.assertEqual(expect_status(self.festival.outcome('A', ticket), 200)['outcome'], receipt)

    def test_reconciliation_requires_matching_authorized_receipt(self):
        ticket = self.issue_a()
        permit = Permit.from_dict(ticket['permit'])
        receipt = expect_status(self.festival.apply('A', ticket, 'middle'), 200)
        for changed in ({'permit_id': 'other'}, {'seat': 'B'}, {'window': 'right'}, {'receipt_id': ''}):
            with self.subTest(changed=changed):
                result = check_station_outcome(permit, {'outcome': {**receipt, **changed}})
                self.assertIsNone(result.outcome)
                self.assertEqual(result.reason, 'unverified_outcome')
        self.assertEqual(expect_status(self.festival.lookup(ticket), 200)['outcome'], receipt)
        self.assertEqual(self.festival.get('/lookup', permit_id='missing')[0], 404)
