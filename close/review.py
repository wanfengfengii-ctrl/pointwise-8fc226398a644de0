from close.checklist import collect_checklist
from close.edition import BookStore, build_entries
from issue.recovery_store import PENDING, RecoveryStore
from issue.requests import UNCERTAIN, IssuanceRequestStore
from service import ServiceError, write_transaction


class ClosingService:
    def __init__(self, connection, desk, layouts, opening):
        self.connection = connection
        self.desk = desk
        self.layouts = layouts
        self.opening = opening
        self.books = BookStore(connection)
        self.recoveries = RecoveryStore(connection)
        self.requests = IssuanceRequestStore(connection)

    def close(self, event: str, wall: str) -> dict:
        layout = self.layouts.get(wall)
        if layout.event != event:
            raise ServiceError(404, 'WALL_EVENT_NOT_FOUND', event=event, wall=wall)
        original = self.books.find_for_event(event, wall)
        if original is not None:
            return original.to_dict()

        self._require_trial_ready(wall)

        initial = collect_checklist(self.desk.list_for_wall(wall))
        for permit_id in initial.pending:
            self.desk.lookup(permit_id)

        with write_transaction(self.connection):
            original = self.books.find_for_event(event, wall)
            if original is not None:
                return original.to_dict()
            self._require_trial_ready(wall)
            layout = self.opening.require_open(wall)
            final = collect_checklist(self.desk.list_for_wall(wall))
            if final.pending:
                return {'status': 'pending', 'event': event, 'wall': wall, 'pending': list(final.pending)}
            entries = build_entries(layout, final.settled)
            self.opening.close_for_issuance(wall)
            book = self.books.freeze(event, wall, entries)
        return book.to_dict()

    def _require_trial_ready(self, wall: str):
        if not self.layouts.get(wall).recoverable_issuance:
            return
        recovery = self.recoveries.find_for_wall(wall)
        if recovery is not None and recovery['status'] == PENDING:
            raise ServiceError(202, 'RECOVERY_PENDING', wall=wall,
                               recovery_id=recovery['recovery_id'])
        uncertain = [request.request_id for request in self.requests.list_for_wall(wall)
                     if request.status == UNCERTAIN]
        if uncertain:
            raise ServiceError(202, 'ISSUANCE_UNVERIFIED', wall=wall, request_ids=uncertain)
