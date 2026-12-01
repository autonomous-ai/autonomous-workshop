"""The seal fails fast and runs a kit's tree checks last (Kyoto kit, 2026-12-01).

The Kyoto kit's seals each met one defect 4 to 8 hours in: an overhang
in the print gates (r10), a STEP whose bytes changed between two builds
(r11), a render (r12), a library changed under a running seal (r13) and a
seed above the wish's size limit (r14), each after the 3.8 h tree check of
its one Component. Contract: `seal_proof.py seal` and `preflight` run every
check they ran before, with the same verdicts, in this order: the prechecks
(the library byte check, the seed size limits on the STEPs make_round
built, the spec files), a second cold build compared byte for byte, the
contract image renders, the batch's cheap gates (check_layout among them),
every Component's print gates, final verification (the seal only), and
last each kit Component's `kit_tree.py --component`. A failure before it
refuses the seal without starting the tree. The tools are pinned when the
seal starts (the repo HEAD, the skills' LOCK.json, make_round, the library,
the batch and seal_proof) and a seal or preflight whose tools changed
before it finishes is refused, writing no approval."""

from __future__ import annotations

import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests.skills import test_seal_proof as seal_tests
from tests.skills import test_seal_proof_fail_fast as fail_fast
from workshop.make import seeded_batch
from workshop.wish import seed as seed_module
# Imported before any test patches a limit: it binds the seed's limits once.
from workshop.workflow import agent_run  # noqa: F401


def layer_of(argv) -> str:
    joined = " ".join(argv)
    for name, fragment in (("tree", "kit_tree.py"), ("project", "--dry-run"), ("helpers", "--shared-helpers"),
                           ("preflight", "--preflight-only"), ("print-gates", "--print-gates-only"),
                           ("final", "--print-gates"), ("package", "seeded_package")):
        if fragment in joined:
            return name
    return joined


class SealTreeLastTest(unittest.TestCase):
    _record = seal_tests.SealProofTest._record
    _seal = seal_tests.SealProofTest._seal
    _preflight = fail_fast.SealFailFastTest._preflight
    _spec_tool = seal_tests.SealProofTest._spec_tool
    _final_inputs = seal_tests.SealProofTest._final_inputs
    _render_runner = seal_tests.SealProofTest._render_runner

    def setUp(self):
        seal_tests.SealProofTest.setUp(self)
        # The fixture's one Component as a kit Component with three printed
        # Parts and a tree of 188 insertions, 128 of them pressed.
        for name, value in (("kit_printed_parts", {"body": 3}),
                            ("kit_tree_loads", {"body": {"insertions": 188, "presses": 128}})):
            patcher = mock.patch.object(seeded_batch, name, return_value=value)
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = mock.patch.object(seed_module, "contract_geometry_ids", return_value=("body",))
        patcher.start()
        self.addCleanup(patcher.stop)

    def order(self):
        return [layer_of(argv) for argv in self.batch_calls]

    def tree_runs(self):
        return [argv for argv in self.batch_calls if layer_of(argv) == "tree"]

    def record(self, name="measure/seeded-batch.json"):
        return {item["id"]: item for item in json.loads((self.proof / name).read_text())["steps"]}

    # -- order -------------------------------------------------------------

    def test_the_seal_runs_the_tree_last_and_everything_before_it(self):
        self.assertEqual(self._seal(), 0, self.stderr)
        self.assertEqual(self.order(), ["project", "helpers", "preflight", "print-gates", "final", "tree"])
        (tree,) = self.tree_runs()
        self.assertEqual(tree[2:], [str(self.proof), "--component", "body", "--nozzle", "0.4", "--json"])
        self.assertEqual(self.record()["tree:body"]["status"], "pass")
        self.assertEqual(self.identity_calls, [False, True], "a second, cold build before the batch")

    def test_the_preflight_runs_the_print_gates_then_the_tree(self):
        self.assertEqual(self._preflight(), 0, self.stderr)
        self.assertEqual(self.order(), ["project", "helpers", "preflight", "print-gates", "tree"])
        self.assertFalse((self.proof / "APPROVAL.json").exists())

    def test_the_tree_keeps_its_deadline_and_command(self):
        inputs = seeded_batch.PlanInputs(
            project=self.proof, python="/py", skills_root=self.module.MAKE_SKILLS, contract_path=self.contract,
            roles=("body",), nozzle=0.4, printed_parts={"body": 3},
            tree_loads={"body": {"insertions": 188, "presses": 128}})
        (tree,) = [step for step in seeded_batch.design_plan(inputs) if step.id == "tree:body"]
        self.assertEqual(tree.layer, "tree")
        self.assertEqual(seeded_batch.LAYERS[-1], "tree")
        self.assertEqual(tree.deadline_s, seeded_batch.tree_seconds(inputs, "body")
                         + seeded_batch.FINAL_REPORT_MARGIN_S)
        self.assertNotIn("tree", [step.layer for step in seeded_batch.run_plan(
            seeded_batch.PlanInputs(
                project=Path("/run/artifacts/make/r0001/product/cad"), python="/py",
                skills_root=Path("/run/.agents/skills"), contract_path=Path("/run/WISH.json"), roles=("body",),
                nozzle=0.4, concept_sha256="c" * 64, finalizer=("/py", "stage_proposal.py"),
                printed_parts={"body": 3}),
            run_root=Path("/run"), product_root=Path("/run/artifacts/make/r0001/product"),
            source=Path("/run/seed"))], "a run's batch has no tree layer step")

    # -- the fast tier refuses before the tree --------------------------------

    def refused_before_the_tree(self, run, words):
        self.batch_calls = []
        self.identity_calls = []
        self.assertEqual(run(), 1, "%s passed" % run.__name__)
        self.assertIn(words, self.stderr)
        self.assertEqual(self.tree_runs(), [], "the tree was not started")
        self.assertFalse((self.proof / "APPROVAL.json").exists())

    def test_a_seed_too_big_refuses_before_the_tree(self):
        step = (self.proof / "part_body.step").stat().st_size
        for run in (self._seal, self._preflight):
            with self.subTest(run.__name__), mock.patch.object(seed_module, "MAX_SEED_FILE_BYTES", step - 1):
                self.refused_before_the_tree(run, "a seeded run would refuse this Proof's seed")
                self.assertEqual(self.batch_calls, [])

    def test_a_step_that_is_not_byte_identical_refuses_before_the_tree(self):
        first = seal_tests.SealProofTest._record

        def builds(test, proof, contract, cold=False):
            record = first(test, proof, contract, cold)
            if cold:
                record["components"]["body"]["step_sha256"] = "f" * 64
            return record

        for run in (self._seal, self._preflight):
            with self.subTest(run.__name__), mock.patch.object(SealTreeLastTest, "_record", builds):
                self.refused_before_the_tree(run, "two builds of the same sources wrote different bytes")
                self.assertIn("part_body.step's step_sha256", self.stderr)
                self.assertEqual(self.identity_calls, [False, True])
                self.assertEqual(self.batch_calls, [], "refused before the renders and the batch")
                self.assertFalse(getattr(self, "render_calls", []))

    def test_a_library_drift_refuses_before_the_tree(self):
        installed = self.proof / "features/print_details.py"
        installed.write_bytes(installed.read_bytes() + b"\n# edited in place\n")
        for run in (self._seal, self._preflight):
            with self.subTest(run.__name__):
                self.refused_before_the_tree(run, "features/print_details.py differs from the library")
                self.assertEqual(self.batch_calls, [])

    def test_a_batch_failure_before_the_tree_skips_it(self):
        from workshop.make.seeded_batch import RunResult

        failures = {
            "--preflight-only": "check_layout: oversized-library features/print_details.py",
            "--print-gates-only": "print gates: L19-machiya-front overhang 52 deg over 45",
        }
        for fragment, words in failures.items():
            for run, record in ((self._seal, "measure/seeded-batch.json"),
                                (self._preflight, "measure/seal-preflight.json")):
                with self.subTest(fragment=fragment, command=run.__name__):
                    self.batch_exit = {fragment: RunResult(1, words)}
                    self.refused_before_the_tree(run, words)
                    self.assertEqual(self.record(record)["tree:body"]["status"], "skipped")
        self.batch_exit = {}

    def test_a_render_that_fails_refuses_before_the_tree(self):
        self.design_contract = {"references": [{"file": "body.png", "shows": "geometry:body",
                                                "camera": [30, 20]}]}
        shutil.copyfile(Path(seal_tests.__file__), self.design / "body.png")
        self.render_exit = 1
        with mock.patch.object(self.module, "check_seed_inputs", return_value={}):
            self.refused_before_the_tree(self._seal, "could not render")
        self.assertEqual(self.batch_calls, [])

    # -- the seal runs from a snapshot of its tools ------------------------

    def test_a_pinned_seal_records_its_snapshot(self):
        self.assertEqual(self._seal(), 0, self.stderr)
        record = json.loads((self.proof / self.module.TOOLS_RECORD).read_text())
        self.assertEqual(record["root"], str(self.module.ROOT))
        self.assertNotIn(self.module.TOOLS_RECORD.as_posix(), json.loads(
            (self.proof / "APPROVAL.json").read_text())["manifest"], "evidence, not part of the seed")

    def test_an_unpinned_seal_or_preflight_runs_again_from_the_snapshot(self):
        home = self.root / "home"
        for command in ("seal", "preflight"):
            with self.subTest(command), mock.patch.dict("os.environ", {"WORKSHOP_HOME": str(home)}), \
                    mock.patch.object(self.module.os, "execve", side_effect=SystemExit(7)) as execve:
                self.module.os.environ.pop(self.module.TOOLS_ENV, None)
                with self.assertRaises(SystemExit):
                    self.module.main([command, str(self.proof), "--contract", str(self.contract)])
            program, argv, env = execve.call_args.args
            pin = json.loads(env[self.module.TOOLS_ENV])
            snapshot = Path(pin["root"])
            self.assertEqual(snapshot.parent, home / "seal-tools")
            self.assertEqual(snapshot.name, pin["tools_sha256"])
            self.assertEqual(argv[1:], [str(snapshot / self.module.SELF), command, str(self.proof),
                                        "--contract", str(self.contract)])
            self.assertEqual(env["PYTHONPATH"].split(os.pathsep)[:2],
                             [str(snapshot / "src"), str(snapshot / self.module.CADGEN_SRC)])
            for name in (self.module.SELF, "src/workshop/make/seeded_batch.py",
                         "src/workshop/make/skills/make-round/scripts/make_round",
                         "src/workshop/make/skills/cad/scripts/render_review",
                         "src/workshop/make/skills/LOCK.json",
                         "src/workshop/make/skills/print-details/scripts/print_details.py",
                         ".agents/product-run/.agents/skills/autonomous-workshop/scripts/stage_proposal.py"):
                self.assertEqual((snapshot / name).read_bytes(), (self.module.ROOT / name).read_bytes(), name)
        self.assertEqual(len(list((home / "seal-tools").iterdir())), 1, "the same tools share one snapshot")

    def test_inputs_and_verify_run_in_place(self):
        with mock.patch.object(self.module, "run_pinned") as pinned:
            self.module.main(["verify", str(self.proof)])
        pinned.assert_not_called()

    def test_a_process_not_under_its_pin_refuses(self):
        other = json.dumps({"root": str(self.root / "elsewhere"), "tools_sha256": "t" * 64})
        with mock.patch.dict("os.environ", {self.module.TOOLS_ENV: other}):
            code = self.module.main(["preflight", str(self.proof), "--contract", str(self.contract),
                                     "--nozzle", "0.4"])
        self.assertEqual(code, 1)


class ToolSnapshotTest(unittest.TestCase):
    """A pull or an edit in the checkout after a seal started never reaches
    it: the seal reads only its snapshot."""

    def setUp(self):
        import subprocess

        self.module = seal_tests.load()
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.checkout = Path(temporary.name) / "checkout"
        self.home = Path(temporary.name) / "home"
        script = self.checkout / self.module.SELF
        script.parent.mkdir(parents=True)
        script.write_text("print('seal')\n")
        library = self.checkout / "src/workshop/make/skills/print-details/scripts/print_details.py"
        library.parent.mkdir(parents=True)
        library.write_text("VERSION = 1\n")
        (self.checkout / "src/workshop/make/skills/LOCK.json").write_text('{"skills": {}}\n')
        (self.checkout / "src/notes.pyc").write_bytes(b"cache")
        (self.checkout / ".gitignore").write_text("*.pyc\n")
        (self.checkout / "toys-spec").mkdir()
        (self.checkout / "toys-spec/big.step").write_text("not a tool")
        self.library = library
        for argv in (["init", "-q"], ["add", "-A"],
                     ["-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "-m", "tools"]):
            subprocess.run(["git", "-C", str(self.checkout), *argv], check=True, capture_output=True)

    def test_a_snapshot_is_the_checkouts_tools_read_only(self):
        pin = self.module.snapshot_tools(self.checkout, self.home)
        snapshot = Path(pin["root"])
        names = sorted(path.relative_to(snapshot).as_posix() for path in snapshot.rglob("*") if path.is_file())
        self.assertEqual(names, sorted([self.module.SELF, self.module.SNAPSHOT_MANIFEST,
                                        "src/workshop/make/skills/LOCK.json",
                                        "src/workshop/make/skills/print-details/scripts/print_details.py"]))
        self.assertFalse(os.access(snapshot / self.module.SELF, os.W_OK))
        manifest = json.loads((snapshot / self.module.SNAPSHOT_MANIFEST).read_text())
        self.assertEqual(manifest["files"][self.module.SELF], seal_tests.sha(snapshot / self.module.SELF),
                         "each file's own hash, for a future per-step key")
        self.assertEqual(len(pin["head"]), 40)
        self.assertFalse(pin["uncommitted"])

    def test_a_pull_after_the_snapshot_never_reaches_it(self):
        pin = self.module.snapshot_tools(self.checkout, self.home)
        snapshot = Path(pin["root"])
        self.library.write_text("VERSION = 2  # pulled mid-seal\n")
        self.assertEqual((snapshot / self.library.relative_to(self.checkout)).read_text(), "VERSION = 1\n")
        again = self.module.snapshot_tools(self.checkout, self.home)
        self.assertNotEqual(again["tools_sha256"], pin["tools_sha256"], "new tools, a new snapshot")
        self.assertTrue(again["uncommitted"], "an edit in the checkout is snapshotted and reported")
        self.assertTrue(snapshot.is_dir(), "the running seal's snapshot stays")

    def test_the_same_tools_reuse_one_snapshot_and_a_damaged_one_is_rebuilt(self):
        first = self.module.snapshot_tools(self.checkout, self.home)
        self.assertEqual(self.module.snapshot_tools(self.checkout, self.home), first)
        copied = Path(first["root"]) / self.library.relative_to(self.checkout)
        copied.chmod(0o644)
        copied.write_text("damaged\n")
        self.assertEqual(self.module.snapshot_tools(self.checkout, self.home)["root"], first["root"])
        self.assertEqual(copied.read_text(), "VERSION = 1\n")


class SnapshotRunTest(unittest.TestCase):
    def test_a_real_preflight_runs_from_its_snapshot(self):
        """End to end, no fake: the command reruns itself from the snapshot,
        imports the Workshop from it, and refuses a missing Proof there."""
        import subprocess
        import sys

        module = seal_tests.load()
        with tempfile.TemporaryDirectory() as temporary:
            env = {**os.environ, "WORKSHOP_HOME": temporary, "WORKSHOP_TIMING_LEDGER": "off"}
            env.pop(module.TOOLS_ENV, None)
            done = subprocess.run([sys.executable, str(module.ROOT / module.SELF), "preflight",
                                   str(Path(temporary) / "no-proof"), "--contract", "CONTRACT.md", "--nozzle", "0.4"],
                                  capture_output=True, text=True, env=env, timeout=600)
            (snapshot,) = list((Path(temporary) / "seal-tools").iterdir())
        self.assertEqual(done.returncode, 1, done.stderr)
        self.assertIn("running from a snapshot of the tools at %s" % snapshot, done.stdout)
        self.assertIn("no Proof directory at", done.stderr)


if __name__ == "__main__":
    unittest.main()
