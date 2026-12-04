from proof.orientation import orient_required_cells
from proof.revisions import ArtworkRevision
from wall.exclusions import hits_exclusions
from wall.grid import Cell
from wall.layouts import WallRevision
from wall.windows import WallWindow


def place_required_cells(oriented: frozenset[Cell], window: WallWindow) -> frozenset[Cell]:
    x0, y0 = window.anchor
    return frozenset((x + x0, y + y0) for x, y in oriented)


def find_fitting_windows(layout: WallRevision, revision: ArtworkRevision,
                         orientation: int) -> tuple[str, ...]:
    oriented = orient_required_cells(revision.required_cells, orientation)
    fitting = []
    for window in layout.windows:
        placed = place_required_cells(oriented, window)
        if placed <= window.cells and not hits_exclusions(placed, layout.exclusions):
            fitting.append(window.name)
    return tuple(fitting)
