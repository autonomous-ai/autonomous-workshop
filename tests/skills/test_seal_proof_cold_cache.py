"""seal_proof's second identity build reads no cadcache entry.

Kyoto r15 (2026-12-01) bound Component `gion-canal` at an identity that came
from cache entries a killed build and the next one wrote together; every cold
build of the same sources gives another identity, so the seeded run refused
the seal. The seal's second, cold build now points ``CADCACHE_DIR`` at an empty
folder, so a seal binds only an identity its sources cold-build to: the
check refuses a first build that a cold one does not reproduce.
"""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests.skills.test_seal_proof import load


class ColdIdentityTest(unittest.TestCase):
    def setUp(self):
        self.module = load()
        self.seen = []

    def _fake(self, identity_by_cache):
        def run(argv, **kwargs):
            env = kwargs.get("env")
            folder = (env or {}).get("CADCACHE_DIR")
            self.seen.append({"cache_dir": folder, "empty": folder is not None and Path(folder).is_dir()
                              and not any(Path(folder).iterdir()), "warm_daemon": (env or os.environ).get("CADGEN_WARM")})
            identity = identity_by_cache(folder)
            record = {"components": {"body": {"identity": identity, "step_sha256": identity}}}
            return subprocess.CompletedProcess(argv, 0, json.dumps(record), "")
        return run

    def test_the_cold_build_reads_an_empty_cadcache(self):
        with mock.patch.object(self.module.subprocess, "run", side_effect=self._fake(lambda folder: "a" * 64)), \
                mock.patch.dict(os.environ, {"CADGEN_WARM": "1"}):
            os.environ.pop("CADCACHE_DIR", None)
            self.module.identities(Path("/proof"), Path("/contract.md"))
            self.module.identities(Path("/proof"), Path("/contract.md"), cold=True)
        warm, cold = self.seen
        self.assertIsNone(warm["cache_dir"], "the first build keeps the Proof's own cache")
        self.assertTrue(cold["empty"], cold)
        self.assertIsNone(cold["warm_daemon"])
        self.assertFalse(Path(cold["cache_dir"]).exists(), "the empty cache is removed after")

    def test_a_first_build_from_a_stale_entry_is_refused(self):
        # The Proof's cache gives 4f29d1a1, an empty one c5607aff: refused.
        stale = lambda folder: ("c5607aff" if folder else "4f29d1a1") * 8  # noqa: E731
        first = {"components": {"gion-canal": {"identity": "4f29d1a1" * 8, "step_sha256": "4f29d1a1" * 8}}}

        def run(argv, **kwargs):
            folder = (kwargs.get("env") or {}).get("CADCACHE_DIR")
            identity = stale(folder)
            return subprocess.CompletedProcess(argv, 0, json.dumps(
                {"components": {"gion-canal": {"identity": identity, "step_sha256": identity}}}), "")

        with mock.patch.object(self.module.subprocess, "run", side_effect=run):
            with self.assertRaises(self.module.Refusal) as refused:
                self.module.check_step_bytes(Path("/proof"), Path("/contract.md"), first)
        self.assertIn("empty cadcache", str(refused.exception))
        self.assertIn("identity (4f29d1a14f29, then c5607affc560)", str(refused.exception))

    def test_a_first_build_a_cold_one_reproduces_passes(self):
        same = {"components": {"body": {"identity": "b" * 64, "step_sha256": "c" * 64}}}

        def run(argv, **kwargs):
            return subprocess.CompletedProcess(argv, 0, json.dumps(same), "")

        with mock.patch.object(self.module.subprocess, "run", side_effect=run):
            self.module.check_step_bytes(Path("/proof"), Path("/contract.md"), same)


if __name__ == "__main__":
    unittest.main()
