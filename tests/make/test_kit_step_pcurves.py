"""A kit's two STEPs drop their pcurves only when that reads back the same
(Kyoto kit, 2026-11-30).

Kyoto's whole-kit STEPs were 201.7 MB (scene) and 270.9 MB (print, past
Factory's 256 MiB per file); written without pcurves they are 78.8 MB and
106.2 MB. A reader rebuilds a dropped pcurve, and on a sphere bounded by a
B-spline edge the rebuilt one can sit far off its edge (the beaver Proof:
0.13 mm). Contract: ``kit_print.py``'s ``kept_write`` writes a kit STEP
with and without pcurves and keeps the one without only when
``step_pcurves.judge`` reads it back with every face boundary within 1 µm
of its edge and every body within the host's printed-scene tolerance;
otherwise it keeps the write with pcurves, byte for byte the write as it
was. Either way it returns the ``step_writes`` record ``print.json``
carries; the kept bytes do not depend on the run. The host refuses a
malformed record and a ``no-pcurves`` file that holds a pcurve or a gap
over the limit. Every other STEP keeps cadgen's own rule. A Pack member may
be Factory's 256 MiB per file, no more."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

from workshop.artifacts import core
from workshop.artifacts.pack import validate_artifact_payload
from workshop.errors import ArtifactError, ContractError
from workshop.make import kit_print as host_kit_print
from workshop.make.kit_print import check_printed_scene, check_step_writes
from workshop.runtime.package_data import product_run_domain_skill_roots
from tests.make.test_bought_model import printed_box, write_scene

SCRIPTS = product_run_domain_skill_roots()["make-round"] / "scripts"


def load(name):
    spec = importlib.util.spec_from_file_location("%s_pcurves_test" % name, SCRIPTS / ("%s.py" % name))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


kit_print = load("kit_print")
step_pcurves = load("step_pcurves")


def two_spheres():
    """Spheres fused: each sphere face is bounded by their B-spline
    intersection, which a reader rebuilds 32 µm off (measured)."""

    from build123d import Pos, Sphere

    shape = Sphere(10) + Pos(9, 3, 2) * Sphere(7)
    shape.label = "spheres"
    return shape


def plane_only():
    from build123d import Box, Pos

    shape = Box(30, 20, 4) + Pos(0, 0, 6) * Box(10, 10, 8)
    shape.label = "plates"
    return shape


def drilled_plate():
    """Curved but safe: a cylinder rebuilds onto its own edge."""

    from build123d import Box, Cylinder, Pos

    shape = Box(30, 20, 4) - Pos(5, 0, 0) * Cylinder(3, 10) - Pos(-8, 2, 0) * Cylinder(2, 10)
    shape.label = "plate"
    return shape


def export(shape):
    from cadgen.step_export import export_build123d_step_file

    return lambda target, pcurves: export_build123d_step_file(shape, target, pcurves=pcurves)


class KeptWriteTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root)

    def kept(self, shape, name="kit.step"):
        path = self.root / "measure/kit" / name
        record = kit_print.kept_write(path, export(shape))
        return path, record

    def test_a_sphere_heavy_body_falls_back_to_the_pcurve_write(self):
        path, record = self.kept(two_spheres())
        self.assertEqual(record["write"], "pcurves")
        self.assertGreater(record["max_boundary_mm"], step_pcurves.BOUNDARY_LIMIT_MM)
        self.assertIn("from its edge, over the 0.001 mm limit", record["refused"])
        self.assertEqual(record["bodies"], 1)
        self.assertIn(b"PCURVE(", path.read_bytes())
        before = self.root / "before.step"
        export(two_spheres())(before, None)
        self.assertEqual(path.read_bytes(), before.read_bytes(), "the fallback is the write as it was")
        self.assertEqual([p.name for p in path.parent.iterdir()], ["kit.step"], "no temporary left")

    def test_a_plane_only_body_drops_the_pcurves(self):
        path, record = self.kept(plane_only())
        self.assertEqual(record, {"write": "no-pcurves", "max_boundary_mm": record["max_boundary_mm"],
                                  "bodies": 1})
        self.assertLessEqual(record["max_boundary_mm"], step_pcurves.BOUNDARY_LIMIT_MM)
        self.assertNotIn(b"PCURVE(", path.read_bytes())

    def test_a_curved_body_that_reads_back_the_same_drops_them_and_shrinks(self):
        path, record = self.kept(drilled_plate())
        self.assertEqual(record["write"], "no-pcurves")
        before = self.root / "before.step"
        export(drilled_plate())(before, None)
        self.assertIn(b"PCURVE(", before.read_bytes())
        self.assertNotIn(b"PCURVE(", path.read_bytes())
        self.assertLess(path.stat().st_size, before.stat().st_size)

    def test_the_judge_refuses_another_body(self):
        from build123d import Box

        a, b = self.root / "a.step", self.root / "b.step"
        export(plane_only())(a, None)
        other = Box(30, 20, 5)
        other.label = "plates"
        export(other)(b, False)
        verdict = step_pcurves.judge(a, b)
        self.assertFalse(verdict["ok"])
        self.assertIn("body plates", verdict["refused"])

    def test_every_other_step_keeps_cadgens_own_rule(self):
        a = self.root / "default.step"
        export(drilled_plate())(a, None)
        self.assertIn(b"PCURVE(", a.read_bytes())
        export(plane_only())(a, None)
        self.assertNotIn(b"PCURVE(", a.read_bytes())

    def test_the_kept_write_is_deterministic_across_processes(self):
        script = (
            "import hashlib, json, sys\n"
            "from pathlib import Path\n"
            "sys.path.insert(0, %r)\n"
            "from tests.make import test_kit_step_pcurves as t\n"
            "out = {}\n"
            "for name, shape in (('spheres', t.two_spheres()), ('plate', t.drilled_plate())):\n"
            "    path = Path(sys.argv[1]) / (name + '.step')\n"
            "    record = t.kit_print.kept_write(path, t.export(shape))\n"
            "    out[name] = [hashlib.sha256(path.read_bytes()).hexdigest(), record]\n"
            "print(json.dumps(out, sort_keys=True))\n" % str(Path(__file__).resolve().parents[2])
        )
        runs = []
        for index in range(2):
            target = self.root / ("run%d" % index)
            target.mkdir()
            done = subprocess.run([sys.executable, "-c", script, str(target)], capture_output=True, text=True,
                                  env={**os.environ, "OMP_NUM_THREADS": "1"}, timeout=600)
            self.assertEqual(done.returncode, 0, done.stderr[-2000:])
            runs.append(json.loads(done.stdout.strip().splitlines()[-1]))
        self.assertEqual(runs[0], runs[1])
        self.assertEqual(runs[0]["spheres"][1]["write"], "pcurves")
        self.assertEqual(runs[0]["plate"][1]["write"], "no-pcurves")


class PrintedSceneWriteTest(unittest.TestCase):
    def setUp(self):
        self.project = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.project)
        (self.project / "toy.step.py").write_text("def gen_step(): pass\n")
        self.scene = write_scene(self.project / "toy.step", [
            printed_box("T01-tray"), printed_box("T02-quay", at=(0.0, 0.0, 40.0))])
        (self.project / "measure").mkdir()
        (self.project / "measure/not-printed.json").write_text(json.dumps(
            {"kind": "kit-not-printed", "bodies": []}))

    def test_a_scene_with_nothing_removed_is_rewritten_without_pcurves_and_recorded(self):
        writes = {}
        record = kit_print.printed_scene(self.project, writes)
        printed = (self.project / kit_print.SCENE_STEP_PATH).read_bytes()
        self.assertEqual(writes[kit_print.SCENE_STEP_PATH]["write"], "no-pcurves")
        self.assertEqual(record["sha256"], hashlib.sha256(printed).hexdigest())
        self.assertNotIn(b"PCURVE(", printed)
        self.assertEqual(check_printed_scene(printed, self.scene, []), 2)
        self.assertEqual(check_step_writes({"step_writes": writes}, {kit_print.SCENE_STEP_PATH: printed}),
                         writes)


class HostStepWritesTest(unittest.TestCase):
    PRINT, SCENE = host_kit_print.STEP_PATH, host_kit_print.SCENE_STEP_PATH
    WITHOUT = b"ISO-10303-21; #1=EDGE_CURVE(); END-ISO-10303-21;"
    WITH = b"ISO-10303-21; #1=PCURVE('',#2,#3); END-ISO-10303-21;"

    def record(self, write="no-pcurves", gap=2.4e-4, **extra):
        record = {"write": write, "max_boundary_mm": gap, "bodies": 83, **extra}
        if write == "pcurves" and "refused" not in extra:
            record["refused"] = "a face boundary reads back 0.0323 mm from its edge"
        return record

    def test_a_layout_written_before_the_record_has_none(self):
        self.assertIsNone(check_step_writes({}, {self.PRINT: self.WITH}))

    def test_both_writes_are_accepted_and_returned(self):
        writes = {self.PRINT: self.record(), self.SCENE: self.record("pcurves", 0.0323)}
        self.assertEqual(check_step_writes({"step_writes": writes},
                                           {self.PRINT: self.WITHOUT, self.SCENE: self.WITH}), writes)

    def test_a_record_the_bytes_or_the_limit_contradict_is_refused(self):
        for writes, contents, message in (
                ({self.PRINT: self.record()}, {self.PRINT: self.WITH}, "holds one"),
                ({self.PRINT: self.record(gap=2e-3)}, {self.PRINT: self.WITHOUT}, "over the 0.001 mm limit"),
                ({self.PRINT: self.record()}, {self.PRINT: self.WITHOUT, self.SCENE: self.WITHOUT},
                 "must name exactly"),
                ({self.PRINT: self.record("maybe")}, {self.PRINT: self.WITHOUT}, "malformed"),
                ({self.PRINT: self.record("pcurves", refused="")}, {self.PRINT: self.WITH}, "malformed"),
                ({self.PRINT: self.record(refused="why")}, {self.PRINT: self.WITHOUT}, "malformed"),
                ({self.PRINT: self.record(gap=True)}, {self.PRINT: self.WITHOUT}, "malformed"),
                ({self.PRINT: {**self.record(), "bodies": 0}}, {self.PRINT: self.WITHOUT}, "malformed"),
                (["no-pcurves"], {self.PRINT: self.WITHOUT}, "must name exactly")):
            with self.subTest(message=message, writes=writes), self.assertRaisesRegex(ContractError, message):
                check_step_writes({"step_writes": writes}, contents)

    def test_the_host_limit_is_the_tools(self):
        self.assertEqual(host_kit_print.BOUNDARY_LIMIT_MM, step_pcurves.BOUNDARY_LIMIT_MM)
        self.assertEqual((step_pcurves.RELATIVE_TOLERANCE, step_pcurves.ABSOLUTE_TOLERANCE), (1e-5, 1e-6))


class PackMemberLimitTest(unittest.TestCase):
    """Factory takes a 256 MiB expanded entry (services/import_extract.go);
    the Pack stays 96 MiB compressed, under Factory's 100 MiB upload."""

    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root)

    def test_the_limits(self):
        self.assertEqual(core.MAX_FILE_BYTES, 256 * 1024 * 1024)
        self.assertEqual(core.MAX_PACK_BYTES, 96 * 1024 * 1024)
        self.assertEqual(core.MAX_EXPANDED_BYTES, 512 * 1024 * 1024)
        schema = json.loads((Path(core.__file__).parent / "schemas/artifact-manifest.schema.json").read_text())
        self.assertEqual(schema["properties"]["entries"]["items"]["properties"]["bytes"]["maximum"],
                         core.MAX_FILE_BYTES)

    def sparse(self, size):
        path = self.root / "parts/kit-print.step"
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("wb") as handle:
            handle.truncate(size)
        return path

    def test_a_member_at_the_limit_is_listed_and_one_over_it_refused(self):
        self.sparse(core.MAX_FILE_BYTES)
        manifest = core.build_artifact_manifest(self.root, created_at="content-addressed")
        self.assertEqual([entry.bytes for entry in manifest.entries], [core.MAX_FILE_BYTES])
        self.sparse(core.MAX_FILE_BYTES + 1)
        with self.assertRaisesRegex(ArtifactError, "kit-print.step is %d bytes; limit is %d"
                                    % (core.MAX_FILE_BYTES + 1, core.MAX_FILE_BYTES)):
            core.build_artifact_manifest(self.root, created_at="content-addressed")

    def payload(self, size):
        buffer = self.root / "pack.zip"
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
            for name in ("_inventor-artifact.json", "parts/kit-print.step"):
                info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
                info.create_system = 3
                info.compress_type = zipfile.ZIP_DEFLATED
                with archive.open(info, "w", force_zip64=True) as member:
                    if name.endswith(".json"):
                        member.write(b"{}")
                        continue
                    left = size
                    while left:
                        chunk = min(left, 16 * 1024 * 1024)
                        member.write(bytes(chunk))
                        left -= chunk
        return buffer.read_bytes()

    def test_a_pack_member_over_the_limit_is_refused(self):
        with self.assertRaisesRegex(ContractError, "oversized expanded file"):
            validate_artifact_payload(self.payload(core.MAX_FILE_BYTES + 1))
        try:
            validate_artifact_payload(self.payload(core.MAX_FILE_BYTES))
        except ContractError as error:  # refused later, for its stand-in manifest
            self.assertNotIn("oversized", str(error))


if __name__ == "__main__":
    unittest.main()
