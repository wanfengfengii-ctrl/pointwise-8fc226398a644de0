from issue.availability import find_conflicting_windows
from issue.permits import Permit, PermitStore, parse_choices
from issue.reconcile import Reconciliation, check_station_outcome
from issue.recovery_store import COMPLETED, RecoveryStore
from issue.requests import ESTABLISHED, UNCERTAIN, IssuanceRequest, IssuanceRequestStore
from service import ServiceError, identifier, new_id, write_transaction


class IssuingDesk:
    def __init__(self, connection, opening, proofs, seats, fetch_outcome, evidence_client=None):
        self.connection = connection
        self.opening = opening
        self.proofs = proofs
        self.seats = seats
        self.fetch_outcome = fetch_outcome
        self.permits = PermitStore(connection)
        self.requests = IssuanceRequestStore(connection)
        self.evidence_client = evidence_client

    def issue(self, wall, artwork, revision, proof_id, seat, windows, request_id=None):
        wall = identifier(wall, 'wall')
        layout = self.opening.require_open(wall)
        if not layout.recoverable_issuance:
            if request_id is not None:
                raise ServiceError(400, 'REQUEST_ID_NOT_SUPPORTED')
            return self._issue_ordinary(wall, artwork, revision, proof_id, seat, windows), False
        if request_id is None:
            raise ServiceError(400, 'REQUEST_ID_REQUIRED')
        request_id = identifier(request_id, 'request_id')
        return self._issue_trial(wall, artwork, revision, proof_id, seat, windows, request_id)

    def _issue_ordinary(self, wall, artwork, revision, proof_id, seat, windows) -> Permit:
        artwork = identifier(artwork, 'artwork')
        revision = identifier(revision, 'revision')
        proof_id = identifier(proof_id, 'proof_id')
        seat = identifier(seat, 'seat')
        choices = parse_choices(windows)
        if seat not in self.seats:
            raise ServiceError(404, 'SEAT_NOT_FOUND', seat=seat)
        with write_transaction(self.connection):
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

    def _issue_trial(self, wall, artwork, revision, proof_id, seat, windows, request_id):
        if type(windows) is not list or len(windows) != 1:
            raise ServiceError(400, 'TRIAL_SINGLE_WINDOW_REQUIRED')
        window = identifier(windows[0], 'window')
        artwork = identifier(artwork, 'artwork')
        revision = identifier(revision, 'revision')
        proof_id = identifier(proof_id, 'proof_id')
        seat = identifier(seat, 'seat')
        if seat not in self.seats:
            raise ServiceError(404, 'SEAT_NOT_FOUND', seat=seat)
        if self.evidence_client is None:
            raise ServiceError(500, 'EVIDENCE_PROTOCOL_UNAVAILABLE')

        with write_transaction(self.connection):
            existing = self.requests.get(wall, request_id)
            if existing is not None:
                permit, request, replayed = self._prepare_replay(
                    existing, wall, artwork, revision, proof_id, seat, window)
            else:
                permit, request, replayed = self._prepare_new(
                    wall, artwork, revision, proof_id, seat, window, request_id)

        if replayed and request is None:
            # An already-established request simply returns its fixed ticket.
            return permit, True
        return self._establish_or_pend(permit, request, replayed=replayed)

    def _prepare_new(self, wall, artwork, revision, proof_id, seat, window, request_id):
        proof = self.proofs.get(proof_id)
        if (proof.wall, proof.artwork, proof.revision) != (wall, artwork, revision):
            raise ServiceError(409, 'PROOF_BINDING_MISMATCH', proof_id=proof_id)
        if window not in proof.windows:
            raise ServiceError(409, 'WINDOW_NOT_APPROVED', proof_id=proof_id)

        records = self.list_for_wall(wall)
        established_conflicts = find_conflicting_windows(records, (window,))
        if established_conflicts:
            raise ServiceError(409, 'WINDOW_CONFLICT', windows=list(established_conflicts))
        if self._uncertain_window(wall, window):
            raise ServiceError(202, 'ISSUANCE_UNVERIFIED', windows=[window])

        permit = Permit(new_id('permit'), wall, artwork, revision, proof_id, seat, (window,))
        self.permits.insert(permit)
        request = IssuanceRequest(request_id, wall, permit.permit_id, seat, window,
                                  artwork, revision, proof_id, UNCERTAIN)
        self.requests.insert(request)
        return permit, request, False

    def _prepare_replay(self, existing, wall, artwork, revision, proof_id, seat, window):
        if (existing.wall, existing.artwork, existing.revision, existing.proof_id,
                existing.seat, existing.window) != (
                wall, artwork, revision, proof_id, seat, window):
            raise ServiceError(409, 'REQUEST_PARAMETER_MISMATCH', request_id=existing.request_id)
        permit = self.permits.get(existing.permit_id).permit
        if existing.status == ESTABLISHED:
            return permit, None, True
        request = IssuanceRequest(existing.request_id, existing.wall, existing.permit_id,
                                  existing.seat, existing.window, existing.artwork,
                                  existing.revision, existing.proof_id, UNCERTAIN)
        return permit, request, True

    def _establish_or_pend(self, permit: Permit, request: IssuanceRequest, *, replayed: bool):
        ticket = permit.ticket(self.seats[permit.seat].key)
        recovery = RecoveryStore(self.connection).find_for_wall(permit.wall)
        recovery_id = recovery['recovery_id'] if recovery is not None \
            and recovery['status'] == COMPLETED else None
        delivery_order = [permit.seat] + sorted(seat for seat in self.seats if seat != permit.seat)
        confirmed = False
        for holder in delivery_order:
            result = self.evidence_client.submit_evidence(
                holder, wall=permit.wall, request_id=request.request_id,
                permit_id=permit.permit_id, designated_seat=permit.seat, ticket=ticket,
                source_seat=holder, recovery_id=recovery_id)
            if not result.reachable:
                continue
            if result.status == 200:
                confirmed = True
                break
            # A definitive rejection (e.g. a stale request hitting a recovery
            # fence) is not a transport uncertainty: stop trying other seats.
            if result.status is not None and result.status >= 400:
                raise ServiceError(result.status, result.body.get('error', 'EVIDENCE_REJECTED'),
                                   **{key: value for key, value in result.body.items()
                                      if key != 'error'})
        if confirmed:
            with write_transaction(self.connection):
                latest = self.requests.get_by_permit(permit.permit_id)
                if latest is not None and latest.status == UNCERTAIN:
                    self.requests.mark_established(permit.permit_id)
            return permit, replayed
        # No station could confirm the durable evidence: the issuance stays
        # unverified and its window remains protected.
        raise ServiceError(202, 'ISSUANCE_UNVERIFIED', windows=[permit.windows[0]])

    def _uncertain_window(self, wall: str, window: str) -> bool:
        return any(request.window == window and request.status == UNCERTAIN
                   for request in self.requests.list_for_wall(wall))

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
