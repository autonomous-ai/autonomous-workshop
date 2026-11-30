"""A sealed CAD tree has one size limit everywhere (Kyoto kit, 2026-11-30).

Kyoto is one Component whose whole-kit STEP is 201,700,517 bytes. Its seed
fits the seed limits (PR #408); Make acceptance and the STEP colour reader
then capped a file at 95 and 64 MiB, the colour reader silently. Contract:
`workshop.artifacts.core.MAX_CAD_FILE_BYTES` and `MAX_CAD_TOTAL_BYTES` are
the seed limits and the Make product tree's (host `Made` and the run-local
finalizer, which mirrors them); a file at the limit is accepted and one
above it refused. A Pack and the Factory handoff keep their own limits.
The colour reader refuses a STEP above the limit instead of reading it as
one without colours."""

from __future__ import annotations

import importlib.util
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests.make.step_documents import step_document
from workshop.artifacts import core
from workshop.errors import ArtifactError
from workshop.make import contracts as make_contracts
from workshop.make import native as make_native
from workshop.make.cad import step_color
from workshop.make.contracts import Made
from workshop.wish import seed

FINALIZER = (Path(__file__).resolve().parents[2]
             / ".agents/product-run/.agents/skills/autonomous-workshop/scripts/stage_proposal.py")


def load_finalizer():
    spec = importlib.util.spec_from_file_location("stage_proposal_cad_limits_test", FINALIZER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


FINAL = load_finalizer()


class OneLimitTest(unittest.TestCase):
    def test_the_seed_the_made_tree_and_the_finalizer_share_one_limit(self):
        self.assertEqual(core.MAX_CAD_FILE_BYTES, 512 * 1024 * 1024)
        self.assertEqual(core.MAX_CAD_TOTAL_BYTES, 1024 * 1024 * 1024)
        self.assertIs(seed.MAX_SEED_FILE_BYTES, core.MAX_CAD_FILE_BYTES)
        self.assertIs(seed.MAX_SEED_TOTAL_BYTES, core.MAX_CAD_TOTAL_BYTES)
        self.assertEqual((FINAL.MAX_CAD_FILE_BYTES, FINAL.MAX_CAD_TOTAL_BYTES),
                         (core.MAX_CAD_FILE_BYTES, core.MAX_CAD_TOTAL_BYTES))
        self.assertEqual(make_native.MAX_PART_BYTES, core.MAX_CAD_FILE_BYTES)
        self.assertEqual(step_color._MAX_STEP_BYTES, core.MAX_CAD_FILE_BYTES)
        self.assertGreater(core.MAX_CAD_FILE_BYTES, 2 * 201_700_517)

    def test_a_pack_and_the_factory_handoff_keep_their_own_limits(self):
        self.assertEqual((core.MAX_FILE_BYTES, core.MAX_PACK_BYTES, core.MAX_EXPANDED_BYTES),
                         (256 * 1024 * 1024, 96 * 1024 * 1024, 512 * 1024 * 1024))


class MadeTreeLimitTest(unittest.TestCase):
    """Small stand-ins for the limits: a file above the Pack member limit
    and at the CAD limit is a Made tree's, one above it is refused."""

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        (self.root / "product.json").write_text('{"title": "T", "summary": "S"}\n')
        self.step = self.root / "assembled.step"
        self.step.write_bytes(b"x" * 64)

    def made(self, file_limit, total_limit=10_000):
        with mock.patch.multiple(core, MAX_FILE_BYTES=32, MAX_CAD_FILE_BYTES=file_limit,
                                 MAX_CAD_TOTAL_BYTES=total_limit), \
                mock.patch.multiple(make_contracts, MAX_CAD_FILE_BYTES=file_limit,
                                    MAX_CAD_TOTAL_BYTES=total_limit):
            made = Made.from_root(self.root, {"title": "T", "summary": "S"})
            made.assert_current()
            # A Pack member keeps its own limit on the same tree.
            with self.assertRaisesRegex(ArtifactError, "assembled.step is 64 bytes; limit is 32"):
                core.build_artifact_manifest(self.root, created_at="content-addressed",
                                             maximum_file_bytes=32)
            return made

    def test_a_file_at_the_cad_limit_is_made(self):
        made = self.made(64)
        self.assertIn("assembled.step", [entry.path for entry in made.artifact_manifest.entries])

    def test_a_file_over_the_cad_limit_is_refused(self):
        with self.assertRaisesRegex(ArtifactError, "assembled.step is 64 bytes; limit is 63"):
            self.made(63)

    def test_a_tree_over_the_cad_total_is_refused(self):
        total = 64 + (self.root / "product.json").stat().st_size
        self.made(64, total)
        with self.assertRaisesRegex(ArtifactError, "limit is %d" % (total - 1)):
            self.made(64, total - 1)


class FinalizerTreeLimitTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.run_root = Path(temporary.name).resolve()
        tree = self.run_root / "artifacts/make/product"
        tree.mkdir(parents=True)
        (tree / "assembled.step").write_bytes(b"x" * 64)

    def manifest(self, cad, file_limit, total_limit=10_000):
        with mock.patch.multiple(FINAL, MAX_FILE_BYTES=32, MAX_TREE_BYTES=10_000,
                                 MAX_CAD_FILE_BYTES=file_limit, MAX_CAD_TOTAL_BYTES=total_limit):
            manifest = FINAL._tree_manifest(self.run_root, "artifacts/make/product", "Make product tree",
                                            cad=cad)
            FINAL._validate_manifest(manifest, "native Made product manifest", cad=cad)
            return manifest

    def test_the_make_product_tree_takes_a_file_at_the_cad_limit(self):
        manifest = self.manifest(True, 64)
        self.assertEqual([entry["bytes"] for entry in manifest["entries"]], [64])

    def test_the_make_product_tree_refuses_a_file_over_the_cad_limit(self):
        with self.assertRaisesRegex(FINAL.ProposalError, "exceeds the native file limit"):
            self.manifest(True, 63)
        with self.assertRaisesRegex(FINAL.ProposalError, "expanded-size limit"):
            self.manifest(True, 64, 63)

    def test_another_tree_keeps_the_native_file_limit(self):
        with self.assertRaisesRegex(FINAL.ProposalError, "exceeds the native file limit"):
            self.manifest(False, 64)

    def test_the_finalizer_reads_both_make_product_trees_under_the_cad_limit(self):
        text = FINALIZER.read_text(encoding="utf-8")
        self.assertEqual(text.count('"Make product tree", cad=True)'), 2)
        self.assertIn('"native Made product manifest", cad=True)', text)


class StepColourLimitTest(unittest.TestCase):
    def test_a_step_at_the_limit_keeps_its_colours(self):
        content = step_document([("body", "#5a3a22")])
        with mock.patch.object(step_color, "_MAX_STEP_BYTES", len(content)):
            self.assertEqual(step_color.read_step_part_colors(content)["body"].hex, "#5a3a22")

    def test_a_step_over_the_limit_is_refused_never_read_without_colours(self):
        content = step_document([("body", "#5a3a22")])
        for document in (content, content.replace(b"COLOUR_RGB", b"COLOUR_XYZ")):
            with self.subTest(styled=b"COLOUR_RGB" in document), \
                    mock.patch.object(step_color, "_MAX_STEP_BYTES", len(document) - 1), \
                    self.assertRaisesRegex(ValueError, "above the %d-byte limit" % (len(document) - 1)):
                step_color.read_step_part_colors(document)


if __name__ == "__main__":
    unittest.main()
