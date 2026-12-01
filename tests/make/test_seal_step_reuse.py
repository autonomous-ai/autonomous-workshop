"""A seal reuses a step only while nothing it read changed (ADR 0098
amendment 2026-12-01, owner approval of 2026-12-01).

Contract: under a ``ReusePolicy`` each step runs traced
(``tool_trace_site/sitecustomize.py``), and its key binds its argv with the
tool root, Proof and contract as placeholders, its declared inputs, the
environment it reads, the interpreter's fingerprint and the bytes of every
tool and Proof file its processes read. A later batch reuses a recorded
pass only for a step kind proven deterministic, with an equal key, a
complete trace, its reports and outputs as the batch left them, and names
the run it came from. A failure is never reused.

These tests run real Python processes: the tools are small scripts in a
temporary tool root, so a seal's "worktree" can move and a "tool file" can
change, as #410 changed the STEP writer kit_print loads and kit_tree does
not."""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from workshop.make import seeded_batch, tool_trace
from workshop.make.seeded_batch import ReusePolicy, Step, run_batch

# A tool that loads the STEP writer, as kit_print does, and one that does not.
WRITER = "STEP_HEADER = 'ISO-10303-21; v1'\n"
PRINT_TOOL = """\
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent / "lib"))
import step_writer
project = Path(sys.argv[1])
source = (project / "part_body.step.py").read_text()
(project / "measure").mkdir(exist_ok=True)
(project / "measure" / "print.step").write_text(step_writer.STEP_HEADER + "\\n" + source)
print("print layout written")
sys.exit(int(sys.argv[2]) if len(sys.argv) > 2 else 0)
"""
TREE_TOOL = """\
import sys
from pathlib import Path
project = Path(sys.argv[1])
(project / "part_body.step.py").read_text()
(project / "measure").mkdir(exist_ok=True)
(project / "measure" / "tree.json").write_text('{"verdict": "PASS"}')
print("tree PASS")
"""
# A tool that starts a Python child the trace cannot follow.
HIDING_TOOL = """\
import subprocess, sys
subprocess.run([sys.executable, "-I", "{script}"], check=True)
"""


class TracedReuseTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.tools = self.worktree("worktree-a")
        self.project = self.root / "design-a" / "proof"
        self.project.mkdir(parents=True)
        (self.project / "part_body.step.py").write_text("def gen_step(): pass\n")
        self.contract = self.project.parent / "CONTRACT.md"
        self.contract.write_text("# Toy\n")
        environment = mock.patch.dict(os.environ, {"OMP_NUM_THREADS": "1", "WORKSHOP_TIMING_LEDGER": "off"})
        environment.start()
        self.addCleanup(environment.stop)

    def worktree(self, name):
        tools = self.root / name
        (tools / "tools/lib").mkdir(parents=True)
        (tools / "tools/kit_print.py").write_text(PRINT_TOOL)
        (tools / "tools/kit_tree.py").write_text(TREE_TOOL)
        (tools / "tools/lib/step_writer.py").write_text(WRITER)
        return tools

    def policy(self, tools=None, project=None, deterministic=seeded_batch.DETERMINISTIC_STEPS):
        tools = tools or self.tools
        project = project or self.project
        return ReusePolicy(roots={seeded_batch.TOOLS: tools}, contract=project.parent / "CONTRACT.md",
                           fingerprint={"python": sys.version}, deterministic=deterministic,
                           trace_root=self.root)

    def steps(self, tools=None, project=None, print_exit=0):
        tools, project = tools or self.tools, project or self.project
        return [
            Step("preflight", "preflight",
                 (sys.executable, str(tools / "tools/kit_print.py"), str(project), str(print_exit)),
                 inputs=(seeded_batch.SOURCES,)),
            Step("tree:body", "tree", (sys.executable, str(tools / "tools/kit_tree.py"), str(project)),
                 inputs=(seeded_batch.SOURCES,), reports=("measure/tree.json",)),
        ]

    def batch(self, *, previous=None, tools=None, project=None, print_exit=0, **policy):
        project = project or self.project
        return run_batch(self.steps(tools, project, print_exit), project, previous=previous,
                         record_path=project / seeded_batch.RECORD, plan_name="design",
                         policy=self.policy(tools, project, **policy))

    @staticmethod
    def statuses(record):
        return {item["id"]: item["status"] for item in record["steps"]}

    def test_a_traced_step_records_the_tool_files_it_loaded(self):
        record = self.batch()
        self.assertEqual(self.statuses(record), {"preflight": "pass", "tree:body": "pass"})
        steps = {item["id"]: item for item in record["steps"]}
        printing, tree = steps["preflight"]["closure"], steps["tree:body"]["closure"]
        self.assertTrue(printing["complete"] and tree["complete"])
        self.assertIn("<TOOLS>/tools/kit_print.py", printing["tools"])
        self.assertIn("<TOOLS>/tools/lib/step_writer.py", printing["tools"])
        self.assertIn("<TOOLS>/tools/kit_tree.py", tree["tools"])
        self.assertNotIn("<TOOLS>/tools/lib/step_writer.py", tree["tools"])
        self.assertIn("part_body.step.py", tree["project"])
        # What a step wrote is its output, never its key.
        self.assertEqual(set(steps["preflight"]["outputs"]), {"measure/print.step"})
        self.assertNotIn("measure/print.step", printing["project"])
        self.assertEqual(steps["preflight"]["argv"][1], str(self.tools / "tools/kit_print.py"))
        self.assertTrue(record["run_id"])

    def test_an_unchanged_proof_reuses_every_step_and_names_its_run(self):
        first = self.batch()
        second = self.batch(previous=first)
        self.assertEqual(self.statuses(second), {"preflight": "reused", "tree:body": "reused"})
        for item in second["steps"]:
            self.assertEqual(item["reused_from"], {"run": first["run_id"], "key": item["key"]})
        # A reuse of a reuse still names the run that ran it.
        third = self.batch(previous=second)
        self.assertEqual({item["reused_from"]["run"] for item in third["steps"]}, {first["run_id"]})

    def test_a_changed_tool_file_reruns_exactly_the_steps_that_load_it(self):
        """#410 changed the STEP writer: kit_print loads it, kit_tree does not."""
        first = self.batch()
        (self.tools / "tools/lib/step_writer.py").write_text("STEP_HEADER = 'ISO-10303-21; v2'\n")
        second = self.batch(previous=first)
        self.assertEqual(self.statuses(second), {"preflight": "pass", "tree:body": "reused"})
        keys = [{item["id"]: item["key"] for item in record["steps"]} for record in (first, second)]
        self.assertNotEqual(keys[0]["preflight"], keys[1]["preflight"])
        self.assertEqual(keys[0]["tree:body"], keys[1]["tree:body"])

    def test_the_key_holds_when_only_the_worktree_and_proof_paths_change(self):
        first = self.batch()
        moved_tools = self.worktree("worktree-b")
        moved = self.root / "elsewhere" / "proof"
        shutil.copytree(self.project.parent, moved.parent)
        record = json.loads((moved / seeded_batch.RECORD).read_text())
        second = self.batch(previous=record, tools=moved_tools, project=moved)
        self.assertEqual(self.statuses(second), {"preflight": "reused", "tree:body": "reused"})
        self.assertEqual([item["key"] for item in first["steps"]], [item["key"] for item in second["steps"]])
        # The same move with one tool byte changed is another key.
        (moved_tools / "tools/kit_tree.py").write_text(TREE_TOOL + "# moved\n")
        third = self.batch(previous=second, tools=moved_tools, project=moved)
        self.assertEqual(self.statuses(third), {"preflight": "reused", "tree:body": "pass"})

    def test_a_failure_is_never_reused(self):
        first = self.batch(print_exit=1)
        self.assertEqual(self.statuses(first)["preflight"], "check-failure")
        second = self.batch(previous=first, print_exit=1)
        self.assertEqual(self.statuses(second)["preflight"], "check-failure", "it ran again")
        self.assertNotIn("reused_from", second["steps"][0])

    def test_a_step_not_proven_deterministic_is_never_reused(self):
        first = self.batch()
        unproven = seeded_batch.DETERMINISTIC_STEPS - {"tree"}
        second = self.batch(previous=first, deterministic=unproven)
        self.assertEqual(self.statuses(second), {"preflight": "reused", "tree:body": "pass"})
        # And a kind no proof names is outside the set.
        self.assertNotIn("check-motion", seeded_batch.DETERMINISTIC_STEPS)

    def test_a_python_child_the_trace_cannot_follow_is_never_reused(self):
        hidden = self.tools / "tools/hidden.py"
        hidden.write_text("print('unseen')\n")
        (self.tools / "tools/kit_tree.py").write_text(HIDING_TOOL.format(script=hidden))
        first = self.batch()
        tree = {item["id"]: item for item in first["steps"]}["tree:body"]
        self.assertFalse(tree["closure"]["complete"])
        second = self.batch(previous=first)
        self.assertEqual(self.statuses(second)["tree:body"], "pass")

    def test_a_changed_output_or_report_reruns_the_step(self):
        first = self.batch()
        (self.project / "measure/print.step").write_text("edited by hand")
        (self.project / "measure/tree.json").write_text('{"verdict": "PASS", "note": 1}')
        second = self.batch(previous=first)
        self.assertEqual(self.statuses(second), {"preflight": "pass", "tree:body": "pass"})

    def test_a_changed_source_or_contract_reruns_what_reads_it(self):
        first = self.batch()
        (self.project / "part_body.step.py").write_text("def gen_step(): return 1\n")
        second = self.batch(previous=first)
        self.assertEqual(self.statuses(second), {"preflight": "pass", "tree:body": "pass"})
        self.contract.write_text("# Toy, amended\n")
        third = self.batch(previous=second)
        self.assertEqual(self.statuses(third), {"preflight": "pass", "tree:body": "pass"})

    def test_the_interpreter_fingerprint_and_fit_table_join_the_key(self):
        first = self.batch()
        policy = self.policy()
        changed = ReusePolicy(roots=policy.roots, contract=policy.contract, fingerprint={"python": "3.14"},
                              trace_root=self.root)
        second = run_batch(self.steps(), self.project, previous=first, policy=changed,
                           record_path=self.project / seeded_batch.RECORD)
        self.assertEqual(set(self.statuses(second).values()), {"pass"})
        with mock.patch.dict(os.environ, {"WORKSHOP_FIT_TABLE": "fits-legacy"}):
            third = self.batch(previous=second)
        self.assertEqual(set(self.statuses(third).values()), {"pass"})

    def test_the_latest_of_a_seal_and_its_preflight_record_is_reused(self):
        preflight = self.batch()
        seal = self.batch(previous=preflight)
        merged = seeded_batch._merged_passes([seal, preflight])
        self.assertEqual(merged["preflight"]["_run"], seal["run_id"])


class DeterminismProofTest(TracedReuseTest):
    """``seal_determinism.run_twice``: the two-run test a kind needs before
    it joins DETERMINISTIC_STEPS."""

    def test_a_step_that_writes_the_same_bytes_twice_is_proven(self):
        from workshop.make import seal_determinism

        result = seal_determinism.run_twice(self.steps(), self.project, self.policy())
        self.assertEqual({item["kind"]: item["deterministic"] for item in result.values()},
                         {"preflight": True, "tree": True})
        self.assertEqual(seal_determinism.proven_kinds({"steps": result}), {"preflight", "tree"})
        self.assertEqual([run["status"] for run in result["tree:body"]["runs"]], ["pass", "pass"])

    def test_a_step_that_writes_other_bytes_or_fails_is_not(self):
        from workshop.make import seal_determinism

        (self.tools / "tools/kit_tree.py").write_text(TREE_TOOL.replace(
            "'{\"verdict\": \"PASS\"}'", "__import__('os').urandom(8).hex()"))
        result = seal_determinism.run_twice(self.steps(print_exit=1), self.project, self.policy())
        self.assertFalse(result["tree:body"]["deterministic"])
        self.assertEqual(result["tree:body"]["differences"], ["measure/tree.json"])
        self.assertFalse(result["preflight"]["deterministic"], "a failure proves nothing")
        self.assertEqual(seal_determinism.proven_kinds({"steps": result}), set())

    def test_only_the_timings_a_step_records_about_itself_are_ignored(self):
        from workshop.make.seal_determinism import normalized

        report = ("# Verification pipeline record\n\n- Recorded: 2026-12-01T01:10:23+00:00\n"
                  "- Result: **PASS** (exit 0)\n- Elapsed: 4266.23 s\n\n| # | command | result | seconds |\n"
                  "| 2 | `check_layout .` | rc=0 | 1.17 |\n[verify_project] gen: rc=0 in 39.19s\n")
        later = report.replace("01:10:23", "05:00:00").replace("4266.23", "12.5").replace(
            "1.17", "0.98").replace("39.19s", "41.00s")
        self.assertEqual(normalized(report.encode(), "x.md"), normalized(later.encode(), "x.md"))
        self.assertNotEqual(normalized(report.encode(), "x.md"),
                            normalized(report.replace("rc=0 |", "rc=1 |").encode(), "x.md"))
        document = {"verdict": "PASS", "duration_s": 3.2, "parts": {"a": {"volume": 12.5, "seconds": 9}}}
        self.assertEqual(normalized(json.dumps(document).encode(), "s.json"),
                         normalized(json.dumps({**document, "duration_s": 7}).encode(), "s.json"))
        self.assertNotEqual(normalized(json.dumps(document).encode(), "s.json"),
                            normalized(json.dumps({**document, "parts": {"a": {"volume": 12.6, "seconds": 9}}})
                                       .encode(), "s.json"))
        self.assertEqual(normalized(b"STEP bytes 1.5 s", "x.step"), b"STEP bytes 1.5 s")

    def test_every_kind_a_seal_reuses_has_two_run_evidence(self):
        from workshop.make import seal_determinism

        folder = Path(seeded_batch.__file__).resolve().parents[3] / "docs/research/seal-determinism"
        proven = set()
        for path in sorted(folder.glob("*.json")):
            proven |= seal_determinism.proven_kinds(json.loads(path.read_text()))
        self.assertLessEqual(set(seeded_batch.DETERMINISTIC_STEPS), proven)


class CadCacheTest(unittest.TestCase):
    def test_content_keyed_caches_join_no_closure(self):
        """cadcache's ``.cache`` and ``__cadgen__`` are keyed by what they
        were built from; a cached B-rep is not a CAD input a kernel reads
        unseen, and a new one does not invalidate a pass."""
        with tempfile.TemporaryDirectory() as folder:
            project = Path(folder)
            for name in (".cache/cadcache/kitparts.build_item/base-1.brep", "__cadgen__/x.brep",
                         "bought.step"):
                (project / name).parent.mkdir(parents=True, exist_ok=True)
                (project / name).write_text("solid")
            self.assertEqual(tool_trace.project_cad_files(project), ["bought.step"])
            self.assertEqual(tool_trace.written_since(project, 0), {"bought.step": tool_trace.sha256_file(
                project / "bought.step")})


class TraceSiteTest(unittest.TestCase):
    def test_without_the_trace_variable_it_records_nothing(self):
        import subprocess

        with tempfile.TemporaryDirectory() as folder:
            env = {**os.environ, "PYTHONPATH": str(tool_trace.SITE_DIR)}
            env.pop(tool_trace.TRACE_ENV, None)
            done = subprocess.run([sys.executable, "-c", "import sitecustomize; print('ok')"], env=env,
                                  capture_output=True, text=True, cwd=folder)
            self.assertEqual(done.stdout.strip(), "ok")
            self.assertEqual(list(Path(folder).iterdir()), [])

    def test_unseen_spawns(self):
        python = sys.executable
        self.assertEqual(tool_trace.unseen_spawns([
            {"argv": [python, "tool.py"], "traced": True},
            {"argv": [python, "-s", "-P", "-c", "pass"], "traced": False},  # kit_kernel's child
            {"argv": ["git", "status"], "traced": False},
        ]), [])
        self.assertEqual(len(tool_trace.unseen_spawns([
            {"argv": [python, "tool.py"], "traced": False},
            {"argv": [python, "-I", "tool.py"], "traced": True},
            {"argv": [python, "-sE", "tool.py"], "traced": True},
        ])), 3)


if __name__ == "__main__":
    unittest.main()
