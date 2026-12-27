"""check_layout ignores Compound container labels and names counted labels (#172)."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

CHECK_LAYOUT = (
    Path(__file__).resolve().parents[2]
    / "src"
    / "workshop"
    / "make"
    / "skills"
    / "cad"
    / "scripts"
    / "check_layout"
)


def run_layout(project: Path) -> dict:
    done = subprocess.run(
        [sys.executable, str(CHECK_LAYOUT), str(project), "--json"],
        capture_output=True,
        text=True,
        check=False,
    )
    return {"returncode": done.returncode, "report": json.loads(done.stdout)}


def unsplit(result: dict) -> list:
    report = result["report"]
    findings = report.get("findings", report) if isinstance(report, dict) else report
    return [item for item in findings if item.get("rule") == "unsplit-entry"]


class NamedPartsCompoundLabelTest(unittest.TestCase):
    def setUp(self):
        self.project = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.project)

    def test_compound_keyword_label_is_not_counted(self):
        (self.project / "sample.step.py").write_text(
            "def gen_step():\n"
            "    a = Box(1, 1, 1)\n"
            '    a.label = "part_a"\n'
            "    b = Box(1, 1, 1)\n"
            '    b.label = "part_b"\n'
            '    return Compound(children=[a, b], label="sample_compound")\n',
            encoding="utf-8",
        )
        result = run_layout(self.project)
        self.assertEqual(unsplit(result), [])
        self.assertEqual(result["returncode"], 0)

    def test_qualified_compound_keyword_label_is_not_counted(self):
        (self.project / "sample.step.py").write_text(
            "def gen_step():\n"
            "    return build123d.Compound(\n"
            '        children=[Box(1, 1, 1, label="part_a"), Box(1, 1, 1, label="part_b")],\n'
            '        label="sample_compound",\n'
            "    )\n",
            encoding="utf-8",
        )
        result = run_layout(self.project)
        self.assertEqual(unsplit(result), [])
        self.assertEqual(result["returncode"], 0)

    def test_compound_attribute_label_is_not_counted(self):
        (self.project / "sample.step.py").write_text(
            "def gen_step():\n"
            "    a = Box(1, 1, 1)\n"
            '    a.label = "part_a"\n'
            "    b = Box(1, 1, 1)\n"
            '    b.label = "part_b"\n'
            "    sample = Compound(children=[a, b])\n"
            '    sample.label = "sample_compound"\n'
            "    return sample\n",
            encoding="utf-8",
        )
        result = run_layout(self.project)
        self.assertEqual(unsplit(result), [])
        self.assertEqual(result["returncode"], 0)

    def test_three_real_parts_still_refused_and_names_labels(self):
        (self.project / "three_parts.step.py").write_text(
            "def gen_step():\n"
            '    a = Box(1, 1, 1, label="alpha")\n'
            '    b = Box(1, 1, 1, label="beta")\n'
            '    c = Box(1, 1, 1, label="gamma")\n'
            '    return Compound(children=[a, b, c], label="wrapper")\n',
            encoding="utf-8",
        )
        result = run_layout(self.project)
        hits = unsplit(result)
        self.assertEqual(len(hits), 1)
        self.assertEqual(result["returncode"], 1)
        self.assertEqual(hits[0]["namedParts"], 3)
        detail = hits[0]["detail"]
        self.assertIn("alpha", detail)
        self.assertIn("beta", detail)
        self.assertIn("gamma", detail)
        self.assertNotIn("wrapper", detail)

    def test_empty_and_no_labels_remain_valid(self):
        (self.project / "simple.step.py").write_text(
            "def gen_step():\n"
            "    return Box(1, 1, 1)\n",
            encoding="utf-8",
        )
        result = run_layout(self.project)
        self.assertEqual(unsplit(result), [])
        self.assertEqual(result["returncode"], 0)


if __name__ == "__main__":
    unittest.main()
