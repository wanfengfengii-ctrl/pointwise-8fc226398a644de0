from service import ServiceError

Cell = tuple[int, int]


def parse_cell(value) -> Cell:
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        raise ServiceError(400, 'INVALID_CELL')
    x, y = value
    if type(x) is not int or type(y) is not int:
        raise ServiceError(400, 'INVALID_CELL')
    return x, y


def parse_cells(value, *, allow_empty=False) -> frozenset[Cell]:
    if not isinstance(value, (list, tuple)):
        raise ServiceError(400, 'INVALID_CELL_COLLECTION')
    cells = frozenset(parse_cell(cell) for cell in value)
    if not cells and not allow_empty:
        raise ServiceError(400, 'EMPTY_CELL_COLLECTION')
    return cells
