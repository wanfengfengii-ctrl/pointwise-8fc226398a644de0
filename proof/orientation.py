from service import ServiceError
from wall.grid import Cell


def parse_orientation(value) -> int:
    if type(value) is not int or value not in (0, 90, 180, 270):
        raise ServiceError(400, 'INVALID_ORIENTATION')
    return value


def orient_required_cells(required: frozenset[Cell], orientation: int) -> frozenset[Cell]:
    turns = parse_orientation(orientation) // 90
    rotated = required
    for _ in range(turns):
        rotated = frozenset((y, -x) for x, y in rotated)
    min_x = min(x for x, _ in rotated)
    min_y = min(y for _, y in rotated)
    return frozenset((x - min_x, y - min_y) for x, y in rotated)
