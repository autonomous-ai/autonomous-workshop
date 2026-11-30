"""The seal checks the seed limits a run checks (Kyoto kit, 2026-11-30).

Kyoto's seal passed and its `workshop wish` refused: its one Component's
approved/part_gion-canal.step is 201,700,517 bytes, above the run's 64 MiB
per-file seed limit. Contract: `seal_proof.py seal` and `preflight` refuse,
before the batch, a Proof whose seed as the seal will leave it (each built
STEP as its approved/ copy, the checklist, the kit Manual) breaks
`workshop.wish.seed.seed_size_problems`, the same limits the run start
checks; a seed exactly at a limit passes. The seal's end, the wish's own
admission, counts APPROVAL.json as well."""

from __future__ import annotations

import unittest
from unittest import mock

from tests.skills import test_seal_proof as seal_tests
from tests.skills import test_seal_proof_fail_fast as fail_fast
from workshop.wish import seed as seed_module
# Imported before any test patches a limit: it binds the seed's limits once.
from workshop.workflow import agent_run


class SealSeedSizeTest(unittest.TestCase):
    _record = seal_tests.SealProofTest._record
    _seal = seal_tests.SealProofTest._seal
    _preflight = fail_fast.SealFailFastTest._preflight
    _spec_tool = seal_tests.SealProofTest._spec_tool
    _render_runner = seal_tests.SealProofTest._render_runner

    def setUp(self):
        seal_tests.SealProofTest.setUp(self)

    def projected(self):
        """The seed's files as the seal will leave them, without APPROVAL.json."""
        sizes = {path: (self.proof / path).stat().st_size for path in self.module.manifest(self.proof)
                 if not path.startswith("approved/")}
        sizes["approved/part_body.step"] = (self.proof / "part_body.step").stat().st_size
        sizes["CONCEPT-CHECKLIST.md"] = self.checklist.stat().st_size
        return sizes

    def check(self):
        self.module.check_seed_size(self.proof, self._record(self.proof, self.contract), self.checklist, None)

    def test_the_limits_are_the_runs_and_fit_kyoto_with_headroom(self):
        self.assertIs(agent_run.MAX_SEED_FILE_BYTES, seed_module.MAX_SEED_FILE_BYTES)
        self.assertIs(agent_run.MAX_SEED_TOTAL_BYTES, seed_module.MAX_SEED_TOTAL_BYTES)
        self.assertIs(agent_run.MAX_SEED_FILES, seed_module.MAX_SEED_FILES)
        self.assertGreaterEqual(seed_module.MAX_SEED_FILE_BYTES, 512 * 1024 * 1024)
        kyoto_step, kyoto_seed = 201_700_517, 222_558_517
        self.assertGreaterEqual(seed_module.MAX_SEED_FILE_BYTES, 2 * kyoto_step)
        self.assertGreaterEqual(seed_module.MAX_SEED_TOTAL_BYTES, 4 * kyoto_seed)
        self.assertEqual(seed_module.seed_size_problems({"approved/part_gion-canal.step": kyoto_step,
                                                         "rest": kyoto_seed - kyoto_step}), ())

    def test_a_seed_at_each_limit_passes(self):
        sizes = self.projected()
        for name, value in (("MAX_SEED_FILE_BYTES", max(sizes.values())),
                            ("MAX_SEED_TOTAL_BYTES", sum(sizes.values())),
                            ("MAX_SEED_FILES", len(sizes))):
            with self.subTest(limit=name), mock.patch.object(seed_module, name, value):
                self.check()

    def test_a_seed_over_each_limit_is_refused_naming_it(self):
        sizes = self.projected()
        step = sizes["approved/part_body.step"]
        for name, value, words in (
                ("MAX_SEED_FILE_BYTES", step - 1,
                 "seed file approved/part_body.step is %d bytes, above the per-file limit of %d"
                 % (step, step - 1)),
                ("MAX_SEED_TOTAL_BYTES", sum(sizes.values()) - 1, "above the total limit"),
                ("MAX_SEED_FILES", len(sizes) - 1, "the seed has %d files" % len(sizes))):
            with self.subTest(limit=name), mock.patch.object(seed_module, name, value), \
                    self.assertRaises(self.module.Refusal) as caught:
                self.check()
            self.assertIn("a seeded run would refuse this Proof's seed", str(caught.exception))
            self.assertIn(words, str(caught.exception))

    def test_an_old_approved_copy_is_not_counted_twice(self):
        (self.proof / "approved").mkdir()
        (self.proof / "approved/part_body.step").write_bytes((self.proof / "part_body.step").read_bytes())
        (self.proof / "approved/part_gone.step").write_bytes(b"x" * 4096)
        sizes = self.projected()
        with mock.patch.object(seed_module, "MAX_SEED_TOTAL_BYTES", sum(sizes.values())):
            self.check()

    def test_seal_and_preflight_refuse_an_oversized_seed_before_the_batch(self):
        step = (self.proof / "part_body.step").stat().st_size
        for run in (self._seal, self._preflight):
            with self.subTest(command=run.__name__), \
                    mock.patch.object(seed_module, "MAX_SEED_FILE_BYTES", step - 1):
                self.batch_calls = []
                self.assertEqual(run(), 1)
                self.assertIn("a seeded run would refuse this Proof's seed", self.stderr)
                self.assertIn("approved/part_body.step", self.stderr)
                self.assertEqual(self.batch_calls, [], "refused before the seeded batch")
                self.assertFalse((self.proof / "APPROVAL.json").exists())

    def test_a_seed_at_the_limit_seals_and_the_wish_counts_the_approval(self):
        total = sum(self.projected().values())
        with mock.patch.object(seed_module, "MAX_SEED_TOTAL_BYTES", total + 64 * 1024):
            self.assertEqual(self._seal(), 0, self.stderr)
        # At exactly the projected total the prechecks pass; the approval the
        # seal writes then tips it over, and the wish's admission at the
        # seal's end refuses it in the run's words.
        with mock.patch.object(seed_module, "MAX_SEED_TOTAL_BYTES", total):
            self.assertEqual(self._seal(), 1)
        self.assertIn("workshop wish --seed-source would refuse", self.stderr)
        self.assertIn("above the total limit", self.stderr)


if __name__ == "__main__":
    unittest.main()
