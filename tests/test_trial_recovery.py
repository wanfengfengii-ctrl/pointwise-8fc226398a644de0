import json
import unittest

from issuance_recovery_fixture import RecoveryFestival
from tests.scenario import expect_status, permit_id, request


class TrialRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.festival = self.enterContext(RecoveryFestival(seed=False))
        self.festival.load_trial()
        self.image = self.festival.save_image()

    def post_recover(self, recovery_id):
        return self.festival.recover(recovery_id)

    def get_recovery(self, recovery_id):
        return self.festival.get('/recover-issuance', recovery_id=recovery_id)

    def station_evidence(self, seat, wall='W1'):
        status, body = request(self.festival.stations[seat].port, 'GET', '/issuance-evidence',
                               wall=wall)
        return expect_status((status, body), 200)['evidence']

    def direct_apply(self, seat, ticket, window):
        return request(self.festival.stations[seat].port, 'POST', '/apply',
                       {'ticket': ticket, 'window': window})

    def test_two_station_evidence_permits_survive_disk_swap(self):
        festival = self.festival
        # A is unreachable, but reachable B can still carry the durable evidence,
        # so the issuance succeeds and the permit can later be applied at A offline.
        festival.relays['A'].set_available(False)
        p = expect_status(festival.trial_issue('P', 'A', 'left'), 201)
        self.assertEqual([item['request_id'] for item in self.station_evidence('B')], ['P'])
        festival.relays['A'].set_available(True)
        # Replaying the same established request returns the identical ticket.
        self.assertEqual(expect_status(festival.trial_issue('P', 'A', 'left'), 200), p)
        p_id = permit_id(p)

        # B's evidence reply is lost, but B did establish the evidence and A
        # confirms it, so the issuance stands even though the first reply vanished.
        rule_b = festival.relays['B'].arm('POST', '/issuance-evidence', 'drop_reply')
        q = expect_status(festival.trial_issue('Q', 'B', 'right', artwork='wave'), 201)
        self.assertTrue(rule_b.forwarded.wait(4))
        self.assertEqual([item['request_id'] for item in self.station_evidence('B')], ['P', 'Q'])
        self.assertEqual(expect_status(festival.trial_issue('Q', 'B', 'right', artwork='wave'), 200), q)
        q_id = permit_id(q)

        # Change parameters on a bound request id: rejected without changing the ticket.
        mismatch = expect_status(festival.trial_issue('Q', 'A', 'right', artwork='wave'), 409)
        self.assertEqual(mismatch['error'], 'REQUEST_PARAMETER_MISMATCH')
        self.assertEqual(expect_status(festival.trial_issue('Q', 'B', 'right', artwork='wave'), 200), q)

        # Swap the desk back to the pre-issuance backup; stations keep their databases.
        festival.restore_image(self.image)
        self.assertEqual(festival.lookup(p)[0], 404)
        self.assertEqual(festival.lookup(q)[0], 404)

        # Only B is reachable when recovery starts: the run stays pending and
        # new issuance / closing are gated, while A can still apply offline.
        festival.relays['A'].set_available(False)
        pending = expect_status(self.post_recover('R'), 202)
        self.assertEqual(pending, {'wall': 'W1', 'recovery_id': 'R', 'status': 'pending'})
        self.assertEqual(expect_status(self.get_recovery('R'), 200)['status'], 'pending')
        self.assertEqual(festival.trial_issue('M', 'B', 'middle')[0], 202)
        self.assertEqual(festival.close_wall()[0], 202)
        # The real station port stays reachable for offline posting even though
        # its relay (the desk's path) is unavailable.
        receipt_p = expect_status(self.direct_apply('A', p, 'left'), 200)
        self.assertEqual(receipt_p['permit_id'], p_id)

        # Reconnect A and resume with the same recovery id: both permits come back.
        festival.relays['A'].set_available(True)
        completed = expect_status(self.post_recover('R'), 200)
        self.assertEqual(completed['wall'], 'W1')
        self.assertEqual(completed['recovery_id'], 'R')
        self.assertEqual(completed['status'], 'completed')
        self.assertEqual(sorted(completed['restored_permits']), sorted([p_id, q_id]))
        self.assertEqual(expect_status(self.get_recovery('R'), 200), completed)

        # Reclaiming with the original request ids yields byte-identical tickets.
        self.assertEqual(expect_status(festival.trial_issue('P', 'A', 'left'), 200), p)
        self.assertEqual(expect_status(festival.trial_issue('Q', 'B', 'right', artwork='wave'), 200), q)

        # Occupied windows reject new applications; the free middle window still issues.
        left_conflict = expect_status(festival.trial_issue('L', 'A', 'left'), 409)
        self.assertEqual(left_conflict, {'error': 'WINDOW_CONFLICT', 'windows': ['left']})
        right_conflict = expect_status(
            festival.trial_issue('RR', 'B', 'right', artwork='wave'), 409)
        self.assertEqual(right_conflict, {'error': 'WINDOW_CONFLICT', 'windows': ['right']})
        middle = expect_status(festival.trial_issue('M', 'B', 'middle'), 201)
        middle_return = expect_status(festival.give_back('B', middle), 200)
        expect_status(festival.lookup(middle), 200)
        self.assertEqual(middle_return['state'], 'returned')

        # Q can now be applied at B and reconciled through the original entry points.
        receipt_q = expect_status(festival.apply('B', q, 'right'), 200)
        self.assertEqual(expect_status(festival.lookup(p), 200)['outcome'], receipt_p)
        self.assertEqual(expect_status(festival.lookup(q), 200)['outcome'], receipt_q)

        # Replaying the completed recovery id returns the same fixed verdict.
        self.assertEqual(expect_status(self.post_recover('R'), 200), completed)

        book = expect_status(festival.close_wall(), 200)
        self.assertEqual([(entry['window'], entry['artwork'], entry['permit_id']) for entry in book['entries']],
                         [('left', 'swallow', p_id), ('right', 'wave', q_id)])
        self.assertEqual([entry['receipt'] for entry in book['entries']], [receipt_p, receipt_q])

        # Restart every service: the book and the receipts all replay.
        festival.restart_desk()
        festival.restart_station('A')
        festival.restart_station('B')
        self.assertEqual(expect_status(festival.get('/read', book_id=book['book_id']), 200), book)
        self.assertEqual(expect_status(festival.apply('A', p, 'left'), 200), receipt_p)
        self.assertEqual(expect_status(festival.apply('B', q, 'right'), 200), receipt_q)

    def test_deferred_never_established_request_does_not_occupy_window(self):
        festival = self.festival
        # Hold the evidence request in flight at B and make A unreachable, so no
        # station ever establishes the middle-window issuance.
        rule_middle = festival.relays['B'].arm('POST', '/issuance-evidence', 'defer')
        festival.relays['A'].set_available(False)
        unverified = festival.trial_issue('HOLD', 'A', 'middle')
        self.assertEqual((unverified[0], unverified[1]['error']), (202, 'ISSUANCE_UNVERIFIED'))
        self.assertTrue(rule_middle.arrived.wait(4))
        self.assertFalse(rule_middle.forwarded.is_set())
        # The desk could not confirm evidence anywhere: the uncertain window stays
        # protected, so another application for it gets a definitive conflict.
        other = festival.trial_issue('OTHER', 'B', 'middle')
        self.assertEqual((other[0], other[1]['error']), (409, 'WINDOW_CONFLICT'))
        # Keep the held request for the late replay after the disk swap.
        held_rule = rule_middle

        # A confirmed issuance with a lost reply still creates durable evidence.
        # The first evidence call goes to the designated seat A; its reply is
        # dropped, but B still confirms the same durable evidence afterwards.
        festival.relays['A'].set_available(True)
        rule_drop = festival.relays['A'].arm('POST', '/issuance-evidence', 'drop_reply')
        lost = expect_status(festival.trial_issue('LOST', 'A', 'left'), 201)
        self.assertTrue(rule_drop.forwarded.wait(4))
        self.assertEqual(expect_status(festival.trial_issue('LOST', 'A', 'left'), 200), lost)
        lost_id = permit_id(lost)

        # A known-conflict-free window on another artwork is still servable via B.
        safe = expect_status(festival.trial_issue('SAFE', 'B', 'right', artwork='wave'), 201)
        self.assertIn(permit_id(safe), [item['permit_id'] for item in self.station_evidence('B')])

        # Stop the old desk, restore the backup. Start recovery while A is
        # unreachable so the run stays pending and the fence is installed at B only.
        festival.restore_image(self.image)
        festival.relays['A'].set_available(False)
        pending = expect_status(self.post_recover('R2'), 202)
        self.assertEqual(pending['status'], 'pending')
        # Delivering the stale request to B now hits its recovery fence.
        late_status, late_data = festival.relays['B'].replay(held_rule)
        late_body = json.loads(late_data)
        self.assertEqual((late_status, late_body['error']), (409, 'RECOVERY_FENCE_CLOSED'))

        # Reconnect A and resume the same recovery id to completion.
        festival.relays['A'].set_available(True)
        completed = expect_status(self.post_recover('R2'), 200)
        self.assertEqual(sorted(completed['restored_permits']),
                         sorted([permit_id(safe), lost_id]))
        # The same request id reclaims the same ticket; the held request is absent.
        self.assertEqual(expect_status(festival.trial_issue('LOST', 'A', 'left'), 200), lost)
        # The never-established old request occupies nothing: a fresh qualified
        # application can take the middle window after recovery.
        middle = expect_status(festival.trial_issue('NEW-MID', 'A', 'middle'), 201)
        self.assertEqual(middle['permit']['windows'], ['middle'])
        # HOLD never produced an effective ticket and is absent from both stations
        # and from the restored verdict.
        all_evidence = self.station_evidence('A') + self.station_evidence('B')
        self.assertFalse(any(item['request_id'] == 'HOLD' for item in all_evidence))
        self.assertNotIn(permit_id(middle), completed['restored_permits'])

    def test_recovery_eligibility_and_validation(self):
        festival = self.festival
        # Invalid inputs and unknown references.
        self.assertEqual(festival.post('/recover-issuance', {'wall': 'W1'})[0], 400)
        self.assertEqual(festival.post('/recover-issuance',
                                       {'wall': 'W-missing', 'recovery_id': 'R'})[0], 404)
        self.assertEqual(self.get_recovery('missing')[0], 404)
        # Trial issuance requires exactly one window and a request id.
        x_ticket = expect_status(festival.trial_issue('X', 'A', 'left'), 201)
        self.assertEqual(festival.post('/issue', {'wall': 'W1', 'artwork': 'swallow', 'revision': 'r1',
                                                   'proof_id': festival.proofs['swallow']['proof_id'],
                                                   'seat': 'A', 'windows': ['left', 'middle'],
                                                   'request_id': 'TWO'})[0], 400)
        self.assertEqual(festival.post('/issue', {'wall': 'W1', 'artwork': 'swallow', 'revision': 'r1',
                                                   'proof_id': festival.proofs['swallow']['proof_id'],
                                                   'seat': 'A', 'windows': ['left']})[0], 400)
        # A second recovery id for the same wall conflicts once one is accepted.
        expect_status(self.post_recover('RA'), 200)
        self.assertEqual(expect_status(self.post_recover('RB'), 409)['error'],
                         'RECOVERY_ALREADY_STARTED')
        self.assertEqual(expect_status(self.post_recover('RA'), 200)['status'], 'completed')

        # Recovery cannot be requested for a closed wall once it is settled and closed.
        expect_status(festival.apply('A', x_ticket, 'left'), 200)
        expect_status(festival.lookup(x_ticket), 200)
        ticket = expect_status(festival.trial_issue('C', 'B', 'right', artwork='wave'), 201)
        expect_status(festival.give_back('B', ticket), 200)
        expect_status(festival.lookup(ticket), 200)
        book = expect_status(festival.close_wall(), 200)
        self.assertEqual(festival.post('/recover-issuance',
                                       {'wall': 'W1', 'recovery_id': 'RC'})[0], 409)
        self.assertEqual(festival.get('/read', book_id=book['book_id'])[0], 200)

    def test_ordinary_wall_rejects_recovery_and_request_id(self):
        with RecoveryFestival() as ordinary:
            self.assertEqual(ordinary.post('/recover-issuance',
                                           {'wall': 'W1', 'recovery_id': 'R'})[0], 409)
            bad = ordinary.post('/issue', {'wall': 'W1', 'artwork': 'swallow', 'revision': 'r1',
                                           'proof_id': ordinary.proofs['swallow']['proof_id'],
                                           'seat': 'A', 'windows': ['left'], 'request_id': 'P'})
            self.assertEqual(bad[0], 400)
            ticket = expect_status(ordinary.issue('A', ['left']), 201)
            self.assertNotIn('request_id', ticket['permit'])

    def test_recovery_with_no_evidence_completes_and_keeps_windows_free(self):
        festival = self.festival
        completed = expect_status(self.post_recover('REMPTY'), 200)
        self.assertEqual(completed['restored_permits'], [])
        # GET is read-only and does not change the verdict.
        self.assertEqual(expect_status(self.get_recovery('REMPTY'), 200), completed)
        ticket = expect_status(festival.trial_issue('AFTER', 'A', 'left'), 201)
        self.assertEqual(ticket['permit']['windows'], ['left'])

    def test_tampered_evidence_is_rejected_during_recovery(self):
        import sqlite3
        festival = self.festival
        expect_status(festival.trial_issue('P', 'A', 'left'), 201)
        # The desk fans the evidence out to every reachable seat; corrupt all copies.
        for seat in ('A', 'B'):
            connection = sqlite3.connect(festival.station_path(seat))
            try:
                rows = connection.execute(
                    'SELECT rowid, ticket FROM station_issuance_evidence').fetchall()
                for rowid, raw in rows:
                    ticket = json.loads(raw)
                    ticket['signature'] = '00' * 32
                    connection.execute(
                        'UPDATE station_issuance_evidence SET ticket = ? WHERE rowid = ?',
                        (json.dumps(ticket, sort_keys=True, separators=(',', ':')), rowid))
                connection.commit()
            finally:
                connection.close()
        festival.restore_image(self.image)
        status, body = self.post_recover('RBAD')
        self.assertEqual((status, body['error']), (409, 'RECOVERY_EVIDENCE_INVALID'))


if __name__ == '__main__':
    unittest.main()
