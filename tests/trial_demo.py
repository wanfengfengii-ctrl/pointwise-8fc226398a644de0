"""End-to-end demonstration of the trial-wall issuance recovery.

This drives the real HTTP services through the recovery fixture: it issues
permits whose durable evidence lives at the posting stations, swaps the
issuing desk back to its pre-issuance backup while the stations keep their
databases, runs a recovery that restores the established permits, shows the
conflict rulings on protected windows, and finally closes the wall into a
window-ordered book.
"""
import json

from issuance_recovery_fixture import RecoveryFestival
from tests.scenario import expect_status, permit_id, request


def _line(label, value):
    print(f'{label}: {json.dumps(value, ensure_ascii=False)}')


def run():
    with RecoveryFestival(seed=False) as festival:
        festival.load_trial()
        image = festival.save_image()

        # A is unreachable, yet reachable B keeps the durable evidence for P.
        festival.relays['A'].set_available(False)
        p = expect_status(festival.trial_issue('P', 'A', 'left'), 201)
        festival.relays['A'].set_available(True)
        p_id = permit_id(p)
        _line('issued P (evidence carried despite A outage)', {'request_id': 'P', 'permit_id': p_id})

        # Q's first evidence reply is lost, but the issuance is already durable.
        rule = festival.relays['B'].arm('POST', '/issuance-evidence', 'drop_reply')
        q = expect_status(festival.trial_issue('Q', 'B', 'right', artwork='wave'), 201)
        rule.forwarded.wait(4)
        q_id = permit_id(q)
        _line('issued Q (lost reply, durable evidence)', {'request_id': 'Q', 'permit_id': q_id})

        # Swap the desk back to the pre-issuance backup; stations are untouched.
        festival.restore_image(image)
        _line('desk restored to backup; desk lookups are gone',
              {'P': festival.lookup(p)[0], 'Q': festival.lookup(q)[0]})

        # Start recovery while A is unreachable: the run stays pending.
        festival.relays['A'].set_available(False)
        pending = expect_status(festival.recover('R'), 202)
        _line('recovery started while A is down', pending)
        # A can still post offline using the real station port.
        receipt_p = expect_status(request(
            festival.stations['A'].port, 'POST', '/apply',
            {'ticket': p, 'window': 'left'}), 200)
        _line('offline application at A still works',
              {'permit_id': p_id, 'receipt_id': receipt_p['receipt_id']})

        # Reconnect and resume with the same recovery id: both permits return.
        festival.relays['A'].set_available(True)
        completed = expect_status(festival.recover('R'), 200)
        _line('recovery completed', {'recovery_id': completed['recovery_id'],
                                     'restored_permits': completed['restored_permits']})

        # Original request ids reclaim byte-identical tickets.
        reclaimed_p = expect_status(festival.trial_issue('P', 'A', 'left'), 200)
        reclaimed_q = expect_status(festival.trial_issue('Q', 'B', 'right', artwork='wave'), 200)
        _line('reclaimed tickets identical to the originals',
              {'P': reclaimed_p == p, 'Q': reclaimed_q == q})

        # Protected windows reject new applications; the free middle window issues.
        left = festival.trial_issue('NEW-LEFT', 'A', 'left')
        right = festival.trial_issue('NEW-RIGHT', 'B', 'right', artwork='wave')
        middle = expect_status(festival.trial_issue('NEW-MID', 'B', 'middle'), 201)
        _line('conflict rulings',
              {'left': left[1], 'right': right[1], 'middle_issued': permit_id(middle)})
        expect_status(festival.give_back('B', middle), 200)
        expect_status(festival.lookup(middle), 200)

        # Q is applied at B and reconciled through the original entry points.
        receipt_q = expect_status(festival.apply('B', q, 'right'), 200)
        expect_status(festival.lookup(p), 200)
        expect_status(festival.lookup(q), 200)

        book = expect_status(festival.close_wall(), 200)
        _line('closed wall book (window order)',
              [{'window': entry['window'], 'artwork': entry['artwork'],
                'permit_id': entry['permit_id'], 'receipt_id': entry['receipt']['receipt_id']}
               for entry in book['entries']])
        assert [entry['window'] for entry in book['entries']] == ['left', 'right']
        assert sorted(completed['restored_permits']) == sorted([p_id, q_id])
        print('TRIAL_RECOVERY_DEMO OK')


if __name__ == '__main__':
    run()
