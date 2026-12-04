import hmac

from issue.permits import Permit
from issue.recovery_store import COMPLETED, PENDING, RecoveryStore
from issue.requests import ESTABLISHED, IssuanceRequest, IssuanceRequestStore
from service import ServiceError, identifier, write_transaction


class IssuanceRecoveryService:
    """Recover a recoverable trial wall from the pre-issuance desk backup.

    The cutoff is the saved backup: every issuance established before the
    cutoff has durable evidence at one of the two stations, whose databases
    were never swapped. Requests that never established hold no evidence and
    therefore neither become permits nor occupy windows.
    """

    def __init__(self, connection, layouts, proofs, permits, stations, evidence_client):
        self.connection = connection
        self.layouts = layouts
        self.proofs = proofs
        self.permits = permits
        self.stations = stations
        self.evidence_client = evidence_client
        self.recoveries = RecoveryStore(connection)
        self.requests = IssuanceRequestStore(connection)

    def initialize(self):
        self.recoveries.initialize()

    def request_recovery(self, wall, recovery_id):
        wall = identifier(wall, 'wall')
        recovery_id = identifier(recovery_id, 'recovery_id')
        with write_transaction(self.connection):
            layout = self.layouts.get(wall)
            if not layout.recoverable_issuance:
                raise ServiceError(409, 'WALL_NOT_RECOVERABLE', wall=wall)
            if not layout.is_open:
                raise ServiceError(409, 'WALL_CLOSED', wall=wall)
            existing = self.recoveries.get(recovery_id)
            if existing is not None:
                if existing['wall'] != wall:
                    raise ServiceError(409, 'RECOVERY_PARAMETER_MISMATCH', recovery_id=recovery_id)
                if existing['status'] == COMPLETED:
                    return self._result(existing)
                action = 'resume'
            else:
                for_wall = self.recoveries.find_for_wall(wall)
                if for_wall is not None:
                    raise ServiceError(409, 'RECOVERY_ALREADY_STARTED', wall=wall,
                                       recovery_id=for_wall['recovery_id'])
                self.recoveries.insert_pending(recovery_id, wall)
                action = 'start'

        # Network collection runs outside the desk write transaction so station
        # calls never hold a database lock and can safely open their own on commit.
        if action in ('start', 'resume'):
            return self._resume(wall, recovery_id)

    def get_recovery(self, recovery_id):
        recovery_id = identifier(recovery_id, 'recovery_id')
        record = self.recoveries.get(recovery_id)
        if record is None:
            raise ServiceError(404, 'RECOVERY_NOT_FOUND', recovery_id=recovery_id)
        return self._result(record)

    def _resume(self, wall, recovery_id):
        seat_names = sorted(self.stations)
        # Fences are installed independently at every reachable seat: a single
        # unreachable seat must not leave the other seat's cutoff unprotected.
        reachable_seats = []
        for seat in seat_names:
            fence = self.evidence_client.install_fence(seat, wall, recovery_id)
            if not fence.reachable or fence.status != 200:
                continue
            reachable_seats.append(seat)
        if len(reachable_seats) != len(seat_names):
            return self._pending(wall, recovery_id)

        collected = {}
        for seat in reachable_seats:
            result = self.evidence_client.fetch_evidence(seat, wall)
            if not result.reachable or result.status != 200 or not isinstance(result.body, dict):
                return self._pending(wall, recovery_id)
            for record in result.body.get('evidence', []):
                self._merge_evidence(collected, record, wall)

        with write_transaction(self.connection):
            latest = self.recoveries.get(recovery_id)
            if latest is None:
                raise ServiceError(404, 'RECOVERY_NOT_FOUND', recovery_id=recovery_id)
            if latest['status'] == COMPLETED:
                return self._result(latest)
            restored = self._restore(collected, wall)
            self.recoveries.complete(recovery_id, restored)
            completed = self.recoveries.get(recovery_id)
        return self._result(completed)

    def _merge_evidence(self, collected, record, wall):
        if not isinstance(record, dict):
            raise ServiceError(409, 'RECOVERY_EVIDENCE_INVALID')
        try:
            request_id = identifier(record.get('request_id'), 'request_id')
            evidence_wall = identifier(record.get('wall'), 'wall')
            permit_id = identifier(record.get('permit_id'), 'permit_id')
            designated = identifier(record.get('seat'), 'seat')
            source_seat = identifier(record.get('source_seat'), 'source_seat')
        except ServiceError:
            raise ServiceError(409, 'RECOVERY_EVIDENCE_INVALID')
        if evidence_wall != wall or source_seat not in self.stations or designated not in self.stations:
            raise ServiceError(409, 'RECOVERY_EVIDENCE_INVALID')
        ticket = record.get('ticket')
        permit = self._verified_permit(ticket, designated, permit_id, wall)
        key = (wall, request_id)
        canonical = {'permit_id': permit_id, 'permit': permit.to_dict()}
        if key in collected and collected[key] != canonical:
            raise ServiceError(409, 'RECOVERY_EVIDENCE_CONFLICT', request_id=request_id)
        collected[key] = canonical

    def _verified_permit(self, ticket, designated, permit_id, wall) -> Permit:
        if not isinstance(ticket, dict):
            raise ServiceError(409, 'RECOVERY_EVIDENCE_INVALID')
        permit = Permit.from_dict(ticket.get('permit'))
        if permit.permit_id != permit_id or permit.seat != designated or permit.wall != wall:
            raise ServiceError(409, 'RECOVERY_EVIDENCE_INVALID')
        signature = ticket.get('signature')
        expected = permit.sign(self.stations[designated].key)
        if not isinstance(signature, str) or not hmac.compare_digest(
                expected.encode('ascii'), signature.encode('ascii', 'replace')):
            raise ServiceError(409, 'RECOVERY_EVIDENCE_INVALID')
        proof = self.proofs.get(permit.proof_id)
        if (proof.wall, proof.artwork, proof.revision) != (
                permit.wall, permit.artwork, permit.revision):
            raise ServiceError(409, 'RECOVERY_EVIDENCE_INVALID')
        if not set(permit.windows).issubset(proof.windows):
            raise ServiceError(409, 'RECOVERY_EVIDENCE_INVALID')
        return permit

    def _restore(self, collected, wall):
        self.requests.clear_wall(wall)
        restored = []
        for (_request_wall, request_id), canonical in collected.items():
            permit = Permit.from_dict(canonical['permit'])
            existing = self.connection.execute(
                'SELECT 1 FROM permits WHERE permit_id = ?', (permit.permit_id,)).fetchone()
            if existing is None:
                self.permits.insert(permit)
            self.requests.insert(IssuanceRequest(
                request_id, wall, permit.permit_id, permit.seat, permit.windows[0],
                permit.artwork, permit.revision, permit.proof_id, ESTABLISHED))
            restored.append(permit.permit_id)
        return restored

    @staticmethod
    def _pending(wall, recovery_id):
        return 202, {'wall': wall, 'recovery_id': recovery_id, 'status': PENDING}

    @staticmethod
    def _result(record):
        status = 202 if record['status'] == PENDING else 200
        body = {'wall': record['wall'], 'recovery_id': record['recovery_id'],
                'status': record['status']}
        if record['status'] == COMPLETED:
            body['restored_permits'] = list(record['restored_permits'])
        return status, body
