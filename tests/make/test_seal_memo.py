"""One seal batch runs each slow kit sub-check once (ADR 0098 amendment
2026-12-01).

Kyoto r14's seal ran `kit_sheets.py check` three times and
`check_landmarks.py`, `kit_tree.py --final`, `kit_print.py layout` and
`kit_manual.py` twice on the same bytes. Contract: while a seal batch names
its memo (`WORKSHOP_SEAL_MEMO`) and trace (`WORKSHOP_TOOL_TRACE`),
`verify_project` and `make_round` answer one of those commands from the
batch's earlier exit-0 run of the same command in the same directory, when
every Proof file that run wrote or read still has the bytes it left, and
hand the trace of that run to the batch's own; anything else runs. A
failure is never kept, and without the batch's variables every command
runs."""

from __future__ import annotations

import importlib.util
import json
import os
import runpy
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from workshop.make import tool_trace

from tests.make.test_make_round import load_module

SCRIPTS = Path(__file__).resolve().parents[2] / "src/workshop/make/skills/cad/scripts"

# A kit sub-check: counts its runs, reads the source, writes a report, and
# exits with the code the test sets in the source.
CHECK = """\
import sys
from pathlib import Path
count = Path(sys.argv[2]) / "runs.txt"
count.write_text(str(int(count.read_text()) + 1) if count.exists() else "1")
source = Path("part_body.step.py").read_text()
Path("measure").mkdir(exist_ok=True)
Path("measure/sheets.json").write_text('{"verdict": "PASS"}')
print('{"kind": "kit-sheets-report", "verdict": "PASS"}')
sys.exit(1 if "FAIL" in source else 0)
"""


def load_memo():
    spec = importlib.util.spec_from_file_location("seal_memo_test", SCRIPTS / "seal_memo.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class SealMemoTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.project = self.root / "proof"
        self.project.mkdir()
        (self.project / "part_body.step.py").write_text("def gen_step(): pass\n")
        self.tool = self.root / "tools" / "kit_sheets.py"
        self.tool.parent.mkdir()
        self.tool.write_text(CHECK)
        self.counter = self.root / "counter"
        self.counter.mkdir()
        self.memo = self.root / "memo"
        self.memo.mkdir()
        self.trace = self.root / "trace"
        self.trace.mkdir()
        self.env = {self.memo_env: str(self.memo), "WORKSHOP_TOOL_TRACE": str(self.trace),
                    "PYTHONPATH": str(tool_trace.SITE_DIR), "OMP_NUM_THREADS": "1"}
        cwd = os.getcwd()
        os.chdir(self.project)
        self.addCleanup(os.chdir, cwd)

    memo_env = "WORKSHOP_SEAL_MEMO"

    def runs(self):
        path = self.counter / "runs.txt"
        return int(path.read_text()) if path.exists() else 0

    def argv(self):
        return [sys.executable, str(self.tool), "check", str(self.counter)]

    def verify_project_runner(self):
        main = runpy.run_path(str(SCRIPTS / "verify_project"))["main"]
        runner = main.__globals__["Runner"](cwd=self.project, dry_run=False, verbose=False)
        runner.out = __import__("io").StringIO()
        return runner

    def test_verify_project_runs_a_repeated_check_once_per_batch(self):
        with mock.patch.dict(os.environ, self.env):
            runner = self.verify_project_runner()
            self.assertEqual(runner.command(self.argv()), 0)
            self.assertEqual(runner.command(self.argv()), 0)
        self.assertEqual(self.runs(), 1)
        self.assertIn("answered by this seal's earlier run", runner.out.getvalue())
        # The batch's trace holds the run the memo answered for, twice over.
        traced = [line for item in self.trace.glob("*.trace") for line in item.read_text().splitlines()]
        self.assertTrue(any(str(self.tool) in line for line in traced))
        self.assertGreaterEqual(len(list(self.trace.glob("memo-*.trace"))), 2)

    def test_make_round_answers_from_a_run_verify_project_made(self):
        """`make_round --print-gates-only` runs the Sheets check with the
        Proof's absolute path; verify_project with `.`: the same command."""
        module = load_module()
        with mock.patch.dict(os.environ, self.env):
            runner = self.verify_project_runner()
            runner.command([sys.executable, str(self.tool), "check", str(self.counter)])
            done = module.run([sys.executable, str(self.tool), "check", str(self.counter)], cwd=self.project,
                              log=self.root / "sheets.log")
        self.assertEqual((done.returncode, self.runs()), (0, 1))
        self.assertIn('"verdict": "PASS"', done.stdout)
        self.assertIn("seal_memo", (self.root / "sheets.log").read_text())

    def test_a_changed_input_or_output_runs_it_again(self):
        with mock.patch.dict(os.environ, self.env):
            runner = self.verify_project_runner()
            runner.command(self.argv())
            (self.project / "part_body.step.py").write_text("def gen_step(): return 2\n")
            runner.command(self.argv())
            self.assertEqual(self.runs(), 2, "a source it read changed")
            (self.project / "measure/sheets.json").write_text("{}")
            runner.command(self.argv())
            self.assertEqual(self.runs(), 3, "a file it wrote changed")
            (self.project / "part_extra.step").write_text("a CAD file a kernel reads unseen")
            runner.command(self.argv())
            self.assertEqual(self.runs(), 4)

    def test_a_failure_is_never_kept(self):
        (self.project / "part_body.step.py").write_text("FAIL = 1\n")
        with mock.patch.dict(os.environ, self.env):
            runner = self.verify_project_runner()
            self.assertEqual(runner.command(self.argv()), 1)
            self.assertEqual(runner.command(self.argv()), 1)
        self.assertEqual(self.runs(), 2)
        self.assertEqual(list(self.memo.glob("*.json")), [])

    def test_other_commands_and_runs_outside_a_batch_always_run(self):
        other = self.tool.with_name("check_mesh")
        other.write_text(CHECK)
        with mock.patch.dict(os.environ, self.env):
            runner = self.verify_project_runner()
            runner.command([sys.executable, str(other), "check", str(self.counter)])
            runner.command([sys.executable, str(other), "check", str(self.counter)])
        self.assertEqual(self.runs(), 2, "only the kit sub-checks a seal repeated are kept")
        outside = {name: value for name, value in self.env.items() if name != self.memo_env}
        with mock.patch.dict(os.environ, outside):
            os.environ.pop(self.memo_env, None)
            runner = self.verify_project_runner()
            runner.command(self.argv())
            runner.command(self.argv())
        self.assertEqual(self.runs(), 4)

    def test_another_environment_is_another_command(self):
        memo = load_memo()
        key = memo.memo_key(self.argv(), self.project, {"WORKSHOP_FIT_TABLE": "fits-2026-11-13"})
        self.assertNotEqual(key, memo.memo_key(self.argv(), self.project, {"WORKSHOP_FIT_TABLE": "fits-legacy"}))
        self.assertEqual(memo.memo_key([sys.executable, str(self.tool), "check", "."], self.project, {}),
                         memo.memo_key([sys.executable, str(self.tool), "check", str(self.project)], self.project, {}))

    def test_the_kept_tools_are_the_ones_a_seal_repeated(self):
        memo = load_memo()
        self.assertEqual(set(memo.MEMO_TOOLS),
                         {"check_landmarks.py", "kit_tree.py", "kit_sheets.py", "kit_print.py", "kit_manual.py"})
        self.assertTrue(memo.kept(["python", "/x/kit_tree.py", ".", "--final"]))
        self.assertFalse(memo.kept(["python", "/x/check_overhang", "part.step.py"]))


if __name__ == "__main__":
    unittest.main()
