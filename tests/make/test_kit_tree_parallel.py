"""A tree check split over processes (2026-12-01): kit_tree.py divides a
scope's steps over at most ``--jobs`` processes, this one among them, and
merges their entries back in step order, so the report is the serial
report byte for byte. The split depends only on the tree."""

from __future__ import annotations

import copy
import json
import os
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

from tests.make.test_kit_tree import LAYOUT, TOOL, BoxGeometry, box, kit_tree, replace, sealed_kit


class SplitStepsTest(unittest.TestCase):
    def test_the_heaviest_step_goes_first_to_the_least_loaded_process_each_group_in_step_order(self):
        self.assertEqual(kit_tree.split_steps([210, 30, 30, 420, 30], 2), [[3], [0, 1, 2, 4]])
        self.assertEqual(kit_tree.split_steps([30, 30, 30, 30], 2), [[0, 2], [1, 3]])

    def test_a_step_that_weighs_nothing_stays_in_this_process(self):
        self.assertEqual(kit_tree.split_steps([0, 30, 0, 30], 2), [[0, 1, 2], [3]])
        self.assertEqual(kit_tree.split_steps([0, 0, 30], 2), [[0, 1, 2]])

    def test_never_more_groups_than_steps_with_work_and_one_job_is_serial(self):
        self.assertEqual(kit_tree.split_steps([30, 30], 4), [[0], [1]])
        self.assertEqual(kit_tree.split_steps([30, 210, 30], 1), [[0, 1, 2]])

    def test_every_step_is_in_exactly_one_group(self):
        weights = [((i * 37) % 11) * 30.0 for i in range(40)]
        for jobs in (1, 2, 3):
            groups = kit_tree.split_steps(weights, jobs)
            self.assertEqual(sorted(i for group in groups for i in group), list(range(40)))
            self.assertEqual(groups, kit_tree.split_steps(weights, jobs))

    def test_a_press_weighs_as_its_time_allowance_does(self):
        plan = kit_tree.Plan(sealed_kit())
        item = plan.steps_in("cabinet")[0]
        expected = sum(kit_tree.TREE_INSERTION_S + (kit_tree.TREE_PRESS_S if entry.get("press_mm") else 0)
                       for entry in plan.inputs[item["id"]][1:] for _ in range(int(entry.get("count", 1))))
        self.assertEqual(kit_tree.step_weight(plan, "cabinet", item), expected)

    def test_jobs_come_from_the_flag_then_the_environment_then_two(self):
        saved = os.environ.pop(kit_tree.TREE_JOBS_ENV, None)
        try:
            self.assertEqual(kit_tree.tree_jobs(), 2)
            os.environ[kit_tree.TREE_JOBS_ENV] = "1"
            self.assertEqual(kit_tree.tree_jobs(), 1)
            self.assertEqual(kit_tree.tree_jobs(3), 3)
            os.environ[kit_tree.TREE_JOBS_ENV] = "0"
            with self.assertRaises(ValueError):
                kit_tree.tree_jobs()
        finally:
            os.environ.pop(kit_tree.TREE_JOBS_ENV, None)
            if saved is not None:
                os.environ[kit_tree.TREE_JOBS_ENV] = saved


class Handle:
    def __init__(self, found):
        self.found = found

    def result(self):
        return self.found

    def close(self):
        pass


class RaisingBoxes(BoxGeometry):
    """BoxGeometry whose sweep of a named step raises ``raising[step]``."""

    raising: dict = {}

    def sweep(self, condition, moving, obstacles):
        for step, error in self.raising.items():
            if condition["id"].startswith(step):
                raise error
        return super().sweep(condition, moving, obstacles)


BoxGeometry = RaisingBoxes


class SplittingBoxes(BoxGeometry):
    """BoxGeometry whose other process is a fresh BoxGeometry of the same
    layout here, its entries passed through JSON as a process's are."""

    def __init__(self, layout=None, **options):
        super().__init__(layout, **options)
        self.layout_given, self.options, self.started = layout, options, []
        self.raising = {}

    def start_steps(self, worker, steps, nozzle):
        self.started.append(list(steps))
        other = BoxGeometry(self.layout_given, **self.options)
        other.raising = self.raising
        found, error = kit_tree.run_steps(kit_tree.Plan(sealed_kit()), other, worker, steps, nozzle)
        return Handle((json.loads(json.dumps(found)), error))


def report_bytes(report):
    return json.dumps(report, indent=1, sort_keys=True)


class MergeOrderTest(unittest.TestCase):
    def both(self, layout=None, **options):
        # The cabinet's three steps: S01 and S02 here, S03 in the other process.
        plan = kit_tree.Plan(sealed_kit())
        serial = kit_tree.check_component(plan, BoxGeometry(layout, **options), "cabinet", 0.4, jobs=1)
        split = SplittingBoxes(layout, **options)
        parallel = kit_tree.check_component(plan, split, "cabinet", 0.4, jobs=2)
        self.assertEqual(split.started, [["S03-hang-door"]])
        return serial, parallel, split

    def test_a_passing_kit_gives_the_serial_report(self):
        serial, parallel, split = self.both()
        self.assertTrue(split.started, "nothing ran in the other process")
        self.assertEqual(report_bytes(parallel), report_bytes(serial))
        self.assertEqual(kit_tree.summarise(serial)["verdict"], "PASS")

    def test_failures_keep_their_serial_order(self):
        # The jar blocked by the carcass, and the door's joint at an angle.
        layout = replace(copy.deepcopy(LAYOUT), "cabinet", "P02-jar", box((45, 37, 20), (50, 43, 27)))
        door = LAYOUT[("cabinet", 1)][3][1]
        serial, parallel, split = self.both(layout, nonparallel={door: "a flat joint face at 30 deg"})
        self.assertTrue(split.started)
        self.assertGreaterEqual(len(serial["failures"]), 2)
        self.assertEqual(report_bytes(parallel), report_bytes(serial))

    def test_each_component_and_the_steps_across_them_split_alike(self):
        plan = kit_tree.Plan(sealed_kit())
        for role in sorted(plan.component_parts):
            serial = kit_tree.check_component(plan, BoxGeometry(), role, 0.4, jobs=1)
            parallel = kit_tree.check_component(plan, SplittingBoxes(), role, 0.4, jobs=2)
            self.assertEqual(report_bytes(parallel), report_bytes(serial), role)
        serial = kit_tree.check_assembly(plan, BoxGeometry(), 0.4, reconcile_all=True, jobs=1)
        parallel = kit_tree.check_assembly(plan, SplittingBoxes(), 0.4, reconcile_all=True, jobs=2)
        self.assertEqual(report_bytes(parallel), report_bytes(serial))

    def test_the_first_step_that_raises_is_raised_as_a_serial_run_raises_it(self):
        plan = kit_tree.Plan(sealed_kit())
        # S03 (the other process) raises a KeyError; S01 (here) a ValueError.
        for raising, expected in (({"S03-hang-door": KeyError("door")}, KeyError),
                                  ({"S03-hang-door": KeyError("door"), "S01-cabinet-shelf": ValueError("jar")},
                                   ValueError)):
            serial = BoxGeometry()
            serial.raising = raising
            with self.assertRaises(expected) as alone:
                kit_tree.check_component(plan, serial, "cabinet", 0.4, jobs=1)
            split = SplittingBoxes()
            split.raising = raising
            with self.assertRaises(expected) as together:
                kit_tree.check_component(plan, split, "cabinet", 0.4, jobs=2)
            self.assertEqual(str(together.exception), str(alone.exception))
        custom = kit_tree._rebuilt({"step": "S03", "type": "StdFail_NotDone", "message": "BRep_API: not done"})
        self.assertEqual((type(custom).__name__, str(custom)), ("StdFail_NotDone", "BRep_API: not done"))

    def test_a_backend_that_cannot_start_a_process_runs_every_step_here(self):
        plan = kit_tree.Plan(sealed_kit())
        report = kit_tree.summarise(kit_tree.check_assembly(plan, BoxGeometry(), 0.4, jobs=2))
        self.assertEqual(report["verdict"], "PASS")


PART = '''
from build123d import Box, Color, Compound, Pos

OAK = Color(0xb5 / 255, 0x83 / 255, 0x4f / 255)
PLACES = {places!r}


def gen_step():
    bodies = []
    for label, (x, y, z, w, d, h) in PLACES.items():
        body = Pos(x + w / 2, y + d / 2, z + h / 2) * Box(w, d, h)
        body.label, body.color = label, OAK
        bodies.append(body)
    return Compound(children=bodies)


def assembly_pose(shape, pose):
    return shape
'''


class RealProcessTest(unittest.TestCase):
    """The command line on real build123d solids: --jobs 1 and --jobs 2
    print the same report."""

    def setUp(self):
        try:
            import build123d  # noqa: F401
        except ImportError:                                   # pragma: no cover
            self.skipTest("build123d")
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.project = Path(temporary.name)
        places = {
            "A01-base": (0, 0, 0, 60, 60, 5),
            "A02-post": (5, 5, 5, 10, 10, 20),
            "A03-post": (30, 5, 5, 10, 10, 20),
            "A04-lid": (0, 0, 25, 60, 20, 3),
            "A05-peg": (45, 40, 5, 6, 6, 12),
            "A06-blocked": (4, 4, 3, 12, 12, 30),
        }
        (self.project / "part_block.step.py").write_text(textwrap.dedent(PART.format(places=places)))

        def step(sid, base, moving, press=None, direction=(0, 0, -1)):
            entry = {"id": moving, "direction": list(direction)}
            if press:
                entry["press_mm"] = press
            return {"id": sid, "output": sid, "count": 1, "joint": "peg-socket", "text": sid,
                    "inputs": [{"id": base}, entry]}

        kit = {
            "kind": kit_tree.KIT_KIND, "schema_version": kit_tree.INSTALL_SCHEMA, "pieces": [],
            "geometries": [{"id": "block", "count": 1, "wall_min_mm": 1.2}],
            "catalogue": {"filaments": {"oak": {"hex": "#b5834f"}}, "bought_parts": {}},
            "assembly_tree": {
                "parts": [{"id": part, "name": part, "filament": "oak"} for part in places],
                "steps": [step("S01-post", "A01-base", "A02-post"),
                          step("S02-post", "S01-post", "A03-post", press=0.1),
                          step("S03-peg", "S02-post", "A05-peg"),
                          step("S04-lid", "S03-peg", "A04-lid"),
                          step("S05-blocked", "S04-lid", "A06-blocked")],
                "components": [{"geometry": "block", "parts": list(places)}],
            },
        }
        (self.project / "tree").mkdir()
        (self.project / "tree" / "kit.json").write_text(json.dumps(kit))
        plan = kit_tree.Plan(kit)
        items = plan.steps_in("block")
        self.assertGreater(len(kit_tree.split_steps([kit_tree.step_weight(plan, "block", item)
                                                     for item in items], 2)), 1)

    def run_tree(self, *flags):
        env = {key: value for key, value in os.environ.items() if key != kit_tree.TREE_JOBS_ENV}
        env["WORKSHOP_TIMING_LEDGER"] = "off"
        done = subprocess.run([sys.executable, str(TOOL), str(self.project), "--component", "block", "--json",
                               *flags], capture_output=True, text=True, timeout=900, env=env)
        return done.returncode, done.stdout

    def test_serial_and_two_processes_print_the_same_report(self):
        serial = self.run_tree("--serial")
        parallel = self.run_tree("--jobs", "2")
        self.assertEqual(parallel, serial)
        report = json.loads(serial[1].splitlines()[-1])
        self.assertEqual(serial[0], 1, serial[1])
        self.assertTrue(any("A06-blocked" in failure for failure in report["failures"]), report["failures"])
        self.assertTrue(report["presses"], "the press input was not checked")
        self.assertEqual(self.run_tree(), serial)   # the default splits too


if __name__ == "__main__":
    unittest.main()
