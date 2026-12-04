from issue.availability import find_conflicting_windows
from issue.permits import Permit, PermitStore, parse_choices
from issue.reconcile import Reconciliation, check_station_outcome
from service import ServiceError, identifier, new_id, write_transaction


class IssuingDesk:
    def __init__(self, connection, opening, proofs, seats, fetch_outcome):
        self.connection = connection
        self.opening = opening
        self.proofs = proofs
        self.seats = seats
        self.fetch_outcome = fetch_outcome
        self.permits = PermitStore(connection)

    def issue(self, wall, artwork, revision, proof_id, seat, windows) -> Permit:
        wall = identifier(wall, 'wall')
        artwork = identifier(artwork, 'artwork')
        revision = identifier(revision, 'revision')
        proof_id = identifier(proof_id, 'proof_id')
        seat = identifier(seat, 'seat')
        choices = parse_choices(windows)
        if seat not in self.seats:
            raise ServiceError(404, 'SEAT_NOT_FOUND', seat=seat)
        with write_transaction(self.connection):
            self.opening.require_open(wall)
            proof = self.proofs.get(proof_id)
            if (proof.wall, proof.artwork, proof.revision) != (wall, artwork, revision):
                raise ServiceError(409, 'PROOF_BINDING_MISMATCH', proof_id=proof_id)
            if not set(choices).issubset(proof.windows):
                raise ServiceError(409, 'WINDOW_NOT_APPROVED', proof_id=proof_id)
            conflicts = find_conflicting_windows(self.list_for_wall(wall), choices)
            if conflicts:
                raise ServiceError(409, 'WINDOW_CONFLICT', windows=list(conflicts))
            permit = Permit(new_id('permit'), wall, artwork, revision, proof_id, seat, choices)
            self.permits.insert(permit)
        return permit

    def lookup(self, permit_id: str) -> Reconciliation:
        record = self.permits.get(permit_id)
        if record.outcome is not None:
            return Reconciliation(permit_id, record.outcome)
        # The station call must finish before taking a desk write lock.
        proposed = check_station_outcome(record.permit, self.fetch_outcome(record.permit.seat, permit_id))
        if proposed.outcome is None:
            latest = self.permits.get(permit_id)
            if latest.outcome is not None:
                return Reconciliation(permit_id, latest.outcome)
            return proposed
        with write_transaction(self.connection):
            latest = self.permits.get(permit_id)
            if latest.outcome is not None:
                return Reconciliation(permit_id, latest.outcome)
            self.permits.record_outcome(permit_id, proposed.outcome)
        return proposed

    def list_for_wall(self, wall: str):
        return self.permits.list_for_wall(wall)
