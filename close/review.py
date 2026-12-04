from close.checklist import collect_checklist
from close.edition import BookStore, build_entries
from service import ServiceError, write_transaction


class ClosingService:
    def __init__(self, connection, desk, layouts, opening):
        self.connection = connection
        self.desk = desk
        self.layouts = layouts
        self.opening = opening
        self.books = BookStore(connection)

    def close(self, event: str, wall: str) -> dict:
        layout = self.layouts.get(wall)
        if layout.event != event:
            raise ServiceError(404, 'WALL_EVENT_NOT_FOUND', event=event, wall=wall)
        original = self.books.find_for_event(event, wall)
        if original is not None:
            return original.to_dict()

        initial = collect_checklist(self.desk.list_for_wall(wall))
        for permit_id in initial.pending:
            self.desk.lookup(permit_id)

        with write_transaction(self.connection):
            original = self.books.find_for_event(event, wall)
            if original is not None:
                return original.to_dict()
            layout = self.opening.require_open(wall)
            final = collect_checklist(self.desk.list_for_wall(wall))
            if final.pending:
                return {'status': 'pending', 'event': event, 'wall': wall, 'pending': list(final.pending)}
            entries = build_entries(layout, final.settled)
            self.opening.close_for_issuance(wall)
            book = self.books.freeze(event, wall, entries)
        return book.to_dict()
