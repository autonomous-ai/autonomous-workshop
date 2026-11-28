"""#395: a kit tree verdict is a function of the input bytes.

OCCT walks its maps of shapes in the order of their TShape addresses, so in
a CAD process the same bytes could offset, fail or give a degenerate solid
by the process's history (Kyoto L11-roof-1#1: three outcomes in three
processes). Every kernel operation a press shrink depends on now runs in a
fresh canonical child: kit_kernel.py's source, the same arguments, a fixed
environment, an empty working directory, address-space randomisation off.

These tests pin that boundary with stub child sources (deterministic
fakes) and a few small real-kernel runs."""

from __future__ import annotations

import ast
import json
import math
import os
import sys
import unittest
from unittest import mock

from tests.make.test_kit_tree import kit_kernel, kit_tree

# A child that reports what it saw and makes no shape.
OBSERVE = r'''
import json, os, sys
seen = {"argv": sys.argv, "env": dict(os.environ), "files": sorted(os.listdir(".")),
        "job": json.load(open("job.json")), "personality": None}
try:
    seen["personality"] = int(open("/proc/self/personality").read().strip(), 16)
except OSError:
    pass
json.dump({"ok": True, "outputs": [], "seen": seen}, open("result.json", "w"))
'''


def _box(*size):
    from build123d import Box

    return Box(*size)


class CanonicalChildTest(unittest.TestCase):
    def setUp(self):
        try:
            import build123d  # noqa: F401
        except ImportError:                                   # pragma: no cover
            self.skipTest("build123d")

    def observe(self, extra_env=None):
        with mock.patch.dict(kit_tree._kernel.__globals__, {"_KERNEL_SOURCE": OBSERVE}), \
                mock.patch.dict(os.environ, extra_env or {}):
            result, shapes = kit_tree._kernel("offset", _box(2, 2, 2), {"depth": 0.1})
        self.assertEqual(shapes, [])
        return result["seen"]

    def test_the_child_sees_only_its_fixed_environment(self):
        seen = self.observe({"WORKSHOP_LEAK": "x" * 97, "PYTHONHASHSEED": "17"})
        self.assertEqual(seen["env"], kit_tree.KERNEL_ENV)

    def test_the_child_runs_the_same_arguments_from_an_empty_folder(self):
        first, second = self.observe(), self.observe({"WORKSHOP_PAD": "y" * 300})
        self.assertEqual(first["argv"], ["-c"])
        self.assertEqual(first["argv"], second["argv"])
        self.assertEqual(first["files"], ["in.brep", "job.json"])
        self.assertEqual(first["job"], {"depth": 0.1, "op": "offset"})

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux personality")
    def test_the_child_runs_without_address_randomisation(self):
        self.assertTrue(self.observe()["personality"] & kit_tree._ADDR_NO_RANDOMIZE)

    def test_the_child_folder_is_removed(self):
        import tempfile

        before = set(os.listdir(tempfile.gettempdir()))
        self.observe()
        after = set(os.listdir(tempfile.gettempdir()))
        self.assertEqual({name for name in after - before if name.startswith("kit-kernel-")}, set())

    def test_the_kernel_source_imports_no_build123d(self):
        # build123d's import consumes random bytes (Python's random, SciPy,
        # libexpat's salts) and moves the heap: only the standard library
        # and OCP may load in the child.
        tree = ast.parse(kit_tree._kernel_source())
        modules = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                modules |= {alias.name.split(".")[0] for alias in node.names}
            elif isinstance(node, ast.ImportFrom):
                modules.add((node.module or "").split(".")[0])
        self.assertEqual(modules - {"json", "math", "OCP"}, set())


class SameBytesSameOutcomeTest(unittest.TestCase):
    """Small real-kernel runs: two children, whatever the parent did in
    between, give the same bytes out."""

    def setUp(self):
        try:
            from build123d import Box, Cylinder, Pos  # noqa: F401
        except ImportError:                                   # pragma: no cover
            self.skipTest("build123d")

    def shape(self):
        from build123d import Box, Cylinder, Pos

        socket = Pos(0, 0, 5) * Box(20, 20, 10) - Pos(0, 0, 7.5) * Box(4, 4, 5)
        return socket + Pos(7, 7, 11) * Cylinder(1.5, 2)

    def digests(self, op, job, shape):
        result, shapes = kit_tree._kernel(op, shape, job)
        return json.dumps(result, sort_keys=True), [kit_tree._brep_digest(s) for s in shapes]

    def test_an_offset_and_a_shrink_repeat_byte_for_byte(self):
        shape = self.shape()
        for op, job in (("offset", {"depth": 0.1, "join": "arc", "inside_mm3": kit_tree.PRESS_INSIDE_MM3}),
                        ("offset", {"depth": 0.1, "join": "intersection", "inside_mm3": kit_tree.PRESS_INSIDE_MM3}),
                        ("erode", {"depth": 0.1, "samples": 3, "same": kit_tree.PRESS_ERODE_SAME,
                                   "curved": kit_tree.PRESS_ERODE_CURVED}),
                        ("cut", {"lo": [-3, -3, 4], "hi": [3, 3, 11]})):
            first = self.digests(op, job, shape)
            _ = [(_box(3, 3, 3) - _box(1, 1, 5)).volume for _ in range(20)]   # the parent's heap moves
            with mock.patch.dict(os.environ, {"WORKSHOP_PAD": "z" * 211}):
                second = self.digests(op, job, shape)
            self.assertEqual(first, second, op)
            self.assertTrue(json.loads(first[0])["ok"], op)

    def test_a_crop_repeats_and_keeps_its_early_outs(self):
        from build123d import Box, Location, Pos

        geometry = kit_tree.CadGeometry.__new__(kit_tree.CadGeometry)
        geometry.motion = {"LOCAL_FACES": 4}
        shape = Pos(0, 0, 5) * Box(20, 20, 10) - Pos(0, 0, 7.5) * Box(4, 4, 5)
        boxes = [Box(2, 2, 2).moved(Location((0, 0, z))).bounding_box() for z in (6, 8)]
        with mock.patch.object(kit_tree, "_kernel", wraps=kit_tree._kernel) as child:
            first = geometry.cropped(shape, boxes)
            again = geometry.cropped(shape, boxes)
        self.assertEqual(child.call_count, 1)             # kept per shape and window
        self.assertIs(first, again)
        self.assertLess(first.volume, shape.volume)
        fresh = kit_tree.CadGeometry.__new__(kit_tree.CadGeometry)
        fresh.motion = {"LOCAL_FACES": 4}
        self.assertEqual(kit_tree._brep_digest(fresh.cropped(shape, boxes)), kit_tree._brep_digest(first))
        # few faces, or a box wholly outside the window: no child at all
        fresh.motion = {"LOCAL_FACES": 200}
        with mock.patch.object(kit_tree, "_kernel") as child:
            self.assertIs(fresh.cropped(shape, boxes), shape)
            fresh.motion = {"LOCAL_FACES": 4}
            far = [Box(1, 1, 1).moved(Location((50, 50, 50))).bounding_box()]
            self.assertIsNone(fresh.cropped(shape, far))
        child.assert_not_called()

    def test_a_crop_the_child_cannot_make_keeps_the_whole(self):
        from build123d import Box, Location, Pos

        geometry = kit_tree.CadGeometry.__new__(kit_tree.CadGeometry)
        geometry.motion = {"LOCAL_FACES": 4}
        shape = Pos(0, 0, 5) * Box(20, 20, 10) - Pos(0, 0, 7.5) * Box(4, 4, 5)
        boxes = [Box(2, 2, 2).moved(Location((0, 0, 6))).bounding_box()]
        with mock.patch.object(kit_tree, "_kernel", side_effect=RuntimeError("child status 11")):
            self.assertIs(geometry.cropped(shape, boxes), shape)
        with mock.patch.object(kit_tree, "_kernel", side_effect=kit_tree.OffsetInterrupted("signal 9")):
            with self.assertRaises(kit_tree.OffsetInterrupted):
                kit_tree.CadGeometry.cropped(geometry, Pos(1, 0, 0) * shape, boxes)


class WindowGridTest(unittest.TestCase):
    def test_a_window_only_grows_to_the_grid(self):
        lo, hi = kit_tree._outward((0.12345, -0.0004, 2.0), (1.0001, 0.0, 3.9999))
        grid = kit_tree.PRESS_WINDOW_GRID_MM
        for before, after in zip((0.12345, -0.0004, 2.0), lo):
            self.assertLessEqual(after, before)
            self.assertLess(before - after, grid * 1.01)
        for before, after in zip((1.0001, 0.0, 3.9999), hi):
            self.assertGreaterEqual(after, before)
            self.assertLess(after - before, grid * 1.01)

    def test_a_window_never_cuts_on_a_whole_thousandth(self):
        # A design puts its faces on whole thousandths; a cut on one leaves
        # the offset a sliver (Kyoto S28: an invalid window piece).
        grid = kit_tree.PRESS_WINDOW_GRID_MM
        lo, hi = kit_tree._outward((1.0, 2.0004, -3.0), (4.0, 5.0006, 0.0))
        for value in lo + hi:
            self.assertAlmostEqual(abs(value / grid - math.floor(value / grid)), 0.5, places=6)

    def test_last_digit_noise_picks_the_same_window(self):
        # A box's last digits; a corner exactly on a half-grid point stays as
        # fragile as before, one in grid / noise boxes.
        noisy = [((1.2341 + e, 0.5004 - e, 3.0007 + e), (2.0002 + e, 4.4567 - e, 5.0003 - e))
                 for e in (0.0, 1e-9, -1e-9, 3e-8)]
        self.assertEqual(len({kit_tree._outward(lo, hi) for lo, hi in noisy}), 1)


class KernelOperationsTest(unittest.TestCase):
    """kit_kernel's operations, in-process, on what the press checks need."""

    def setUp(self):
        try:
            import build123d  # noqa: F401
        except ImportError:                                   # pragma: no cover
            self.skipTest("build123d")
        import tempfile

        self.folder = tempfile.mkdtemp()
        self.addCleanup(__import__("shutil").rmtree, self.folder, True)
        cwd = os.getcwd()
        os.chdir(self.folder)
        self.addCleanup(os.chdir, cwd)

    def test_an_offset_the_kernel_refuses_says_so(self):
        from OCP.TopoDS import TopoDS_Compound
        from OCP.BRep import BRep_Builder

        empty = TopoDS_Compound()
        BRep_Builder().MakeCompound(empty)
        result = kit_kernel.offset(empty, {"depth": 0.1, "join": "arc", "inside_mm3": 1e-5})
        self.assertEqual((result["ok"], result["refused"]), (False, False))   # nothing to offset: not smaller

    def test_a_cut_keeps_each_piece_in_order(self):
        from build123d import Box, Pos

        two = (Pos(-5, 0, 0) * Box(2, 2, 2) + Pos(5, 0, 0) * Box(2, 2, 2)).wrapped
        result = kit_kernel.cut(two, {"lo": [-10, -10, -10], "hi": [10, 10, 10]})
        self.assertEqual(result, {"ok": True, "outputs": ["out0.brep", "out1.brep"]})
        result = kit_kernel.cut(two, {"lo": [20, 20, 20], "hi": [30, 30, 30]})
        self.assertEqual(result, {"ok": True, "outputs": []})

    def test_a_crop_that_loses_volume_keeps_the_whole(self):
        from build123d import Box

        shape = Box(10, 10, 10).wrapped
        job = {"lo": [0, -6, -6], "hi": [6, 6, 6], "local_faces": 0}
        self.assertEqual(kit_kernel.crop(shape, job)["kept"], "crop")
        with mock.patch.object(kit_kernel, "solids_volume", side_effect=[1000.0, 1.0, 1.0]):
            self.assertEqual(kit_kernel.crop(shape, job)["kept"], "whole")


if __name__ == "__main__":
    unittest.main()
