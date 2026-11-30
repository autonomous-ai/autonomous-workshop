"""render_review places each assembly leaf without deep-copying the tree (2026-11-30).

Contract: build123d's ``Shape.moved`` deep-copies a leaf, whose attributes
reach its parent assembly, so every leaf copied the whole tree. The Kyoto
kit's 120-Part render spent about 40 of its 42 minutes, and 31 GB, there.
``_leaves`` now places a leaf as ``wrapped.Moved(location)``, the TopoDS
``moved`` ends with, keeping the leaf's topology class, colour and label. So the
triangles, the tessellation cache key and the PNG bytes are those ``moved``
gave, and placing a leaf copies no B-rep."""
import runpy
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from build123d import Box, Color, Compound, Cylinder, Location

RENDERER = Path(__file__).resolve().parents[2] / "src/workshop/make/skills/cad/scripts/render_review"


def scene():
    red = Box(10, 5, 3)
    red.color, red.label = Color(1, 0, 0), "red"
    post = Cylinder(2, 6).locate(Location((20, 0, 0), (0, 30, 10)))
    post.label = "post"
    inner = Compound(children=[red, post], label="inner")
    inner.location = Location((1, 2, 3), (10, 0, 0))
    outer = Compound(children=[inner, Box(3, 3, 3)], label="outer")
    outer.color = Color(0, 0, 1)
    outer.location = Location((5, 0, 0), (0, 0, 45))
    return Compound(children=[outer], label="assembly")


class LeafPlacementTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.renderer = runpy.run_path(str(RENDERER))

    def leaves(self, through_moved, assembly=None):
        renderer = self.renderer
        assembly = scene() if assembly is None else assembly
        if through_moved:
            with mock.patch.dict(renderer["_leaves"].__globals__,
                                 {"_placed": lambda shape, location: shape.moved(location)}):
                return list(renderer["_leaves"](assembly))
        return list(renderer["_leaves"](assembly))

    def test_a_placed_leaf_is_the_one_moved_gave(self):
        from cadgen.inspection_runtime import shape_identity

        old, new = self.leaves(True), self.leaves(False)
        self.assertEqual(len(new), 3)
        for before, after in zip(old, new):
            self.assertTrue(type(after).__module__.startswith("build123d.topology"), type(after))
            self.assertEqual(shape_identity(before.wrapped), shape_identity(after.wrapped))
            self.assertEqual(tuple(before.color), tuple(after.color))
            self.assertEqual(before.label, after.label)
            points_before, faces_before = before.tessellate(0.08)
            points_after, faces_after = after.tessellate(0.08)
            self.assertEqual([tuple(p) for p in points_before], [tuple(p) for p in points_after])
            self.assertEqual(faces_before, faces_after)

    def test_the_png_bytes_are_unchanged(self):
        render, occurrences = self.renderer["render"], self.renderer["tessellate_occurrences"]
        with tempfile.TemporaryDirectory() as tmp:
            paths = []
            for through_moved in (True, False):
                patch = ({"_placed": lambda shape, location: shape.moved(location)} if through_moved else {})
                with mock.patch.dict(self.renderer["_leaves"].__globals__, patch):
                    image = render(occurrences(scene(), 0.08), -78, 22, 256, 0.07)
                path = Path(tmp) / ("%s.png" % through_moved)
                image.save(path)
                paths.append(path.read_bytes())
            self.assertEqual(paths[0], paths[1])

    def test_placing_a_leaf_copies_no_brep(self):
        import build123d.topology.shape_core as core

        assembly = scene()
        with mock.patch.object(core, "BRepBuilderAPI_Copy", side_effect=AssertionError("deep copy")):
            self.assertEqual(len(self.leaves(False, assembly)), 3)
            # The old path copied a B-rep for every leaf.
            with self.assertRaises(AssertionError):
                self.leaves(True, assembly)


if __name__ == "__main__":
    unittest.main()
