from service import ServiceError, identifier
from wall.exclusions import parse_exclusions
from wall.layouts import LayoutStore, WallRevision
from wall.windows import validate_windows


def parse_recoverable(value) -> bool:
    if value is None:
        return False
    if type(value) is not bool:
        raise ServiceError(400, 'INVALID_RECOVERABLE_ISSUANCE')
    return value


class WallOpening:
    def __init__(self, layouts: LayoutStore):
        self.layouts = layouts

    def open(self, event, wall, windows, exclusions, recoverable_issuance=False) -> WallRevision:
        revision = WallRevision(
            identifier(wall, 'wall'), identifier(event, 'event'),
            validate_windows(windows), parse_exclusions(exclusions), True,
            parse_recoverable(recoverable_issuance),
        )
        return self.layouts.insert(revision)

    def require_open(self, wall: str) -> WallRevision:
        revision = self.layouts.get(wall)
        if not revision.is_open:
            raise ServiceError(409, 'WALL_CLOSED', wall=wall)
        return revision

    def close_for_issuance(self, wall: str):
        self.layouts.mark_closed(wall)
