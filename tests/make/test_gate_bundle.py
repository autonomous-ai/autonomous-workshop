"""One Part's print gates in one process (2026-12-01): make_round runs
check_thickness, check_overhang and check_mesh on a target in one
gate_bundle.py process, and each gate's CompletedProcess and log are the
ones its own process gives: stdout and stderr (a C library's writes
included), exit status, failure descriptor and time allowance."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest import mock

from tests.make.test_make_round import load_module

GATES = ("thickness", "overhang", "mesh")

# A stand-in gate: it does what the target's JSON says for this gate. It
# imports a library beside it, as the real gates import printlib.
FAKE_GATE = '''#!/usr/bin/env python3
import json, os, sys, time
import fakelib

NAME = os.path.basename(__file__).removeprefix("check_")
print("loaded", NAME, file=sys.stderr)


def main():
    plan = json.loads(open(sys.argv[1]).read()).get(NAME, {})
    print("%s on %s args %s" % (NAME, os.path.basename(sys.argv[1]), " ".join(sys.argv[2:])))
    os.write(1, ("raw %s\\n" % fakelib.TAG).encode())
    sys.stdout.flush()
    if plan.get("failure"):
        os.write(int(os.environ["WORKSHOP_GEOMETRY_FAILURE_FD"]), b"F")
    if plan.get("err"):
        print(plan["err"], file=sys.stderr)
    if plan.get("sleep"):
        time.sleep(plan["sleep"])
    if plan.get("crash"):
        raise RuntimeError("boom in " + NAME)
    if "sysexit" in plan:
        sys.exit(plan["sysexit"])
    if "--report" in sys.argv:
        open(sys.argv[sys.argv.index("--report") + 1], "w").write("# %s report\\n" % NAME)
    return plan.get("exit", 0)


if __name__ == "__main__":
    sys.exit(main())
'''


def timeless(log: str) -> str:
    return re.sub(r"^\(\d+\.\ds, ", "(", log, count=1, flags=re.M)


class Fixture:
    def __init__(self, test):
        temporary = tempfile.TemporaryDirectory()
        test.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.cad = self.root / "cad"
        self.cad.mkdir()
        (self.cad / "fakelib.py").write_text('TAG = "fake"\n')
        for gate in GATES:
            (self.cad / ("check_" + gate)).write_text(FAKE_GATE)
        self.project = self.root / "project"
        self.project.mkdir()
        self.out = self.root / "out"
        self.out.mkdir()

    def jobs(self, plan: dict, target="part_x.step.py", tag="a", env=None):
        path = self.project / target
        path.write_text(json.dumps(plan))
        jobs = []
        for gate in GATES:
            extra = ["--report", str(self.out / ("%s-%s.md" % (gate, tag)))] if gate != "mesh" else ["--bed", "256"]
            job = {"command": [sys.executable, str(self.cad / ("check_" + gate)), str(path), *extra],
                   "cwd": self.project, "log": self.out / ("%s-%s.log" % (gate, tag)),
                   "extra_env": env if env is not None else {"WORKSHOP_BREP_BUNDLE": str(self.root / "kept")}}
            jobs.append(job)
        return jobs


class GateBundleTest(unittest.TestCase):
    def setUp(self):
        self.fixture = Fixture(self)

    def compare(self, plan, environ=None, crash=False):
        module = load_module()
        with mock.patch.dict(os.environ, environ or {}):
            alone = [module.run(**job) for job in self.fixture.jobs(plan, tag="alone")]
            alone_logs = [timeless(job["log"].read_text()) for job in self.fixture.jobs(plan, tag="alone")]
            module = load_module()
            bundled = module.run_gate_bundle(self.fixture.jobs(plan, tag="one"))
            one_logs = [timeless(job["log"].read_text()) for job in self.fixture.jobs(plan, tag="one")]
        for gate, a, b, log_a, log_b in zip(GATES, alone, bundled, alone_logs, one_logs):
            self.assertEqual(b.returncode, a.returncode, gate)
            self.assertEqual(b.stdout.replace("-one.md", "-alone.md"), a.stdout, gate)
            if crash and gate in plan and plan[gate].get("crash"):
                self.assertEqual(b.stderr.splitlines()[-1], a.stderr.splitlines()[-1], gate)
            else:
                self.assertEqual(b.stderr, a.stderr, gate)
                self.assertEqual(log_b.replace("-one.", "-alone."), log_a, gate)
        for gate in ("thickness", "overhang"):
            self.assertEqual((self.fixture.out / ("%s-one.md" % gate)).is_file(),
                             (self.fixture.out / ("%s-alone.md" % gate)).is_file())
        return alone, bundled

    def test_passing_gates_give_their_own_output_and_status(self):
        alone, bundled = self.compare({})
        self.assertEqual([done.returncode for done in bundled], [0, 0, 0])
        self.assertIn("raw fake\n", bundled[2].stdout)
        self.assertEqual(bundled[1].stderr, "loaded overhang\n")

    def test_each_gate_keeps_its_own_failure_status_and_stderr(self):
        _alone, bundled = self.compare({"thickness": {"exit": 1, "err": "thin wall"},
                                        "overhang": {"sysexit": 4}, "mesh": {"sysexit": "bad bed"}})
        self.assertEqual([done.returncode for done in bundled], [1, 4, 1])

    def test_a_crash_is_exit_1_with_its_traceback_and_the_next_gate_still_runs(self):
        _alone, bundled = self.compare({"overhang": {"crash": True}}, crash=True)
        self.assertEqual([done.returncode for done in bundled], [0, 1, 0])
        self.assertIn("RuntimeError: boom in overhang", bundled[1].stderr)

    def test_a_gate_past_its_time_is_ended_and_the_rest_run_in_a_fresh_process(self):
        plan = {"thickness": {"sleep": 30}, "overhang": {"failure": True, "sleep": 30}, "mesh": {"exit": 1}}
        _alone, bundled = self.compare(plan, {"WORKSHOP_GEOMETRY_OPERATION_TIMEOUT": "2"})
        # Cancelled with no measured failure: 3; with one already measured: 124.
        self.assertEqual([done.returncode for done in bundled], [3, 124, 1])

    def test_an_exhausted_allowance_runs_nothing(self):
        module = load_module()
        jobs = self.fixture.jobs({})
        module._GEOMETRY_DEADLINES[str(self.fixture.project)] = 0.0
        bundled = module.run_gate_bundle(jobs)
        self.assertEqual([(d.returncode, d.stderr) for d in bundled], [(3, "geometry time allowance exhausted")] * 3)

    def test_a_driver_that_cannot_start_fails_every_gate(self):
        module = load_module()
        jobs = self.fixture.jobs({})
        with mock.patch.object(module, "GATE_BUNDLE_SCRIPT", self.fixture.root / "missing.py"):
            bundled = module.run_gate_bundle(jobs)
        self.assertEqual([done.returncode for done in bundled], [1, 1, 1])
        self.assertIn("missing.py", bundled[0].stderr)


class GateUnitsTest(unittest.TestCase):
    def setUp(self):
        self.fixture = Fixture(self)

    def test_one_targets_gates_are_one_unit_and_every_other_job_its_own(self):
        module = load_module()
        a = self.fixture.jobs({}, "part_a.step.py", "a")
        b = self.fixture.jobs({}, "part_b.step.py", "b", env={"WORKSHOP_BREP_BUNDLE": "/x"})
        paper = {"command": [sys.executable, "check_print_pieces.py", "part_a.step.py"],
                 "cwd": self.fixture.project, "log": self.fixture.out / "paper.log"}
        timed = dict(a[0], timeout=5)
        # A Part built from source, not read from a kept build: a process each.
        source = self.fixture.jobs({}, "part_c.step.py", "c", env={})
        jobs = a + [paper] + b + [timed] + source
        self.assertEqual(module.job_units(jobs), [[0, 1, 2], [3], [4, 5, 6], [7], [8], [9], [10]])
        with mock.patch.dict(os.environ, {"MAKE_ROUND_GATE_BUNDLE": "0"}):
            self.assertEqual(module.job_units(jobs), [[i] for i in range(11)])

    def test_run_all_returns_every_result_in_the_order_given(self):
        module = load_module()
        a = self.fixture.jobs({"mesh": {"exit": 1}}, "part_a.step.py", "a")
        b = self.fixture.jobs({"thickness": {"exit": 1}}, "part_b.step.py", "b")
        other = {"command": [sys.executable, "-c", "print('other')"], "cwd": self.fixture.project,
                 "log": self.fixture.out / "other.log"}
        with mock.patch.dict(os.environ, {"MAKE_ROUND_JOBS": "2"}):
            done = module.run_all(a + [other] + b)
        self.assertEqual([d.returncode for d in done], [0, 0, 1, 0, 1, 0, 0])
        self.assertEqual(done[3].stdout, "other\n")
        self.assertIn("thickness on part_b.step.py", done[4].stdout)


PRINTABLE = '''
from build123d import Box, Pos

PRINTABLE = True


def gen_step():
    return Pos(0, 0, 4) * Box(20, 12, 8) - Pos(0, 0, 6) * Box(16, 8, 6)
'''


class RealGatesTest(unittest.TestCase):
    """The real gates on a small open box: the same stdout, reports and exit
    status alone and in one process."""

    def setUp(self):
        try:
            import build123d  # noqa: F401
        except ImportError:                                   # pragma: no cover
            self.skipTest("build123d")

    def test_the_real_gates_give_the_same_outputs_in_one_process(self):
        module = load_module()
        cad = module.Path(module.__file__).resolve().parents[2] / "cad" / "scripts"
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            project = root / "project"
            project.mkdir()
            entry = project / "part_box.step.py"
            entry.write_text(textwrap.dedent(PRINTABLE))
            kept = root / "kept"
            built = subprocess.run([sys.executable, str(cad / "brepbundle.py"), "build", str(entry), "--out",
                                    str(kept)], cwd=project, capture_output=True, text=True, timeout=600)
            self.assertEqual(built.returncode, 0, built.stderr)
            identity = json.loads(built.stdout.splitlines()[-1])["brepBundle"]["identity"]
            env = {"PYTHONDONTWRITEBYTECODE": "1", **module.brep_env(kept, identity)}
            results = {}
            for tag in ("alone", "one"):
                out = root / tag
                out.mkdir()
                jobs = [{"command": [sys.executable, str(cad / "check_thickness"), str(entry), "--nozzle", "0.4",
                                     "--report", str(out / "thickness.md")], "cwd": project, "log": out / "t.log",
                         "extra_env": env},
                        {"command": [sys.executable, str(cad / "check_overhang"), str(entry), "--angle", "45.0",
                                     "--report", str(out / "overhang.md")], "cwd": project, "log": out / "o.log",
                         "extra_env": env},
                        {"command": [sys.executable, str(cad / "check_mesh"), str(entry), "--bed", "256x256x256"],
                         "cwd": project, "log": out / "m.log", "extra_env": env}]
                self.assertEqual(module.job_units(jobs), [[0, 1, 2]])
                done = [module.run(**job) for job in jobs] if tag == "alone" else module.run_gate_bundle(jobs)
                for d in done:
                    self.assertIn("read part_box.step.py base identity %s" % identity, d.stderr)
                results[tag] = ([(d.returncode, d.stdout.replace(str(out), "OUT")) for d in done],
                                [(out / name).read_text().replace(str(out), "OUT")
                                 for name in ("thickness.md", "overhang.md")])
            self.assertEqual(results["one"], results["alone"])
            self.assertEqual([code for code, _ in results["one"][0]], [0, 0, 0], results["one"][0])


if __name__ == "__main__":
    unittest.main()
