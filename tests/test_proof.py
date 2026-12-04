import unittest

from proof.fit import place_required_cells
from proof.orientation import orient_required_cells
from tests.scenario import Festival, expect_status
from wall.windows import WallWindow


class ProofTests(unittest.TestCase):
    def setUp(self):
        self.festival = self.enterContext(Festival())

    def open_wall(self, wall, windows, exclusions=()):
        return self.festival.post('/open', {'event': 'festival', 'wall': wall, 'windows': windows,
                                            'exclusions': list(exclusions)})

    def test_fit_uses_fixed_integer_grid(self):
        windows = [{'name': 'first', 'cells': [[-5, 2], [-4, 2]]},
                   {'name': 'second', 'cells': [[0, 3], [1, 3]]}]
        expect_status(self.open_wall('W-fit', windows), 201)
        proof = expect_status(self.festival.approve('W-fit', 'swallow', 'r1', 90), 201)
        self.assertEqual(proof['windows'], ['first', 'second'])
        self.assertEqual((proof['wall'], proof['artwork'], proof['revision'], proof['orientation']),
                         ('W-fit', 'swallow', 'r1', 90))
        issued = expect_status(self.festival.issue('A', ['second'], wall='W-fit', proof_id=proof['proof_id']), 201)
        self.assertEqual(issued['permit']['windows'], ['second'])

    def test_invalid_layout_is_rejected_as_a_whole(self):
        good = {'name': 'left', 'cells': [[0, 0], [1, 0]]}
        invalid = [
            {'name': 'bad', 'cells': [[True, 1]]},
            {'name': 'bad', 'cells': [[2, 1.0]]},
            {'name': 'bad', 'cells': [[2]]},
            {'name': 'bad', 'cells': []},
            {'name': 'left', 'cells': [[20, 0]]},
            {'name': 'overlap', 'cells': [[1, 0]]},
        ]
        for index, bad in enumerate(invalid):
            with self.subTest(bad=bad):
                wall = f'W-invalid-{index}'
                expect_status(self.open_wall(wall, [good, bad]), 400)
                self.assertEqual(self.festival.get('/wall', wall=wall)[0], 404)
                recovered = expect_status(self.open_wall(wall, [good]), 201)
                self.assertEqual(recovered['windows'], [good])

    def test_integer_rotation_and_translation(self):
        cells = frozenset({(2, 3), (2, 4), (3, 3)})
        window = WallWindow('turn', frozenset({(-3, 3), (-3, 4), (-2, 4)}))
        rotated = orient_required_cells(cells, 90)
        self.assertEqual(place_required_cells(rotated, window), {(-3, 3), (-3, 4), (-2, 4)})
        expect_status(self.open_wall('W-turn', [window.to_dict()]), 201)
        expect_status(self.festival.post('/revisions', {'artwork': 'swallow', 'revision': 'turn',
                                                       'required_cells': sorted(cells)}), 201)
        proof = expect_status(self.festival.approve('W-turn', 'swallow', 'turn', 90), 201)
        self.assertEqual(proof['windows'], ['turn'])
        reverse = expect_status(self.festival.approve('W-turn', 'swallow', 'turn', 270), 201)
        self.assertEqual(reverse['windows'], [])
        self.assertEqual(self.festival.approve('W-turn', 'swallow', 'turn', 45)[0], 400)
        self.assertEqual(self.festival.approve('W-turn', 'swallow', 'turn', True)[0], 400)

    def test_sparse_window_uses_actual_cells(self):
        windows = [{'name': 'solid', 'cells': [[0, 0], [1, 0], [0, 1], [1, 1]]},
                   {'name': 'gap', 'cells': [[4, 0], [4, 1], [5, 1]]}]
        expect_status(self.open_wall('W-sparse', windows), 201)
        proof = expect_status(self.festival.approve('W-sparse', 'swallow', 'r1', 90), 201)
        self.assertEqual(proof['windows'], ['solid'])
        rejected = expect_status(self.festival.issue('A', ['solid', 'gap'], wall='W-sparse',
                                                     proof_id=proof['proof_id']), 409)
        self.assertEqual(rejected['error'], 'WINDOW_NOT_APPROVED')
        expect_status(self.festival.issue('B', ['solid'], wall='W-sparse', proof_id=proof['proof_id']), 201)

    def test_proof_pins_artwork_revision(self):
        old = self.festival.proofs['swallow']
        self.assertEqual(old['windows'], ['left', 'middle', 'right'])
        new_revision = {'artwork': 'swallow', 'revision': 'r2', 'required_cells': [[0, 0], [0, 1], [0, 2]]}
        expect_status(self.festival.post('/revisions', new_revision), 201)
        new = expect_status(self.festival.approve('W1', 'swallow', 'r2', 90), 201)
        self.assertNotEqual(new['proof_id'], old['proof_id'])
        self.assertEqual((new['revision'], new['windows']), ('r2', []))
        self.assertEqual(expect_status(self.festival.get('/proof', proof_id=old['proof_id']), 200), old)
        rejection = expect_status(self.festival.issue('A', ['left'], revision='r2', proof_id=old['proof_id']), 409)
        self.assertEqual(rejection['error'], 'PROOF_BINDING_MISMATCH')
        expect_status(self.festival.issue('A', ['left'], proof_id=old['proof_id']), 201)
        self.assertEqual(self.festival.approve('W1', 'swallow', 'missing', 90)[0], 404)
        conflict = {**new_revision, 'required_cells': [[0, 0]]}
        self.assertEqual(self.festival.post('/revisions', conflict)[0], 409)
        invalid = {**new_revision, 'revision': 'empty', 'required_cells': []}
        self.assertEqual(self.festival.post('/revisions', invalid)[0], 400)

    def test_forbidden_cell_excludes_window(self):
        windows = [{'name': 'first', 'cells': [[0, 0], [1, 0]]},
                   {'name': 'second', 'cells': [[4, 0], [5, 0]]}]
        expect_status(self.open_wall('W-partial', windows, [(1, 0)]), 201)
        partial = expect_status(self.festival.approve('W-partial', 'swallow', 'r1', 90), 201)
        self.assertEqual(partial['windows'], ['second'])
        expect_status(self.open_wall('W-empty', windows, [(1, 0), (4, 0)]), 201)
        empty = expect_status(self.festival.approve('W-empty', 'swallow', 'r1', 90), 201)
        self.assertEqual(empty['windows'], [])
        self.assertEqual(expect_status(self.festival.get('/proof', proof_id=empty['proof_id']), 200), empty)
        self.assertEqual(self.festival.issue('A', ['second'], wall='W-empty', proof_id=empty['proof_id'])[0], 409)
