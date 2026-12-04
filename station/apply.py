from service import ServiceError, identifier, write_transaction
from station.intake import IntakeStore
from station.outcomes import OutcomeStore
from station.receipts import ApplyReceipt, ReturnReceipt


def apply_permit(connection, seat: str, key: bytes, ticket, window) -> ApplyReceipt:
    window = identifier(window, 'window')
    with write_transaction(connection):
        received = IntakeStore(connection, seat, key).accept(ticket)
        permit = received.permit
        if window not in permit.windows:
            raise ServiceError(409, 'WINDOW_NOT_AUTHORIZED', window=window)
        outcomes = OutcomeStore(connection)
        previous = outcomes.get(permit.permit_id)
        if isinstance(previous, ReturnReceipt):
            raise ServiceError(409, 'PERMIT_RETURNED', permit_id=permit.permit_id)
        if previous is not None:
            if previous.window != window:
                raise ServiceError(409, 'PERMIT_ALREADY_APPLIED', window=previous.window)
            return previous
        return outcomes.record_first(received, window)
