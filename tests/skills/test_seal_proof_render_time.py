"""A contract image render never crashes a seal on the wall clock alone (2026-11-30).

Contract: the Kyoto kit's seal (r12) passed every gate in 8 h, then crashed
with an uncaught ``subprocess.TimeoutExpired`` rendering its 120-Part kit at
a fixed 1800 s. Now each render's allowance grows with the Components and
kit Parts it draws (``WORKSHOP_SEAL_RENDER_SECONDS`` may raise it, never
lower it); a render that still runs out is UNVERIFIED and refuses the seal
cleanly, its whole output kept, no image replaced and no approval written.
The seal renders the contract images before its batch, so a Proof that
cannot render refuses before hours of gates, and it refuses an approval
whose sources changed after the images were drawn. ``preflight`` renders
them too and replaces nothing."""

from __future__ import annotations

import json
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

from tests.skills import test_seal_proof as base
from tests.skills import test_seal_proof_fail_fast as fail_fast



class SealRenderTimeTest(unittest.TestCase):
    _record = base.SealProofTest._record
    _seal = base.SealProofTest._seal
    _spec_tool = base.SealProofTest._spec_tool
    _final_inputs = base.SealProofTest._final_inputs
    _render_runner = base.SealProofTest._render_runner
    _image_contract = base.SealCheckInputsTest._image_contract
    _preflight = fail_fast.SealFailFastTest._preflight

    def setUp(self):
        base.SealProofTest.setUp(self)
        self._image_contract()

    def test_a_render_timeout_refuses_cleanly_with_its_evidence(self):
        self.render_timed_out = True
        self.assertEqual(self._seal(), 1)
        self.assertNotIn("Traceback", self.stderr)
        self.assertIn("did not finish rendering ref-01-assembly.png", self.stderr)
        self.assertIn("UNVERIFIED, rerun", self.stderr)
        self.assertIn("WORKSHOP_SEAL_RENDER_SECONDS", self.stderr)
        evidence = self.proof / "measure/seal-renders/ref-01-assembly.log"
        self.assertIn("tessellating 120 parts", evidence.read_text())
        self.assertIn("timed out", evidence.read_text())
        self.assertFalse((self.proof / "APPROVAL.json").exists())
        self.assertFalse((self.design / "design-refs").exists())
        self.assertEqual((self.design / "ref-01-assembly.png").read_bytes(), b"AI drawing ref-01-assembly.png")
        # A later seal that renders clears the old evidence.
        self.render_timed_out = False
        self.assertEqual(self._seal(), 0, self.stderr)
        self.assertFalse((self.proof / "measure/seal-renders").exists())

    def test_a_render_that_cannot_start_refuses_cleanly(self):
        from workshop.make.seeded_batch import RunResult

        self.render_runner_result = RunResult(None, "", start_error="FileNotFoundError: no python")
        with mock.patch.object(base.SealProofTest, "_render_runner",
                               lambda self, argv, cwd, timeout=None: self.render_runner_result):
            self.assertEqual(self._seal(), 1)
        self.assertNotIn("Traceback", self.stderr)
        self.assertIn("could not start to render ref-01-assembly.png", self.stderr)

    def test_the_images_render_before_the_batch(self):
        self.render_exit = 1
        self.assertEqual(self._seal(), 1)
        self.assertIn("could not render ref-01-assembly.png", self.stderr)
        self.assertEqual(self.batch_calls, [], "a Proof that cannot render runs no gate")
        self.render_exit = 0
        self.render_timed_out = True
        self.assertEqual(self._seal(), 1)
        self.assertEqual(self.batch_calls, [])

    def test_a_source_changed_after_the_render_refuses(self):
        real = base.SealProofTest._batch_runner

        def edit_during_batch(self, argv, cwd, timeout):
            if "--dry-run" in argv:
                # Print Sheet art: drawn on the images, read by no print gate.
                (self.proof / "print/art").mkdir(parents=True, exist_ok=True)
                (self.proof / "print/art/noren.png").write_bytes(b"new art")
            return real(self, argv, cwd, timeout)

        with mock.patch.object(base.SealProofTest, "_batch_runner", edit_during_batch):
            self.assertEqual(self._seal(), 1)
        self.assertIn("sources changed while it was sealed (print/art/noren.png)", self.stderr)
        self.assertFalse((self.proof / "APPROVAL.json").exists())
        self.assertFalse((self.design / "design-refs").exists())

    def test_each_render_gets_an_allowance_for_what_it_draws(self):
        self.assertEqual(self._seal(), 0, self.stderr)
        module = self.module
        one = module.RENDER_MIN_S + module.RENDER_COMPONENT_S
        # Two references at one camera each, then a two-view guide of one Component.
        self.assertEqual(self.render_timeouts, [one, one, 2 * one])

    def test_the_allowance_scales_with_kit_parts_and_is_only_raised(self):
        module = self.module
        kit = {"schema_version": 11, "geometries": [{"id": "gion-canal"}, {"id": "lamp"}],
               "assembly_tree": {"parts": [{"id": "p%d" % i, "filament": "pla"} for i in range(120)],
                                 "components": [{"geometry": "gion-canal",
                                                 "parts": ["p%d" % i for i in range(120)]},
                                                {"geometry": "lamp", "parts": []}],
                                 "steps": []}}
        with mock.patch.dict(os.environ, {module.RENDER_SECONDS_ENV: ""}):
            whole = module.render_seconds(kit, None)
            self.assertEqual(whole, module.RENDER_MIN_S + 2 * module.RENDER_COMPONENT_S
                             + 120 * module.RENDER_KIT_PART_S)
            # Kyoto r12: 2548 s measured at one thread; the old fixed 1800 s could not hold it.
            self.assertGreater(whole, 3 * 2548)
            self.assertEqual(module.render_seconds(kit, ["lamp"]),
                             module.RENDER_MIN_S + module.RENDER_COMPONENT_S)
            self.assertEqual(module.render_seconds(kit, None, 3), 3 * whole)
        for value, expected in (("100", whole), ("50000", 50000.0), ("10000000", module.RENDER_CAP_S),
                                ("soon", whole)):
            with mock.patch.dict(os.environ, {module.RENDER_SECONDS_ENV: value}):
                self.assertEqual(module.render_seconds(kit, None), expected, value)

    def test_preflight_renders_first_and_replaces_nothing(self):
        self.render_timed_out = True
        self.assertEqual(self._preflight(), 1)
        self.assertIn("UNVERIFIED, rerun", self.stderr)
        self.assertEqual(self.batch_calls, [])
        self.render_timed_out, self.render_calls = False, []
        self.assertEqual(self._preflight(), 0, self.stderr)
        self.assertEqual(len(self.render_calls), 3, "each of the three images rendered once")
        self.assertFalse((self.design / "design-refs").exists())
        for name in ("ref-01-assembly.png", "ref-02-body.jpg", "guide-01-body.png"):
            self.assertEqual((self.design / name).read_bytes(), b"AI drawing " + name.encode())
        self.assertEqual(list(self.proof.parent.glob(".seal-proof-images-*")), [])

    def test_the_real_runner_reports_a_timeout_instead_of_raising(self):
        run = self.module.render_runner()
        result = run([sys.executable, "-c", "import time; print('drawing', flush=True); time.sleep(30)"],
                     Path(self.proof), 1.0)
        self.assertTrue(result.timed_out)
        self.assertIn("drawing", result.output)
        self.assertLess(result.duration_s, 20)


if __name__ == "__main__":
    unittest.main()
