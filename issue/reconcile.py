from dataclasses import dataclass

from issue.permits import Permit
from station.receipts import ApplyReceipt, Outcome, decode_outcome, encode_outcome


@dataclass(frozen=True)
class Reconciliation:
    permit_id: str
    outcome: Outcome | None
    reason: str | None = None

    def to_dict(self):
        if self.outcome is None:
            return {'permit_id': self.permit_id, 'status': 'pending',
                    'reason': self.reason, 'outcome': None}
        encoded = encode_outcome(self.outcome)
        return {'permit_id': self.permit_id, 'status': encoded['state'], 'outcome': encoded}


def check_station_outcome(permit: Permit, response) -> Reconciliation:
    if response is None:
        return Reconciliation(permit.permit_id, None, 'station_unreachable')
    if not isinstance(response, dict) or 'outcome' not in response:
        return Reconciliation(permit.permit_id, None, 'unverified_outcome')
    if response['outcome'] is None:
        return Reconciliation(permit.permit_id, None, 'station_pending')
    try:
        outcome = decode_outcome(response['outcome'])
    except ValueError:
        return Reconciliation(permit.permit_id, None, 'unverified_outcome')
    if (outcome.permit_id != permit.permit_id or outcome.seat != permit.seat
            or isinstance(outcome, ApplyReceipt) and outcome.window not in permit.windows):
        return Reconciliation(permit.permit_id, None, 'unverified_outcome')
    return Reconciliation(permit.permit_id, outcome)
