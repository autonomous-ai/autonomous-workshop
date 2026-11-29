"""One unchanged multi-colour model writes the same STEP bytes on every build.

Open CASCADE 7.9 numbers the trailing colour block (MDGPRs, styled items,
styles, colours) in shape-address order, so the Kyoto kit's unchanged
``part_gion-canal.step`` wrote different bytes on each build and
``seal_proof`` refused it ("is not the STEP make_round built", 2026-11-29).
cadgen now rewrites that block in a canonical order after the write.
"""

from __future__ import annotations

import hashlib
import importlib
import importlib.util
import os
import re
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

from workshop.runtime.package_data import product_run_domain_skill_roots

CAD_SCRIPTS = product_run_domain_skill_roots()["cad"] / "scripts"
CADGEN_SRC = CAD_SCRIPTS / "packages" / "cadgen" / "src"
HAS_CAD = importlib.util.find_spec("build123d") is not None and importlib.util.find_spec("OCP") is not None


def _style_order():
    """The skill tree's own module, not whichever cadgen is installed."""

    spec = importlib.util.spec_from_file_location(
        "workshop_test_step_style_order", CADGEN_SRC / "cadgen" / "_internal" / "step_style_order.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


STYLE = _style_order()

PREFIX = (
    "ISO-10303-21;\nHEADER;\nFILE_NAME('toy','1970-01-01T00:00:00',(''),(''),'','','');\nENDSEC;\nDATA;\n"
    "#1 = CARTESIAN_POINT('',(0.,0.,0.));\n"
    "#2 = MANIFOLD_SOLID_BREP('a',#1);\n"
    "#3 = MANIFOLD_SOLID_BREP('b',#1);\n"
    "#4 = GEOMETRIC_REPRESENTATION_CONTEXT(3);\n"
)
SUFFIX = "ENDSEC;\nEND-ISO-10303-21;\n"


def _group(first: int, target: int, colour: str) -> list[str]:
    """One MDGPR, its styled item and its colour, numbered from ``first``."""

    return [
        "#%d = MECHANICAL_DESIGN_GEOMETRIC_PRESENTATION_REPRESENTATION('',(\n    #%d),#4);" % (first, first + 1),
        "#%d = STYLED_ITEM('color',(#%d),#%d);" % (first + 1, first + 2, target),
        "#%d = FILL_AREA_STYLE_COLOUR('',%s);" % (first + 2, colour),
    ]


def _document(tail: list[str], prefix: str = PREFIX) -> bytes:
    return (prefix + "\n".join(tail) + "\n" + SUFFIX).encode()


class CanonicalStyleBlockTest(unittest.TestCase):
    def test_either_order_of_the_block_gives_the_same_bytes(self) -> None:
        # Build A writes solid a's colour first and creates the shared
        # colour there; build B writes solid b's first.
        build_a = _group(5, 2, "#8") + ["#8 = COLOUR_RGB('',0.1,0.2,0.3);"] + _group(9, 3, "#8")
        build_b = _group(5, 3, "#8") + ["#8 = COLOUR_RGB('',0.1,0.2,0.3);"] + _group(9, 2, "#8")
        a = STYLE.canonical_style_block(_document(build_a))
        b = STYLE.canonical_style_block(_document(build_b))
        self.assertIsNotNone(a)
        self.assertEqual(a, b)
        self.assertTrue(a.startswith(PREFIX.encode()))
        self.assertTrue(a.endswith(SUFFIX.encode()))
        # Canonical bytes are a fixed point.
        self.assertEqual(STYLE.canonical_style_block(a), a)

    def test_each_solid_keeps_its_own_colour(self) -> None:
        tail = (
            _group(5, 2, "#8")
            + ["#8 = COLOUR_RGB('',0.1,0.2,0.3);"]
            + _group(9, 3, "#12")
            + ["#12 = COLOUR_RGB('',0.9,0.8,0.7);"]
        )
        text = STYLE.canonical_style_block(_document(tail)).decode()
        records = dict(line.split(" = ", 1) for line in text.splitlines() if line.startswith("#"))

        def colour_of(target: str) -> str:
            styled = next(v for v in records.values() if v.startswith("STYLED_ITEM") and v.endswith("," + target + ");"))
            fill = records[re.search(r",\((#\d+)\),", styled).group(1)]
            return records[re.search(r",(#\d+)\);$", fill).group(1)]

        self.assertEqual(colour_of("#2"), "COLOUR_RGB('',0.1,0.2,0.3);")
        self.assertEqual(colour_of("#3"), "COLOUR_RGB('',0.9,0.8,0.7);")

    def test_a_file_without_two_mdgprs_is_left_as_written(self) -> None:
        self.assertIsNone(STYLE.canonical_style_block(_document(["#5 = COLOUR_RGB('',0.1,0.2,0.3);"])))
        self.assertIsNone(STYLE.canonical_style_block(_document(_group(5, 2, "#1"))))

    def test_an_unexpected_block_is_left_as_written(self) -> None:
        two = _group(5, 2, "#1") + _group(8, 3, "#1")
        # A record before the block references into it.
        referenced = PREFIX + "#4 = INVISIBILITY((#6));\n"
        self.assertIsNone(STYLE.canonical_style_block(_document(two, referenced)))
        # A reference to a number nobody defines.
        self.assertIsNone(STYLE.canonical_style_block(_document(two[:-1] + ["#10 = FILL_AREA_STYLE_COLOUR('',#99);"])))
        # Numbers that are not consecutive.
        self.assertIsNone(
            STYLE.canonical_style_block(_document(two[:-1] + ["#11 = FILL_AREA_STYLE_COLOUR('',#1);"]))
        )

    def test_strings_keep_their_bytes(self) -> None:
        tail = _group(5, 2, "#1") + [
            "#8 = MECHANICAL_DESIGN_GEOMETRIC_PRESENTATION_REPRESENTATION('it''s #6; here',(#9),#4);",
            "#9 = STYLED_ITEM('color',(#10),#3);",
            "#10 = FILL_AREA_STYLE_COLOUR('',#1);",
        ]
        text = STYLE.canonical_style_block(_document(tail)).decode()
        self.assertIn("'it''s #6; here'", text)


BUILD = textwrap.dedent(
    """
    import hashlib, sys
    sys.path.insert(0, sys.argv[1])
    sys.path.insert(0, sys.argv[2])
    import cadthreads
    cadthreads.pin()
    from pathlib import Path
    from build123d import Box, Color, Compound, Cylinder, Location
    from cadgen.step_export import export_build123d_step_file

    colours = [(0.9, 0.2, 0.2), (0.1, 0.6, 0.2), (0.2, 0.3, 0.9), (0.95, 0.95, 0.9)]
    parts = []
    for index in range(12):
        shape = Box(5 + index, 4, 3) if index % 2 else Cylinder(2 + index * 0.1, 6)
        shape = shape.moved(Location((index * 12, 0, 0)))
        shape.label = "part%d" % index
        shape.color = Color(*colours[index % len(colours)])
        parts.append(shape)
    export_build123d_step_file(Compound(children=parts, label="toy"), Path(sys.argv[3]))
    """
)


@unittest.skipUnless(HAS_CAD, "build123d and OCP are required")
class MultiColourStepBytesTest(unittest.TestCase):
    def test_two_processes_write_identical_bytes(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            script = root / "build.py"
            script.write_text(BUILD)
            env = dict(os.environ)
            env.pop("PYTHONHASHSEED", None)
            paths = []
            for name in ("first", "second"):
                path = root / ("%s.step" % name)
                subprocess.run(
                    [sys.executable, str(script), str(CADGEN_SRC), str(CAD_SCRIPTS), str(path)],
                    check=True,
                    env=env,
                    cwd=root,
                    capture_output=True,
                    timeout=600,
                )
                paths.append(path)
            first, second = (path.read_bytes() for path in paths)
            self.assertEqual(first.count(b"MECHANICAL_DESIGN_GEOMETRIC_PRESENTATION_REPRESENTATION"), 12)
            self.assertEqual(hashlib.sha256(first).hexdigest(), hashlib.sha256(second).hexdigest())

            from build123d import import_step

            restored = {leaf.label: tuple(round(value, 3) for value in tuple(leaf.color)) for leaf in import_step(paths[0]).leaves}
            self.assertEqual(restored["part0"], (0.9, 0.2, 0.2, 1.0))
            self.assertEqual(restored["part1"], (0.1, 0.6, 0.2, 1.0))
            self.assertEqual(restored["part7"], (0.95, 0.95, 0.9, 1.0))
            self.assertEqual(len(restored), 12)


if __name__ == "__main__":
    unittest.main()
