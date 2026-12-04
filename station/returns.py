from service import write_transaction
from station.intake import IntakeStore
from station.outcomes import OutcomeStore
from station.receipts import Outcome


def return_permit(connection, seat: str, key: bytes, ticket) -> Outcome:
    with write_transaction(connection):
        received = IntakeStore(connection, seat, key).accept(ticket)
        outcomes = OutcomeStore(connection)
        previous = outcomes.get(received.permit.permit_id)
        if previous is not None:
            return previous
        return outcomes.record_first(received, None)
