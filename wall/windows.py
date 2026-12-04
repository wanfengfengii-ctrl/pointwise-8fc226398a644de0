from dataclasses import dataclass

from service import ServiceError, identifier
from wall.grid import Cell, parse_cells


@dataclass(frozen=True)
class WallWindow:
    name: str
    cells: frozenset[Cell]

    @property
    def anchor(self) -> Cell:
        return min(x for x, _ in self.cells), min(y for _, y in self.cells)

    def to_dict(self):
        return {'name': self.name, 'cells': [list(cell) for cell in sorted(self.cells)]}


def validate_windows(value) -> tuple[WallWindow, ...]:
    if not isinstance(value, list) or not value:
        raise ServiceError(400, 'INVALID_WINDOWS')
    windows = []
    names = set()
    occupied = set()
    for definition in value:
        if not isinstance(definition, dict):
            raise ServiceError(400, 'INVALID_WINDOW')
        name = identifier(definition.get('name'), 'window')
        cells = parse_cells(definition.get('cells'))
        if name in names:
            raise ServiceError(400, 'DUPLICATE_WINDOW', window=name)
        if not occupied.isdisjoint(cells):
            raise ServiceError(400, 'OVERLAPPING_WINDOWS', window=name)
        names.add(name)
        occupied.update(cells)
        windows.append(WallWindow(name, cells))
    return tuple(windows)


def window_order(windows: tuple[WallWindow, ...]) -> dict[str, int]:
    return {window.name: index for index, window in enumerate(windows)}
