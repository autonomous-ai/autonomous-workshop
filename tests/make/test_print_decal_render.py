"""ADR 0091 decision 8: the review renders draw each Print Piece's art where
the part receives it, in the print stance and in the Display Pose."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import unittest

from PIL import Image

from tests.make.test_print_piece_features import LIBRARY, SECTION

SKILLS = LIBRARY.parents[2]
RENDER = SKILLS / "cad" / "scripts" / "render_review"
MAKE_ROUND = SKILLS / "make-round" / "scripts" / "make_round"

PART = '''from build123d import *
from features import print_details
pd = print_details.Details(nozzle=0.4)

def gen_step():
    body = Pos(0, 0, 10) * Box(60, 60, 20)
    return pd.print_recess(body, "sky", (0, 0, 20))

def assembly_pose(shape, pose):
    return shape.moved(Location((100, 0, 0), (0, 0, 1), 90))
'''


class DecalRenderTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.library = runpy.run_path(str(LIBRARY))

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.project = Path(temporary.name) / "cad"
        self.project.mkdir()
        subprocess.run([sys.executable, str(LIBRARY), "--install", str(self.project)], check=True,
                       capture_output=True)
        (self.project / "print" / "art").mkdir(parents=True)
        (self.project / "print" / "pieces.json").write_text(
            json.dumps({"title": "T", "print": SECTION}, indent=2, sort_keys=True))
        # A pure red sky, 20 x 30 mm at 300 dpi.
        Image.new("RGB", (237, 355), (255, 0, 0)).save(self.project / "print" / "art" / "print-01-a.png")
        (self.project / "part_box.step.py").write_text(PART)

    def render(self, entry, *views):
        out = self.project / "snap"
        done = subprocess.run([sys.executable, str(RENDER), entry, *("--view=%s" % v for v in views),
                               "--size", "300", "-o", str(out)], cwd=self.project,
                              capture_output=True, text=True, check=False, timeout=600)
        self.assertEqual(done.returncode, 0, done.stderr)
        return out

    def test_a_decal_name_round_trips_and_moves_with_its_part(self):
        read, move = self.library["read_decal"], self.library["move_decal"]
        name = "print-decal:sky:quad:0.0000,1.0000,0.0000,1.0000:1,2,3:4,0,0:0,5,0"
        decal = read(name)
        self.assertEqual(decal["piece"], "sky")
        self.assertEqual(decal["crop"], (0.0, 1.0, 0.0, 1.0))
        self.assertEqual(decal["u"], (4.0, 0.0, 0.0))
        self.assertIsNone(read("print-decal:sky:paint:0,1,0,1:1,2,3:4,0,0:0,5,0"))
        self.assertIsNone(read("print-recess:sky:abc"))
        from build123d import Location

        moved = move(decal, Location((10, 0, 0), (0, 0, 1), 90))
        self.assertAlmostEqual(moved["origin"][0], 8.0, places=4)   # (1,2,3) turned, then +10 x
        self.assertAlmostEqual(moved["origin"][1], 1.0, places=4)
        self.assertAlmostEqual(moved["u"][1], 4.0, places=4)        # a direction only turns

    def test_the_print_stance_render_shows_the_art_in_its_recess(self):
        out = self.render("part_box.step.py", "-90,90")
        with Image.open(out / "az-90_el90.png") as image:
            red, green, blue = image.convert("RGB").getpixel((150, 150))
        self.assertGreater(red, 200)
        self.assertLess(green, 40)
        self.assertLess(blue, 40)

    def test_the_display_pose_render_moves_the_art_with_the_part(self):
        make_round = runpy.run_path(str(MAKE_ROUND))
        posed = self.project / "display_pose_box.step.py"
        posed.write_text(make_round["DISPLAY_POSE_ENTRY"] % {"project": str(self.project),
                                                             "part": "part_box.step.py"})
        out = self.render("display_pose_box.step.py", "-90,90")
        with Image.open(out / "az-90_el90.png") as image:
            red, green, _blue = image.convert("RGB").getpixel((150, 150))
        self.assertGreater(red, 200)
        self.assertLess(green, 40)

    def test_without_an_install_the_render_is_unchanged(self):
        (self.project / "print" / "pieces.json").rename(self.project / "print" / "pieces.off")
        (self.project / "part_box.step.py").write_text(
            "from build123d import *\n\ndef gen_step():\n    return Pos(0, 0, 10) * Box(60, 60, 20)\n")
        out = self.render("part_box.step.py", "-90,90")
        with Image.open(out / "az-90_el90.png") as image:
            red, green, blue = image.convert("RGB").getpixel((150, 150))
        self.assertLess(abs(red - blue), 40)

    def test_an_assembly_entry_draws_no_decal_in_a_part_frame(self):
        (self.project / "assembly.step.py").write_text(PART)
        out = self.render("assembly.step.py", "-90,90")
        with Image.open(out / "az-90_el90.png") as image:
            red, _green, blue = image.convert("RGB").getpixel((150, 150))
        self.assertLess(abs(red - blue), 40)


    # ADR 0103 amendment B (2026-11-30): the finished look of a kit, its
    # cover, and plastic geometry reviews against the Approved Proof.

    def run_render(self, entry, *args, out="snap"):
        return subprocess.run([sys.executable, str(RENDER), entry, *args, "--size", "300",
                               "-o", str(self.project / out)], cwd=self.project,
                              capture_output=True, text=True, check=False, timeout=600)

    def centre(self, path):
        with Image.open(path) as image:
            return image.convert("RGB").getpixel((150, 150))

    def test_a_finished_assembly_render_places_each_components_art_by_its_pose(self):
        (self.project / "assembly.step.py").write_text(ASSEMBLY)
        done = self.run_render("assembly.step.py", "--finished", "--view=iso=-90,90")
        self.assertEqual(done.returncode, 0, done.stderr)
        red, green, blue = self.centre(self.project / "snap" / "iso.png")
        self.assertGreater(red, 200)
        self.assertLess(green, 40)
        self.assertLess(blue, 40)
        record = json.loads((self.project / "measure" / "finished-renders.json").read_text())
        self.assertEqual(record["kind"], "render-review-finished-v1")
        image = record["images"]["snap/iso.png"]
        self.assertEqual(image["mode"], "finished")
        self.assertEqual(image["pieces"], ["sky"])
        self.assertEqual(image["camera"], [-90.0, 90.0])
        self.assertEqual(image["sha256"], hashlib.sha256((self.project / "snap" / "iso.png").read_bytes()).hexdigest())
        # The plain assembly render is unchanged: no paper, no record entry.
        plain = self.run_render("assembly.step.py", "--view=-90,90", out="plain")
        self.assertEqual(plain.returncode, 0, plain.stderr)
        red, _green, blue = self.centre(self.project / "plain" / "az-90_el90.png")
        self.assertLess(abs(red - blue), 40)

    def test_a_kit_without_paper_renders_the_same_bytes_finished(self):
        (self.project / "print" / "pieces.json").unlink()
        (self.project / "part_box.step.py").write_text(
            "from build123d import *\n\ndef gen_step():\n    return Pos(0, 0, 10) * Box(60, 60, 20)\n\n"
            "def assembly_pose(shape, pose):\n    return shape.moved(Location((100, 0, 0)))\n")
        (self.project / "assembly.step.py").write_text(ASSEMBLY)
        for args, out in ((("--view=-62,32",), "plain"), (("--finished", "--view=-62,32"), "finished")):
            done = self.run_render("assembly.step.py", *args, out=out)
            self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual((self.project / "plain" / "az-62_el32.png").read_bytes(),
                         (self.project / "finished" / "az-62_el32.png").read_bytes())
        record = json.loads((self.project / "measure" / "finished-renders.json").read_text())
        self.assertEqual(record["images"]["finished/az-62_el32.png"]["pieces"], [])

    def test_a_finished_render_places_every_instance_from_the_contract(self):
        (self.project / "part_box.step.py").write_text(INSTANCED)
        (self.project / "assembly.step.py").write_text(
            ASSEMBLY.replace("m.assembly_pose(m.gen_step(), None)",
                             "*(m.assembly_pose(m.gen_step(instance=n), None, instance=n) for n in (1, 2))"))
        refused = self.run_render("assembly.step.py", "--finished", "--view=-90,90")
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn("needs --contract to place each", refused.stderr)
        contract = self.project / "CONTRACT.md"
        contract.write_text("# Kit\n\n" + json.dumps({"schema_version": 11, "geometries": [
            {"id": "box", "count": 2}]}) + "\n")
        done = self.run_render("assembly.step.py", "--finished", "--contract", str(contract), "--view=-90,90")
        self.assertEqual(done.returncode, 0, done.stderr)
        record = json.loads((self.project / "measure" / "finished-renders.json").read_text())
        self.assertEqual(record["images"]["snap/az-90_el90.png"]["decals"], 2)

    def test_a_finished_render_refuses_a_pose_that_does_more_than_move(self):
        (self.project / "part_box.step.py").write_text(
            PART.replace("return shape.moved(Location((100, 0, 0), (0, 0, 1), 90))", "return shape.scale(2)"))
        (self.project / "assembly.step.py").write_text(ASSEMBLY)
        done = self.run_render("assembly.step.py", "--finished", "--view=-90,90")
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("does more than move it", done.stderr)

    def test_a_display_pose_beside_the_approved_proof_draws_no_paper(self):
        make_round = runpy.run_path(str(MAKE_ROUND))
        entry = make_round["display_pose_entry"]
        self.assertEqual(entry(self.project, "part_box.step.py"),
                         make_round["DISPLAY_POSE_ENTRY"] % {"project": str(self.project), "part": "part_box.step.py"})
        posed = self.project / "display_pose_box.step.py"
        posed.write_text(entry(self.project, "part_box.step.py", paper=False))
        self.assertIn("\nPAPER = False\n", posed.read_text())
        out = self.render("display_pose_box.step.py", "-90,90")
        red, _green, blue = self.centre(out / "az-90_el90.png")
        self.assertLess(abs(red - blue), 40)

    # Glass behind a window: the decal on a wall's inner face, seen from
    # outside, faces away from the viewer. It draws through the hole and the
    # depth test still hides it behind the solid wall.

    def glass(self, hole):
        (self.project / "part_box.step.py").write_text(GLASS % {"hole": hole})
        out = self.render("part_box.step.py", "-90,0")
        return self.centre(out / "az-90_el0.png")

    def test_glass_on_a_walls_inner_face_shows_through_its_window(self):
        red, green, blue = self.glass(True)
        self.assertGreater(red, 150)
        self.assertLess(green, 40)
        self.assertLess(blue, 40)

    def test_a_decal_behind_a_solid_wall_stays_hidden(self):
        red, _green, blue = self.glass(False)
        self.assertLess(abs(red - blue), 40)

    def test_a_decal_seen_from_behind_through_solid_stays_hidden(self):
        out = self.render("part_box.step.py", "-90,-90")
        red, _green, blue = self.centre(out / "az-90_el-90.png")
        self.assertLess(abs(red - blue), 40)


ASSEMBLY = '''import importlib.util
from pathlib import Path
from build123d import Compound

HERE = Path(__file__).resolve().parent


def gen_step():
    spec = importlib.util.spec_from_file_location("asm_box", HERE / "part_box.step.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return Compound(children=[m.assembly_pose(m.gen_step(), None)])
'''

INSTANCED = '''from build123d import *
from features import print_details
pd = print_details.Details(nozzle=0.4)

def gen_step(instance=1):
    body = Pos(0, 0, 10) * Box(60, 60, 20)
    return pd.print_recess(body, "sky", (0, 0, 20))

def assembly_pose(shape, pose, instance=1):
    return shape.moved(Location((100 * instance, 0, 0)))
'''

# A closed hollow box, walls 2 mm: the sky lies in a recess on the front
# wall's inner face, and with `hole` an 8 mm window opens through that wall.
GLASS = '''from build123d import *
from features import print_details
pd = print_details.Details(nozzle=0.4)

def gen_step():
    body = Pos(0, 0, 20) * Box(60, 60, 40) - Pos(0, 0, 20) * Box(56, 56, 36)
    body = pd.print_recess(body, "sky", (0, -28, 20))
    if %(hole)s:
        body = body - Pos(0, -29, 20) * Box(8, 4, 8)
    return body
'''

if __name__ == "__main__":
    unittest.main()
