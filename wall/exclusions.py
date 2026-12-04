from wall.grid import Cell, parse_cells


def parse_exclusions(value) -> frozenset[Cell]:
    return parse_cells(value, allow_empty=True)


def hits_exclusions(required: frozenset[Cell], exclusions: frozenset[Cell]) -> bool:
    return not required.isdisjoint(exclusions)
