import hashlib
import io
import json
import re
import shutil
import tempfile
import unittest
import zipfile
from email.parser import BytesParser
from email.policy import default as email_policy
from pathlib import Path, PurePosixPath
from unittest import mock

from workshop.artifacts import build_artifact_manifest
from workshop.errors import (
    AmbiguousEffectError,
    ContractError,
    EffectError,
    ReceiptError,
    StateConflict,
)
from tests.make.step_documents import step_solid_document
import workshop.integrations.factory as factory_module
from workshop.integrations.factory import (
    _project_notes,
    FACTORY_COVER_RENDER_PATH,
    DEFAULT_FACTORY_API,
    FACTORY_USAGE_FIELD,
    FACTORY_USAGE_MAX_BYTES,
    FACTORY_USAGE_RESERVED_FIELDS,
    FACTORY_PART_COLORS_MAPPING,
    FACTORY_TOY_CATEGORY_SLUG,
    FACTORY_USER_AGENT,
    FactoryAgentCredentials,
    FactoryAgentSession,
    FactoryClient,
    FactoryCredentialRejected,
    FactoryPublicationPending,
    FactoryPublicTransition,
    FactoryReleaseWriter,
    HttpResponse,
    PUBLICATION_SETTLE_INTERVAL_SECONDS,
    PUBLICATION_SETTLE_POLLS,
    factory_credentials_from_environment,
)
from workshop.make.contracts import Made
from workshop.runtime.codex_usage import COUNTERS as USAGE_COUNTERS
from workshop.release.native import direct_release_claims, playtest_omission_sha256
from workshop.runtime import EffectLedger, Receipt
from workshop.wish import Wish


OBSERVED = "2026-08-26T00:00:00+00:00"
PDF_MANUAL = b"%PDF-1.7\n%\xff\xfe exact binary manual\n%%EOF\n"
TETRA_STEP = step_solid_document([("workshop", "#4c859e")])


def canonical_json(value):
    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")


def login_response(number=1):
    return HttpResponse(
        200,
        {"Content-Type": "application/json"},
        json.dumps(
            {
                "access_token": "test-access-%d" % number,
                "token_type": "Bearer",
                "expires_in": 31_536_000,
                "user": {"id": "owner-alice", "username": "alice"},
            }
        ).encode(),
    )


def multipart_parts(headers, body):
    message = BytesParser(policy=email_policy).parsebytes(
        ("Content-Type: %s\r\nMIME-Version: 1.0\r\n\r\n" % headers["Content-Type"]).encode()
        + body
    )
    values = {}
    for part in message.iter_parts():
        name = part.get_param("name", header="content-disposition")
        values.setdefault(name, []).append(part.get_payload(decode=True))
    return values


class ScriptedSessionTransport:
    def __init__(self, protected_statuses=(200,)):
        self.protected_statuses = list(protected_statuses)
        self.calls = []
        self.logins = 0

    def __call__(self, method, url, headers, body, timeout):
        self.calls.append((method, url, dict(headers), body, timeout))
        if url.endswith("/auth/agent/login"):
            self.logins += 1
            return login_response(self.logins)
        return HttpResponse(self.protected_statuses.pop(0), {}, b"{}")


class FactorySessionTest(unittest.TestCase):
    def test_credentials_are_exact_and_redacted(self):
        credentials = factory_credentials_from_environment(
            {
                "FACTORY_USERNAME": "workshop.publisher",
                "FACTORY_PASSWORD": "test-secret",
            },
        )
        self.assertEqual(credentials.username, "workshop.publisher")
        self.assertNotIn("workshop.publisher", repr(credentials))
        self.assertNotIn("test-secret", repr(credentials))
        with self.assertRaisesRegex(ContractError, "configured together"):
            factory_credentials_from_environment(
                {"FACTORY_USERNAME": "workshop.publisher"}
            )

    def test_bearer_is_memory_only_cached_and_same_origin(self):
        transport = ScriptedSessionTransport((200, 200))
        session = FactoryAgentSession(
            FactoryAgentCredentials("alice", "test-secret"), transport=transport
        )
        for _ in range(2):
            session.authenticated_transport(
                "GET", DEFAULT_FACTORY_API + "/designs/example", {}, None, 30
            )
        self.assertEqual(transport.logins, 1)
        self.assertNotIn("Authorization", transport.calls[0][2])
        for call in transport.calls[1:]:
            self.assertEqual(call[2]["Authorization"], "Bearer test-access-1")
            self.assertNotIn(b"test-secret", call[3] or b"")
        with self.assertRaisesRegex(ContractError, "another origin"):
            session.authenticated_transport(
                "GET", "https://example.com/api/v1/designs/example", {}, None, 30
            )

    def test_one_401_refreshes_once_and_login_rejection_is_redacted(self):
        transport = ScriptedSessionTransport((401, 200))
        session = FactoryAgentSession(
            FactoryAgentCredentials("alice", "test-secret"), transport=transport
        )
        self.assertEqual(
            session.authenticated_transport(
                "POST", DEFAULT_FACTORY_API + "/designs/import", {}, b"exact", 30
            ).status,
            200,
        )
        self.assertEqual(transport.logins, 2)

        def rejected(method, url, headers, body, timeout):
            return HttpResponse(401, {}, b'{"error":"provider-secret"}')

        rejected_session = FactoryAgentSession(
            FactoryAgentCredentials("alice", "test-secret"), transport=rejected
        )
        with self.assertRaises(FactoryCredentialRejected) as raised:
            rejected_session.login()
        self.assertNotIn("test-secret", str(raised.exception))
        self.assertNotIn("provider-secret", str(raised.exception))

    def test_login_identity_must_match_configured_service_account(self):
        def wrong_identity(method, url, headers, body, timeout):
            return HttpResponse(
                200,
                {"Content-Type": "application/json"},
                json.dumps(
                    {
                        "access_token": "wrong-account-token",
                        "token_type": "Bearer",
                        "expires_in": 31_536_000,
                        "user": {
                            "id": "owner-other",
                            "username": "other-service-account",
                        },
                    }
                ).encode(),
            )

        session = FactoryAgentSession(
            FactoryAgentCredentials("alice", "test-secret"),
            transport=wrong_identity,
        )
        with self.assertRaisesRegex(
            FactoryCredentialRejected, "configured Workshop service account"
        ) as raised:
            session.login()
        rendered = str(raised.exception)
        self.assertNotIn("alice", rendered)
        self.assertNotIn("test-secret", rendered)
        self.assertNotIn("other-service-account", rendered)
        self.assertEqual(repr(session), "FactoryAgentSession(authenticated=false)")

    def test_manual_readback_is_pinned_and_never_sends_a_bearer(self):
        transport = FactoryTransport()
        session = FactoryAgentSession(
            FactoryAgentCredentials("alice", "test-secret"), transport=transport
        )

        with self.assertRaisesRegex(ReceiptError, "pinned immutable CDN"):
            session.verify_pdf_manual(
                "https://example.com/projects/history-1/",
                hashlib.sha256(PDF_MANUAL).hexdigest(),
            )

        self.assertEqual(transport.calls, [])


class ReleaseContext:
    def __init__(self, made, product_id="verified-toy", token_usage=None,
                 printed_primary=None, wish_context=None):
        self.made = made
        self.wish = Wish.create(product_id, "A toy with a verified Factory page", context=wish_context)
        self.printed_primary = printed_primary
        self.taste = type("TasteName", (), {"name": "Alice"})()
        self.token_usage = token_usage

    def assert_current(self):
        self.made.assert_current()


class FactoryTransport:
    def __init__(
        self,
        product_id="verified-toy",
        *,
        fail_get=False,
        import_status=201,
        include_thumbnails=True,
        manual_bytes=PDF_MANUAL,
        category_slug=FACTORY_TOY_CATEGORY_SLUG,
        assembly_parts=None,
        part_colors_status=200,
        echo_title=True,
    ):
        self.product_id = product_id
        # Factory reads back the title the import carried; a fake that
        # ignores it stands for a Factory that dropped a title override.
        self.title = "Verified Toy"
        self.echo_title = echo_title
        self.fail_get = fail_get
        self.import_status = import_status
        self.include_thumbnails = include_thumbnails
        self.manual_bytes = manual_bytes
        self.category_slug = category_slug
        self.public = False
        self.calls = []
        self.imports = 0
        self.use_case = None
        self.story_blocks = []
        self.use_case_writes = 0
        self.story_block_writes = 0
        self.project_file_reads = 0
        self.assembly_parts = (
            [dict(part) for part in assembly_parts]
            if assembly_parts is not None
            else None
        )
        self.part_colors_status = part_colors_status
        self.part_color_writes = []
        # What the import carried as extra materials; Factory's design
        # readback returns them, and None when it has none.
        self.extra_materials = None
        self.drop_extra_materials = False

    def design(self):
        design = {
            "id": "design-1",
            "slug": self.product_id,
            "owner_id": "owner-alice",
            "root_id": "design-1",
            "current_history_id": "history-1",
            "published_history_id": "history-1" if self.public else None,
            "status": "public" if self.public else "draft",
            "project_url": "https://cdn.autonomous.ai/projects/history-1/",
            "origin": "import",
            "title": self.title,
            "description": "An exact toy page authored before Factory import.",
            "tags": ["toy"],
            "category": (
                {"slug": self.category_slug}
                if self.category_slug is not None
                else None
            ),
            "author": {"id": "owner-alice"},
            "use_case": self.use_case,
            "story_blocks": self.story_blocks,
            "listing": (
                {
                    "active": True,
                    "price_cents": 2400,
                    "currency": "usd",
                    "sku": "TOY-001",
                }
                if self.public
                else None
            ),
        }
        if self.include_thumbnails:
            design["thumbnail_urls"] = ["https://cdn.example/cover.png"]
        if self.assembly_parts is not None:
            design["assembly_parts"] = [dict(part) for part in self.assembly_parts]
        if self.extra_materials is not None and not self.drop_extra_materials:
            design["extra_materials"] = [dict(item) for item in self.extra_materials]
        return design

    def __call__(self, method, url, headers, body, timeout):
        self.calls.append((method, url, dict(headers), body, timeout))
        if url.endswith("/auth/agent/login"):
            return login_response()
        if url.endswith("/designs/import"):
            self.imports += 1
            fields = multipart_parts(headers, body)
            if self.echo_title and fields.get("title"):
                self.title = fields["title"][0].decode("utf-8")
            extras = fields.get("extra_materials")
            if extras:
                self.extra_materials = json.loads(extras[0])
            if self.import_status != 201:
                return HttpResponse(
                    self.import_status, {}, b'{"error":"request rejected"}'
                )
            return HttpResponse(201, {}, json.dumps(self.design()).encode())
        if method == "GET" and url.endswith("/manual.pdf"):
            self.project_file_reads += 1
            return HttpResponse(
                200, {"Content-Type": "application/pdf"}, self.manual_bytes
            )
        if method == "GET" and "/designs/" in url:
            if self.fail_get:
                raise RuntimeError("readback unavailable")
            return HttpResponse(200, {}, json.dumps(self.design()).encode())
        if method == "PATCH" and url.endswith("/part-colors"):
            written = json.loads(body.decode("utf-8"))["assembly_parts"]
            self.part_color_writes.append(written)
            if self.part_colors_status != 200:
                return HttpResponse(
                    self.part_colors_status, {}, b'{"error":"request rejected"}'
                )
            if self.assembly_parts is None:
                self.assembly_parts = []
            by_order = {part["order"]: part for part in self.assembly_parts}
            for entry in written:
                current = by_order.get(entry["order"])
                if current is None:
                    current = {"order": entry["order"], "mesh_name": None, "part": None, "color": None}
                    self.assembly_parts.append(current)
                    by_order[entry["order"]] = current
                for key in ("mesh_name", "part", "color"):
                    if key in entry:
                        current[key] = entry[key]
            self.assembly_parts.sort(key=lambda part: part["order"])
            return HttpResponse(
                200,
                {},
                canonical_json({"assembly_parts": self.assembly_parts}),
            )
        if method == "PATCH" and url.endswith("/use-case"):
            self.use_case_writes += 1
            self.use_case = json.loads(body.decode("utf-8"))
            return HttpResponse(
                200,
                {},
                canonical_json(
                    {
                        "use_case": self.use_case,
                        "story_blocks": self.story_blocks,
                    }
                ),
            )
        if method == "PUT" and url.endswith("/story-blocks"):
            self.story_block_writes += 1
            self.story_blocks = json.loads(body.decode("utf-8"))["story_blocks"]
            return HttpResponse(
                200,
                {},
                canonical_json(
                    {
                        "use_case": self.use_case,
                        "story_blocks": self.story_blocks,
                    }
                ),
            )
        if method == "POST" and url.endswith("/publish"):
            self.public = True
            return HttpResponse(200, {}, b"{}")
        raise AssertionError("unexpected Factory call %s %s" % (method, url))


class _SlowListingTransport(FactoryTransport):
    """Factory accepts the publish and the listing activates some reads later."""

    def __init__(self, *, draft_reads, unavailable_reads=0):
        super().__init__()
        self.draft_reads = draft_reads
        self.unavailable_reads = unavailable_reads
        self.publish_posts = 0
        self.accepted = False

    def __call__(self, method, url, headers, body, timeout):
        if method == "POST" and url.endswith("/publish"):
            self.publish_posts += 1
            self.accepted = True
            return HttpResponse(200, {}, b"{}")
        if self.accepted and method == "GET" and "/designs/" in url:
            if self.unavailable_reads:
                self.unavailable_reads -= 1
                return HttpResponse(503, {}, b"{}")
            self.public = not self.draft_reads
            self.draft_reads = max(0, self.draft_reads - 1)
        return super().__call__(method, url, headers, body, timeout)


def backend_import_workspace(content):
    """Port the backend's lexical WalkDir source-root selection, not its CAD."""
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        files = {name: archive.read(name) for name in archive.namelist()}
    def walk(prefix=""):
        children = sorted({name[len(prefix):].split("/", 1)[0] for name in files if name.startswith(prefix)})
        for child in children:
            path = prefix + child
            if path in files:
                yield path
            else:
                yield from walk(path + "/")
    root = ""
    for path in walk():
        if path.lower().endswith(".py") and b"def gen_step" in files[path]:
            root = path.rsplit("/", 1)[0] + "/" if "/" in path else ""
            break
    result = {name[len(root):]: value for name, value in files.items() if name.startswith(root)}
    if root and "project.json" in files:
        result["project.json"] = files["project.json"]
    return root, result


class RootSelectingFactoryTransport(FactoryTransport):
    """Exercise real importer root loss and append-only version semantics."""
    def __init__(self):
        super().__init__(include_thumbnails=False)
        self.history = "history-1"
        self.versions = 0
        self.snapshots = {}
        self.selected_roots = []
        self.version_failure = None
        self.fail_version_readback = False

    def design(self):
        design = super().design()
        design["current_history_id"] = self.history
        design["project_url"] = "https://cdn.autonomous.ai/projects/%s/" % self.history
        if self.public:
            design["published_history_id"] = self.history
        return design

    def _ingest(self, headers, body):
        parts = multipart_parts(headers, body)
        root, files = backend_import_workspace(parts["file"][0])
        self.selected_roots.append(root)
        self.snapshots[self.history] = files

    def __call__(self, method, url, headers, body, timeout):
        if method == "POST" and url.endswith("/designs/import"):
            self._ingest(headers, body)
        elif method == "POST" and url.endswith("/verified-toy/import"):
            self.calls.append((method, url, dict(headers), body, timeout))
            self.versions += 1
            if self.version_failure == "before-send":
                raise TimeoutError("private transport detail")
            if isinstance(self.version_failure, int):
                return HttpResponse(self.version_failure, {}, b"private version failure response")
            self.history = "history-%d" % (self.versions + 1)
            self._ingest(headers, body)
            if self.version_failure == "lost-response":
                raise TimeoutError("private transport detail")
            return HttpResponse(200, {}, canonical_json(self.design()))
        elif method == "GET" and url.startswith("https://cdn.autonomous.ai/projects/"):
            self.calls.append((method, url, dict(headers), body, timeout))
            path = url.split("/projects/", 1)[1]
            history, relative = path.split("/", 1)
            content = self.snapshots.get(history, {}).get(relative)
            if self.fail_version_readback and self.versions:
                content = None
            return HttpResponse(200 if content is not None else 404, {}, content or b"not found")
        return super().__call__(method, url, headers, body, timeout)


class FactoryReleaseTest(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve()
        product = self.root / "product"
        product.mkdir()
        (product / "project.json").write_text(
            '{"id":"verified-toy","name":"Verified Toy"}\n', encoding="utf-8"
        )
        (product / "assembled.step").write_bytes(TETRA_STEP)
        (product / "main.py").write_text(
            "def gen_step():\n    raise RuntimeError('must not execute')\n",
            encoding="utf-8",
        )
        (product / "unrelated.py").write_text(
            "raise RuntimeError('must not upload')\n", encoding="utf-8"
        )
        (product / "page.json").write_text(
            '{"title":"creator copy"}\n', encoding="utf-8"
        )
        (product / "review.json").write_text(
            '{"verdict":"creator review"}\n', encoding="utf-8"
        )
        (product / "marketing-copy.md").write_text(
            "# Creator marketing copy\n", encoding="utf-8"
        )
        for name in ("review", "renders", "product-media"):
            folder = product / name
            folder.mkdir()
            (folder / "local.png").write_bytes((name + " bytes").encode())
        made_product = {
            "title": "Verified Toy",
            "summary": "A small exact toy.",
            "description": "A small exact toy. By Alice.",
            "components": ["one puzzle", "one rule card"],
            "instructions": "Turn it.",
            "rules": {"goal": "align the star"},
            "limitations": ["digital Playtest only"],
        }
        (product / "product.json").write_text(
            json.dumps(made_product, sort_keys=True) + "\n", encoding="utf-8"
        )
        self.made = Made.from_root(product, made_product)
        self.context = ReleaseContext(self.made)
        self.release = self.root / "release"
        self.release.mkdir()
        (self.release / "MANUAL.md").write_text("# Verified Toy\n\nTurn it.\n")
        self.playtest_sha256 = "e" * 64
        self.page = {
            "schema_version": 3,
            "kind": "workshop.release-package",
            "status": "page-ready",
            "title": "Verified Toy",
            "summary": "An exact toy page authored before Factory import.",
            "hero": {
                "headline": "Turn the star",
                "body": "A small exact puzzle for one tabletop.",
                "visual_direction": "Show only the exact sealed assembly.",
                "evidence_refs": ["made:product.json"],
            },
            "cinematic": {
                "headline": "One turn changes the pattern",
                "body": "Rotate the puzzle and watch the star align.",
                "visual_direction": "Use the exact model at a low three-quarter angle.",
                "evidence_refs": ["made:product.json"],
            },
            "use_case": {
                "headline": "A quick tabletop challenge",
                "body": (
                    "Set down the exact sealed puzzle, follow the included rule card, "
                    "and rotate one piece at a time until the star aligns. The compact "
                    "tabletop format supports a focused solo challenge without adding "
                    "any unverified physical claim."
                ),
                "visual_direction": "Show one puzzle and one rule card only.",
                "evidence_refs": ["made:product.json"],
            },
            "story_blocks": [
                {
                    "headline": "Digitally checked",
                    "body": (
                        "The sealed digital design passed the required mechanical check "
                        "recorded by Workshop. This page reports that bounded digital "
                        "evidence exactly and does not claim a successful physical print, "
                        "durability result, or human playtest."
                    ),
                    "visual_direction": "Pair the exact model with a restrained check mark.",
                    "evidence_refs": ["playtest:mechanical-check"],
                }
            ],
            "what_arrives": ["one puzzle", "one rule card"],
            "limitations": ["digital Playtest only"],
            "product_artifact_sha256": self.made.artifact_sha256,
            "playtest_evidence_artifact_sha256": self.playtest_sha256,
            "claims": {"mechanical-check": {"passed": True}},
        }
        (self.release / "product.json").write_bytes(canonical_json(self.page))
        self.manifest = build_artifact_manifest(
            self.release, created_at="content-addressed"
        )
        self.ledger = EffectLedger(self.root / "state" / "factory-effects.sqlite3")

    def writer(self, transport):
        return FactoryReleaseWriter(
            self.ledger,
            "alice",
            FactoryAgentCredentials("alice", "test-secret"),
            transport=transport,
        )

    def use_pdf_first_release(self):
        manual = PDF_MANUAL
        (self.release / "MANUAL.md").unlink()
        (self.release / "MANUAL.pdf").write_bytes(manual)
        self.page = {
            "schema_version": 4,
            "kind": "workshop.release-package",
            "status": "manual-ready",
            "title": "Verified Toy",
            "summary": "An exact toy page authored before Factory import.",
            "what_arrives": ["one puzzle", "one rule card"],
            "limitations": ["digital Playtest only"],
            "product_artifact_sha256": self.made.artifact_sha256,
            "playtest_evidence_artifact_sha256": self.playtest_sha256,
            "claims": {"mechanical-check": {"passed": True}},
        }
        (self.release / "product.json").write_bytes(canonical_json(self.page))
        self.manifest = build_artifact_manifest(
            self.release, created_at="content-addressed"
        )
        return manual

    def test_workshop_service_account_can_publish_for_another_inventor(self):
        receipt = FactoryReleaseWriter(
            self.ledger,
            "mira-fold",
            FactoryAgentCredentials("alice", "test-secret"),
            transport=FactoryTransport(),
        )(self.context, self.release, self.manifest)

        self.assertTrue(receipt.is_verified_draft)
        self.assertEqual(receipt.owner_id, "owner-alice")

    def _reseal_product(self, made_product=None):
        product = self.made.artifact_root
        if made_product is None:
            made_product = json.loads(
                (product / "product.json").read_text(encoding="utf-8")
            )
        self.made = Made.from_root(product, made_product)
        self.context = ReleaseContext(self.made)
        release_page_path = self.release / "product.json"
        release_page = json.loads(release_page_path.read_text(encoding="utf-8"))
        release_page["product_artifact_sha256"] = self.made.artifact_sha256
        release_page_path.write_bytes(canonical_json(release_page))
        self.page = release_page
        self.manifest = build_artifact_manifest(
            self.release, created_at="content-addressed"
        )

    def _add_make_artifact_tree(self):
        product = self.made.artifact_root
        project = product / "cad/project"
        (project / "parts").mkdir(parents=True)
        (project / "__cadgen__").mkdir()
        sources = {
            "cad/project/assembled.step.py": b"from build import gen_step\n",
            "cad/project/build.py": b"def gen_step():\n    return None\n",
            "cad/project/parts/token.py": b"def token():\n    return None\n",
        }
        for relative, content in sources.items():
            (product / relative).write_bytes(content)
        (project / "__cadgen__/cached.py").write_bytes(b"generated cache\n")
        (project / "__pycache__").mkdir()
        (project / "__pycache__/cached.py").write_bytes(b"bytecode cache\n")
        self.made = Made.from_root(product, self.made.product)
        self.context = ReleaseContext(self.made)
        release_page_path = self.release / "product.json"
        release_page = json.loads(release_page_path.read_text(encoding="utf-8"))
        release_page["product_artifact_sha256"] = self.made.artifact_sha256
        release_page_path.write_bytes(canonical_json(release_page))
        self.page = release_page
        self.manifest = build_artifact_manifest(
            self.release, created_at="content-addressed"
        )
        return sources

    def test_private_import_is_complete_make_handoff_hash_bound_and_idempotent(self):
        transport = FactoryTransport()
        receipt = self.writer(transport)(self.context, self.release, self.manifest)
        self.assertTrue(receipt.is_verified_draft)
        self.assertEqual(receipt.adapter, "factory")
        self.assertEqual(receipt.details["release_sha256"], self.manifest.artifact_sha256)
        self.assertEqual(receipt.details["playtest_evidence_sha256"], self.playtest_sha256)
        self.assertEqual(
            receipt.details["page_url"],
            "https://www.autonomous.ai/toys/product/verified-toy",
        )
        self.assertEqual(receipt.details["primary_model_path"], "assembled.step")
        self.assertEqual(
            receipt.details["factory_category_slug"],
            FACTORY_TOY_CATEGORY_SLUG,
        )
        self.assertRegex(receipt.details["effect_request_sha256"], r"^[0-9a-f]{64}$")
        self.assertRegex(receipt.details["factory_content_sha256"], r"^[0-9a-f]{64}$")
        self.assertEqual(
            receipt.details["manual_sha256"],
            hashlib.sha256((self.release / "MANUAL.md").read_bytes()).hexdigest(),
        )
        import_call = next(call for call in transport.calls if call[1].endswith("/designs/import"))
        self.assertEqual(import_call[2]["User-Agent"], FACTORY_USER_AGENT)
        self.assertRegex(import_call[2]["Idempotency-Key"], r"^autonomous-workshop-[0-9a-f]{64}$")
        parts = multipart_parts(import_call[2], import_call[3])
        self.assertNotIn("prompt", parts)
        self.assertEqual(parts["category"], [b"toys"])
        self.assertEqual(parts["title"], [b"Verified Toy"])
        self.assertEqual(
            parts["description"],
            [b"An exact toy page authored before Factory import."],
        )
        with zipfile.ZipFile(io.BytesIO(parts["file"][0])) as archive:
            names = set(archive.namelist())
            self.assertIn("assembled.step", names)
            self.assertIn("workshop-release-page.json", names)
            self.assertIn("workshop-product-facts.json", names)
            self.assertIn("MANUAL.md", names)
            self.assertEqual(
                json.loads(archive.read("project.json")),
                {
                    "id": "verified-toy",
                    "name": "Verified Toy",
                    "summary": "An exact toy page authored before Factory import.",
                    "what_arrives": ["one puzzle", "one rule card"],
                    "limitations": ["digital Playtest only"],
                },
            )
            self.assertIn("main.py", names)
            self.assertIn("page.json", names)
            self.assertIn("review.json", names)
            self.assertIn("marketing-copy.md", names)
            self.assertIn("renders/local.png", names)
            self.assertIn("review/local.png", names)
            self.assertIn("product-media/local.png", names)
            self.assertIn("_workshop/make/project.json", names)
            self.assertEqual(
                archive.read("_workshop/make/project.json"),
                (self.made.artifact_root / "project.json").read_bytes(),
            )
            facts = json.loads(archive.read("workshop-product-facts.json"))
            self.assertEqual(facts["primary_model"]["path"], "assembled.step")
            self.assertEqual(
                archive.read("workshop-release-page.json"),
                canonical_json(self.page),
            )
            self.assertEqual(
                archive.read("MANUAL.md"),
                (self.release / "MANUAL.md").read_bytes(),
            )
        self.assertEqual(
            receipt.details["product_page_sha256"],
            hashlib.sha256(canonical_json(self.page)).hexdigest(),
        )
        self.assertEqual(receipt.details["content_owner"], "workshop-manager")
        self.assertEqual(
            transport.use_case,
            {
                "label": self.page["use_case"]["headline"],
                "body": self.page["use_case"]["body"],
                "image": "https://cdn.example/cover.png",
            },
        )
        self.assertEqual(
            transport.story_blocks,
            [
                {
                    "lead": self.page["story_blocks"][0]["headline"],
                    "body": self.page["story_blocks"][0]["body"],
                }
            ],
        )
        replay = self.writer(transport)(self.context, self.release, self.manifest)
        self.assertEqual(replay, receipt)
        self.assertEqual(transport.imports, 1)
        self.assertEqual(transport.use_case_writes, 1)
        self.assertEqual(transport.story_block_writes, 1)
        legacy_intent = self.ledger.latest("verified-toy", "factory-import")
        self.assertNotIn("manual_path", legacy_intent.request)
        self.assertNotIn("manual_path", receipt.details)

    def test_public_title_override_renames_only_the_factory_listing(self):
        self.context.public_title = "Renamed Toy"
        transport = FactoryTransport()
        receipt = self.writer(transport)(self.context, self.release, self.manifest)
        self.assertTrue(receipt.is_verified_draft)
        import_call = next(
            call for call in transport.calls if call[1].endswith("/designs/import")
        )
        parts = multipart_parts(import_call[2], import_call[3])
        self.assertEqual(parts["title"], [b"Renamed Toy"])
        with zipfile.ZipFile(io.BytesIO(parts["file"][0])) as archive:
            # Make's own sealed page bytes never change.
            self.assertEqual(
                archive.read("workshop-release-page.json"),
                canonical_json(self.page),
            )
            facts = json.loads(archive.read("workshop-product-facts.json"))
            self.assertEqual(facts["release"]["title"], "Verified Toy")
            self.assertEqual(facts["release"]["public_title"], "Renamed Toy")

    def test_a_factory_that_drops_the_public_title_is_not_a_verified_draft(self):
        self.context.public_title = "Renamed Toy"
        transport = FactoryTransport(echo_title=False)
        with self.assertRaisesRegex(AmbiguousEffectError, "exact readback is not proven"):
            self.writer(transport)(self.context, self.release, self.manifest)
        self.assertEqual(transport.imports, 1)
        self.assertEqual(self.ledger.latest("verified-toy", "factory-import").state, "unknown")

    def test_without_public_title_the_listing_is_byte_for_byte_unchanged(self):
        transport = FactoryTransport()
        # The baseline writes its own ledger: sharing self.ledger would replay
        # its receipt and the second writer would never import.
        baseline_receipt = FactoryReleaseWriter(
            EffectLedger(self.root / "state" / "baseline-effects.sqlite3"),
            "alice",
            FactoryAgentCredentials("alice", "test-secret"),
            transport=FactoryTransport(),
        )(self.context, self.release, self.manifest)
        receipt = self.writer(transport)(self.context, self.release, self.manifest)
        self.assertEqual(receipt.details, baseline_receipt.details)
        import_call = next(
            call for call in transport.calls if call[1].endswith("/designs/import")
        )
        parts = multipart_parts(import_call[2], import_call[3])
        self.assertEqual(parts["title"], [b"Verified Toy"])
        with zipfile.ZipFile(io.BytesIO(parts["file"][0])) as archive:
            facts = json.loads(archive.read("workshop-product-facts.json"))
            self.assertNotIn("public_title", facts["release"])

    def test_pdf_first_import_carries_exact_binary_manual_without_rich_content(self):
        manual = self.use_pdf_first_release()
        transport = FactoryTransport()

        receipt = self.writer(transport)(self.context, self.release, self.manifest)

        self.assertTrue(receipt.is_verified_draft)
        self.assertEqual(receipt.details["manual_path"], "MANUAL.pdf")
        self.assertEqual(
            receipt.details["manual_sha256"], hashlib.sha256(manual).hexdigest()
        )
        self.assertEqual(
            receipt.details["manual_url"],
            "https://cdn.autonomous.ai/projects/history-1/manual.pdf",
        )
        self.assertEqual(
            receipt.details["manual_readback_sha256"],
            hashlib.sha256(manual).hexdigest(),
        )
        self.assertNotIn("factory_content", receipt.details)
        self.assertNotIn("factory_content_sha256", receipt.details)
        self.assertEqual(transport.use_case_writes, 0)
        self.assertEqual(transport.story_block_writes, 0)
        intent = self.ledger.latest("verified-toy", "factory-import")
        self.assertEqual(intent.request["manual_path"], "MANUAL.pdf")
        self.assertEqual(intent.request["manual_sha256"], hashlib.sha256(manual).hexdigest())
        import_call = next(
            call for call in transport.calls if call[1].endswith("/designs/import")
        )
        parts = multipart_parts(import_call[2], import_call[3])
        with zipfile.ZipFile(io.BytesIO(parts["file"][0])) as archive:
            self.assertIn("MANUAL.pdf", archive.namelist())
            self.assertNotIn("MANUAL.md", archive.namelist())
            self.assertEqual(archive.read("MANUAL.pdf"), manual)
            self.assertIn("assembled.step", archive.namelist())
            self.assertEqual(
                archive.read("assembled.step"),
                (self.made.artifact_root / "assembled.step").read_bytes(),
            )
            facts = json.loads(archive.read("workshop-product-facts.json"))
            self.assertEqual(
                facts["manual"],
                {
                    "path": "MANUAL.pdf",
                    "sha256": hashlib.sha256(manual).hexdigest(),
                },
            )
            self.assertEqual(
                facts["primary_model"]["path"],
                "assembled.step",
            )
            self.assertEqual(facts["release"], self.page)

        replay = self.writer(transport)(self.context, self.release, self.manifest)
        self.assertEqual(replay, receipt)
        self.assertEqual(transport.imports, 1)
        self.assertEqual(transport.project_file_reads, 1)
        manual_call = next(
            call for call in transport.calls if call[1].endswith("/manual.pdf")
        )
        self.assertNotIn("Authorization", manual_call[2])

    def use_make_output_release(self, design_notes=None, print_overrides=None):
        hero = self.made.artifact_root / "cad/project/snap/iso.png"
        hero.parent.mkdir(parents=True, exist_ok=True)
        hero.write_bytes(PNG_COVER)
        self._reseal_product()
        (self.release / "MANUAL.md").unlink()
        self.page = {
            "schema_version": 6, "kind": "workshop.release-package",
            "status": "make-output-ready", "title": "Verified Toy",
            "summary": "An exact toy page authored before Factory import.",
            "what_arrives": [], "limitations": [],
            "product_artifact_sha256": self.made.artifact_sha256,
            "playtest_status": "not-run",
            "playtest_evidence_artifact_sha256": playtest_omission_sha256(),
            "claims": direct_release_claims(), "source_document": None,
        }
        if design_notes is not None:
            self.page["design_notes"] = design_notes
        if print_overrides is not None:
            self.page["print_overrides"] = print_overrides
        content = canonical_json(self.page)
        (self.release / "product.json").write_bytes(content)
        self.manifest = build_artifact_manifest(self.release, created_at="content-addressed")
        return content

    def test_make_output_publishes_exact_assets_without_pdf_geometry_or_rich_content(self):
        # An existing PDF is an opaque Make artifact, not a new mandatory
        # manual or another opportunity to invoke a PDF quality gate.
        (self.made.artifact_root / "MANUAL.pdf").write_bytes(b"%PDF-existing Make artifact, copied as-is")
        self._reseal_product()
        anchor = self.use_make_output_release()
        transport = FactoryTransport(include_thumbnails=False)
        anchor_calls = []
        def send(method, url, headers, body, timeout):
            if url.endswith("/workshop-release-page.json"):
                anchor_calls.append((method, url, headers))
                return HttpResponse(200, {"Content-Type": "application/json"}, anchor)
            return transport(method, url, headers, body, timeout)
        with mock.patch.object(FactoryAgentSession, "verify_pdf_manual", side_effect=AssertionError("PDF must not run")):
            receipt = self.writer(send)(self.context, self.release, self.manifest)
            public = FactoryPublicTransition(self.ledger, FactoryAgentSession(FactoryAgentCredentials("alice", "test-secret"), transport=send)).publish(receipt)
            self.assertTrue(public.is_verified_public)
            self.assertEqual(public.details["publication_anchor_readback_sha256"], hashlib.sha256(anchor).hexdigest())
            self.assertNotIn("manual_sha256", public.details)
            self.assertNotIn("manual_path", public.details)
            self.assertNotIn("factory_content", public.details)
            self.assertEqual(transport.use_case_writes, 0)
            self.assertEqual(transport.story_block_writes, 0)
            self.assertEqual(transport.part_color_writes, [])
            self.assertTrue(anchor_calls)
            self.assertTrue(all("Authorization" not in call[2] for call in anchor_calls))
            import_call = next(call for call in transport.calls if call[1].endswith("/designs/import"))
            parts = multipart_parts(import_call[2], import_call[3])
            with zipfile.ZipFile(io.BytesIO(parts["file"][0])) as archive:
                self.assertNotIn("MANUAL.pdf", archive.namelist())
                self.assertNotIn("MANUAL.md", archive.namelist())
                self.assertEqual(archive.read("workshop-release-page.json"), anchor)
                self.assertEqual(
                    archive.read(FACTORY_COVER_RENDER_PATH), PNG_COVER
                )
                facts = json.loads(archive.read("workshop-product-facts.json"))
                for entry in facts["make_artifacts"]["files"]:
                    self.assertEqual(archive.read(entry["archive_path"]), (self.made.artifact_root / entry["source_path"]).read_bytes())
            self.assertEqual(
                receipt.details["cover_render_sha256"],
                hashlib.sha256(PNG_COVER).hexdigest(),
            )
            self.assertEqual(
                receipt.details["cover_render_source_path"],
                "cad/project/snap/iso.png",
            )

    def test_project_notes_carry_the_pages_design_notes_exactly(self):
        page = {"title": "Toy", "summary": "A toy.", "what_arrives": [], "limitations": []}
        self.assertEqual(
            _project_notes("toy", page), {"id": "toy", "name": "Toy", "summary": "A toy."}
        )
        notes = {"print_settings": "Prints in PETG.", "assembly": "1. Press the cork in."}
        self.assertEqual(
            _project_notes("toy", {**page, "design_notes": notes}),
            {"id": "toy", "name": "Toy", "summary": "A toy.", **notes},
        )

    def test_make_output_import_sends_the_sealed_design_notes_in_project_json(self):
        notes = {"print_settings": "Prints in PETG.", "assembly": "1. Press the cork in."}
        anchor = self.use_make_output_release(notes)
        transport = FactoryTransport(include_thumbnails=False)

        def send(method, url, headers, body, timeout):
            if url.endswith("/workshop-release-page.json"):
                return HttpResponse(200, {"Content-Type": "application/json"}, anchor)
            return transport(method, url, headers, body, timeout)

        self.writer(send)(self.context, self.release, self.manifest)
        import_call = next(call for call in transport.calls if call[1].endswith("/designs/import"))
        parts = multipart_parts(import_call[2], import_call[3])
        with zipfile.ZipFile(io.BytesIO(parts["file"][0])) as archive:
            project = json.loads(archive.read("project.json"))
        self.assertEqual(project["print_settings"], "Prints in PETG.")
        self.assertEqual(project["assembly"], "1. Press the cork in.")

    def test_project_notes_carry_the_pages_print_overrides_as_their_own_object(self):
        page = {"title": "Toy", "summary": "A toy.", "what_arrives": [], "limitations": []}
        notes = {"print_settings": "Prints in PETG."}
        self.assertEqual(
            _project_notes("toy", {**page, "design_notes": notes, "print_overrides": {"infill_percent": 8}}),
            {
                "id": "toy", "name": "Toy", "summary": "A toy.", **notes,
                "print_overrides": {"infill_percent": 8},
            },
        )

    def test_make_output_import_sends_the_sealed_infill_in_project_json(self):
        anchor = self.use_make_output_release(
            {"print_settings": "Prints in PETG."}, {"infill_percent": 8}
        )
        transport = FactoryTransport(include_thumbnails=False)

        def send(method, url, headers, body, timeout):
            if url.endswith("/workshop-release-page.json"):
                return HttpResponse(200, {"Content-Type": "application/json"}, anchor)
            return transport(method, url, headers, body, timeout)

        self.writer(send)(self.context, self.release, self.manifest)
        import_call = next(call for call in transport.calls if call[1].endswith("/designs/import"))
        parts = multipart_parts(import_call[2], import_call[3])
        with zipfile.ZipFile(io.BytesIO(parts["file"][0])) as archive:
            project = json.loads(archive.read("project.json"))
        self.assertEqual(project["print_overrides"], {"infill_percent": 8})
        self.assertEqual(project["print_settings"], "Prints in PETG.")

    def test_make_output_import_without_an_infill_sends_no_override(self):
        anchor = self.use_make_output_release({"print_settings": "Prints in PETG."})
        transport = FactoryTransport(include_thumbnails=False)

        def send(method, url, headers, body, timeout):
            if url.endswith("/workshop-release-page.json"):
                return HttpResponse(200, {"Content-Type": "application/json"}, anchor)
            return transport(method, url, headers, body, timeout)

        self.writer(send)(self.context, self.release, self.manifest)
        import_call = next(call for call in transport.calls if call[1].endswith("/designs/import"))
        parts = multipart_parts(import_call[2], import_call[3])
        with zipfile.ZipFile(io.BytesIO(parts["file"][0])) as archive:
            project = json.loads(archive.read("project.json"))
        self.assertNotIn("print_overrides", project)

    def test_make_output_refuses_a_page_with_malformed_print_overrides(self):
        self.use_make_output_release(print_overrides={"infill_percent": 3})
        with self.assertRaises(ContractError):
            self.writer(FactoryTransport(include_thumbnails=False))(
                self.context, self.release, self.manifest
            )

    def test_make_output_refuses_a_page_with_malformed_design_notes(self):
        self.use_make_output_release({"material": "PETG"})
        with self.assertRaises(ContractError):
            self.writer(FactoryTransport(include_thumbnails=False))(
                self.context, self.release, self.manifest
            )

    def test_make_output_requires_one_sealed_canonical_cover(self):
        self.use_make_output_release()
        (self.made.artifact_root / "cad/project/snap/iso.png").unlink()
        self._reseal_product()

        with self.assertRaisesRegex(
            ContractError, "exactly one sealed snap/iso.png"
        ):
            self.writer(FactoryTransport(include_thumbnails=False))(
                self.context, self.release, self.manifest
            )

    def test_make_output_rejects_changed_public_anchor(self):
        self.use_make_output_release()
        transport = FactoryTransport(include_thumbnails=False)
        def send(method, url, headers, body, timeout):
            if url.endswith("/workshop-release-page.json"):
                return HttpResponse(200, {}, b"different")
            return transport(method, url, headers, body, timeout)
        with self.assertRaises((ReceiptError, AmbiguousEffectError)):
            self.writer(send)(self.context, self.release, self.manifest)

    def test_missing_make_output_anchor_preserves_safe_cause_and_never_reimports(self):
        self.use_make_output_release()
        transport = FactoryTransport(include_thumbnails=False)
        def send(method, url, headers, body, timeout):
            if url.endswith("/workshop-release-page.json"):
                return HttpResponse(404, {}, b"private provider response must not be logged")
            return transport(method, url, headers, body, timeout)
        writer = self.writer(send)
        for _ in range(2):
            with self.assertRaisesRegex(AmbiguousEffectError, "anchor readback returned HTTP 404"):
                writer(self.context, self.release, self.manifest)
        intent = self.ledger.latest("verified-toy", "factory-import")
        self.assertEqual(intent.state, "unknown")
        self.assertIn("anchor readback returned HTTP 404", intent.error)
        self.assertNotIn("private provider response", intent.error)
        self.assertEqual(transport.imports, 1)

    def test_readback_failure_diagnostics_withhold_arbitrary_exception_text(self):
        self.use_make_output_release()
        transport = FactoryTransport(include_thumbnails=False)
        with mock.patch.object(FactoryReleaseWriter, "_readback_private", side_effect=RuntimeError("Bearer test-secret private-user-value")):
            with self.assertRaisesRegex(AmbiguousEffectError, "RuntimeError: diagnostic details withheld") as raised:
                self.writer(transport)(self.context, self.release, self.manifest)
        intent = self.ledger.latest("verified-toy", "factory-import")
        self.assertNotIn("test-secret", intent.error)
        self.assertNotIn("test-secret", str(raised.exception))
        self.assertNotIn("private-user-value", intent.error)

    def test_make_output_unknown_import_reconciles_without_reupload(self):
        anchor = self.use_make_output_release()
        transport = FactoryTransport(include_thumbnails=False, fail_get=True)
        def send(method, url, headers, body, timeout):
            if url.endswith("/workshop-release-page.json"):
                return HttpResponse(200, {}, anchor)
            return transport(method, url, headers, body, timeout)
        with self.assertRaises(AmbiguousEffectError):
            self.writer(send)(self.context, self.release, self.manifest)
        self.assertEqual(transport.imports, 1)
        transport.fail_get = False
        receipt = self.writer(send)(self.context, self.release, self.manifest)
        self.assertTrue(receipt.is_verified_draft)
        self.assertEqual(transport.imports, 1)
        self.assertEqual(self.writer(send)(self.context, self.release, self.manifest), receipt)
        self.assertEqual(transport.imports, 1)

    def test_make_output_changed_anchor_stops_before_publication(self):
        anchor = [self.use_make_output_release()]
        transport = FactoryTransport(include_thumbnails=False)
        def send(method, url, headers, body, timeout):
            if url.endswith("/workshop-release-page.json"):
                return HttpResponse(200, {}, anchor[0])
            return transport(method, url, headers, body, timeout)
        receipt = self.writer(send)(self.context, self.release, self.manifest)
        anchor[0] = b"changed"
        transition = FactoryPublicTransition(self.ledger, FactoryAgentSession(FactoryAgentCredentials("alice", "test-secret"), transport=send))
        with self.assertRaises(AmbiguousEffectError):
            transition.publish(receipt)
        self.assertFalse(transport.public)
        self.assertFalse(any(call[1].endswith("/publish") for call in transport.calls))

    def use_nested_make_output(self):
        product = self.made.artifact_root
        (product / "cad").mkdir()
        (product / "main.py").rename(product / "cad/main.py")
        (product / "README.md").write_bytes(b"Exact original Make documentation.\n")
        self._reseal_product()
        self.use_make_output_release()

    def legacy_flattened_import(self, transport):
        self.use_nested_make_output()
        # Reproduce the pre-marker writer without changing any saved intent.
        with mock.patch.object(self.ledger, "latest", return_value=mock.Mock(request={})):
            with self.assertRaisesRegex(AmbiguousEffectError, "anchor readback returned HTTP 404"):
                self.writer(transport)(self.context, self.release, self.manifest)
        original = self.ledger.latest("verified-toy", "factory-import")
        self.assertEqual(original.state, "unknown")
        self.assertNotIn("import_root_mapping", original.request)
        self.assertEqual(transport.selected_roots, ["cad/"])
        return original

    def test_root_marker_keeps_nested_cad_and_all_original_make_bytes(self):
        self.use_nested_make_output()
        transport = RootSelectingFactoryTransport()
        receipt = self.writer(transport)(self.context, self.release, self.manifest)
        self.assertTrue(receipt.is_verified_draft)
        self.assertEqual(transport.selected_roots, [""])
        files = transport.snapshots["history-1"]
        self.assertIn("assembled.step", files)
        self.assertIn("README.md", files)
        self.assertIn("workshop-release-page.json", files)
        facts = json.loads(files["workshop-product-facts.json"])
        for entry in facts["make_artifacts"]["files"]:
            self.assertEqual(files[entry["archive_path"]], (self.made.artifact_root / entry["source_path"]).read_bytes())

    def test_the_handoff_names_no_host_path(self):
        """Release's path hygiene covers what crosses to Factory, too.

        Make's round records name the run workspace and home directories;
        the handoff redacts them as the public archive does, declares the
        sealed hash beside the public one, and never rewrites a STEP.
        """

        self.use_nested_make_output()
        product = self.made.artifact_root
        record = product / "cad/measure/make-round-state.json"
        record.parent.mkdir(parents=True)
        record.write_bytes(json.dumps({
            "project": "%s/cad" % product,
            "home": "%s/harnesses/workshop/.venv/bin/python" % Path.home(),
            "other": "/home/builder-two/runs/x/summary.json",
            "mac": "/Users/someone/cad/part.step.py",
        }).encode())
        log = product / "cad/measure/gen.log"
        log.write_bytes(b"built %s/cad/part.step\n" % str(product).encode())
        sealed = {path: path.read_bytes() for path in (record, log)}
        step = (product / "assembled.step").read_bytes()
        self._reseal_product()
        # A Workshop ReleaseContext names its run root; Made lives inside it.
        self.context.workspace = product.parent
        transport = RootSelectingFactoryTransport()
        receipt = self.writer(transport)(self.context, self.release, self.manifest)
        self.assertTrue(receipt.is_verified_draft)
        files = transport.snapshots["history-1"]
        host = re.compile(rb"(?:/Users|/home)/[^/\s\"'<>`)]+/")
        for name, content in files.items():
            self.assertIsNone(host.search(content), name)
            self.assertNotIn(str(Path.home()).encode(), content, name)
            self.assertNotIn(str(product).encode(), content, name)
        self.assertEqual(files["assembled.step"], step)
        facts = json.loads(files["workshop-product-facts.json"])
        declared = {entry["source_path"]: entry for entry in facts["make_artifacts"]["files"]}
        for path, content in sealed.items():
            entry = declared[path.relative_to(product).as_posix()]
            self.assertEqual(entry["source_sha256"], hashlib.sha256(content).hexdigest())
            self.assertEqual(entry["sha256"], hashlib.sha256(files[entry["archive_path"]]).hexdigest())
            self.assertTrue(entry["redactions"])
        self.assertIn(b"<HOME>/", files[declared["cad/measure/make-round-state.json"]["archive_path"]])
        # Sealed Made bytes are untouched; only what crosses is redacted.
        for path, content in sealed.items():
            self.assertEqual(path.read_bytes(), content)

    def test_root_marker_collision_rehomes_earlier_make_sources_without_byte_changes(self):
        self.use_nested_make_output()
        product = self.made.artifact_root
        (product / "000").mkdir()
        (product / "000/earlier.py").write_bytes(b"def gen_step():\n    return 'earlier original source'\n")
        (product / "000_workshop_import_root.py").write_bytes(b"# Original Make file, preserved exactly\n")
        self._reseal_product()
        transport = RootSelectingFactoryTransport()
        self.writer(transport)(self.context, self.release, self.manifest)
        files = transport.snapshots["history-1"]
        self.assertEqual(transport.selected_roots, [""])
        facts = json.loads(files["workshop-product-facts.json"])
        mapping = {entry["source_path"]: entry["archive_path"] for entry in facts["make_artifacts"]["files"]}
        self.assertEqual(mapping["000/earlier.py"], "_workshop/make/000/earlier.py")
        self.assertEqual(mapping["000_workshop_import_root.py"], "_workshop/make/000_workshop_import_root.py")
        self.assertEqual(mapping["assembled.step"], "assembled.step")
        for source, archive in mapping.items():
            self.assertEqual(files[archive], (product / source).read_bytes())

    def test_legacy_root_loss_repairs_same_private_design_with_distinct_intent(self):
        transport = RootSelectingFactoryTransport()
        original = self.legacy_flattened_import(transport)
        saved = original.request, original.response, original.pack_sha256
        receipt = self.writer(transport)(self.context, self.release, self.manifest)
        self.assertTrue(receipt.is_verified_draft)
        self.assertEqual(transport.imports, 1)
        self.assertEqual(transport.versions, 1)
        self.assertEqual(transport.selected_roots, ["cad/", ""])
        version = self.ledger.latest("verified-toy", "factory-import-version")
        self.assertEqual(version.state, "succeeded")
        self.assertNotEqual(version.pack_sha256, original.pack_sha256)
        self.assertEqual(version.request["source_import_intent_id"], original.intent_id)
        self.assertEqual(receipt.details["effect_request_sha256"], version.request_sha256)
        preserved = self.ledger.get(original.intent_id)
        self.assertEqual((preserved.request, preserved.response, preserved.pack_sha256), saved)
        self.assertEqual(preserved.state, "unknown")
        self.assertEqual(self.writer(transport)(self.context, self.release, self.manifest), receipt)
        self.assertEqual(transport.versions, 1)
        version_call = next(call for call in transport.calls if call[1].endswith("/verified-toy/import"))
        self.assertEqual(set(multipart_parts(version_call[2], version_call[3])), {"file"})
        public = FactoryPublicTransition(self.ledger, FactoryAgentSession(FactoryAgentCredentials("alice", "test-secret"), transport=transport)).publish(receipt)
        self.assertTrue(public.is_verified_public)
        self.assertEqual(public.current_history_id, "history-2")

    def test_unknown_version_reconciles_lost_response_without_duplicate(self):
        transport = RootSelectingFactoryTransport()
        self.legacy_flattened_import(transport)
        transport.version_failure = "lost-response"
        with self.assertRaises(AmbiguousEffectError):
            self.writer(transport)(self.context, self.release, self.manifest)
        transport.version_failure = None
        receipt = self.writer(transport)(self.context, self.release, self.manifest)
        self.assertTrue(receipt.is_verified_draft)
        self.assertEqual(transport.imports, 1)
        self.assertEqual(transport.versions, 1)

    def test_unknown_version_without_remote_effect_is_not_blindly_retried(self):
        transport = RootSelectingFactoryTransport()
        self.legacy_flattened_import(transport)
        transport.version_failure = "before-send"
        for _ in range(2):
            with self.assertRaises(AmbiguousEffectError):
                self.writer(transport)(self.context, self.release, self.manifest)
        self.assertEqual(transport.versions, 1)
        self.assertEqual(transport.imports, 1)

    def test_version_http_500_is_ambiguous_and_not_retried(self):
        transport = RootSelectingFactoryTransport()
        self.legacy_flattened_import(transport)
        transport.version_failure = 500
        for _ in range(2):
            with self.assertRaises(AmbiguousEffectError):
                self.writer(transport)(self.context, self.release, self.manifest)
        self.assertEqual(self.ledger.latest("verified-toy", "factory-import-version").state, "unknown")
        self.assertEqual(transport.versions, 1)

    def test_version_http_524_is_ambiguous_and_not_retried(self):
        transport = RootSelectingFactoryTransport()
        self.legacy_flattened_import(transport)
        transport.version_failure = 524
        for _ in range(2):
            with self.assertRaises(AmbiguousEffectError):
                self.writer(transport)(self.context, self.release, self.manifest)
        self.assertEqual(self.ledger.latest("verified-toy", "factory-import-version").state, "unknown")
        self.assertEqual(transport.versions, 1)

    def test_version_readback_failure_reconciles_exact_returned_history(self):
        transport = RootSelectingFactoryTransport()
        self.legacy_flattened_import(transport)
        transport.fail_version_readback = True
        with self.assertRaises(AmbiguousEffectError):
            self.writer(transport)(self.context, self.release, self.manifest)
        version = self.ledger.latest("verified-toy", "factory-import-version")
        self.assertEqual(version.response["current_history_id"], "history-2")
        transport.fail_version_readback = False
        receipt = self.writer(transport)(self.context, self.release, self.manifest)
        self.assertEqual(receipt.current_history_id, "history-2")
        self.assertEqual(transport.versions, 1)

    def test_unknown_version_cannot_reconcile_unrelated_history_with_same_anchor(self):
        transport = RootSelectingFactoryTransport()
        self.legacy_flattened_import(transport)
        transport.version_failure = "lost-response"
        with self.assertRaises(AmbiguousEffectError):
            self.writer(transport)(self.context, self.release, self.manifest)
        transport.version_failure = None
        transport.history = "external-history"
        transport.snapshots[transport.history] = dict(transport.snapshots["history-2"])
        transport.snapshots[transport.history]["workshop-product-facts.json"] = b'{"unrelated":true}'
        with self.assertRaises(AmbiguousEffectError):
            self.writer(transport)(self.context, self.release, self.manifest)
        self.assertEqual(self.ledger.latest("verified-toy", "factory-import-version").state, "unknown")
        self.assertEqual(transport.versions, 1)

    def test_root_repair_refuses_public_design(self):
        transport = RootSelectingFactoryTransport()
        self.legacy_flattened_import(transport)
        transport.public = True
        with self.assertRaises((ReceiptError, AmbiguousEffectError, StateConflict)):
            self.writer(transport)(self.context, self.release, self.manifest)
        self.assertEqual(transport.versions, 0)

    def test_root_repair_refuses_unexpected_private_history(self):
        transport = RootSelectingFactoryTransport()
        self.legacy_flattened_import(transport)
        transport.history = "external-history"
        with self.assertRaises((ReceiptError, AmbiguousEffectError, StateConflict)):
            self.writer(transport)(self.context, self.release, self.manifest)
        self.assertEqual(transport.versions, 0)

    def test_pdf_first_import_rejects_changed_cdn_manual_bytes(self):
        self.use_pdf_first_release()
        transport = FactoryTransport(manual_bytes=b"different remote PDF bytes")

        with self.assertRaisesRegex(
            AmbiguousEffectError, "exact readback is not proven"
        ):
            self.writer(transport)(self.context, self.release, self.manifest)

        intent = self.ledger.latest("verified-toy", "factory-import")
        self.assertEqual(intent.state, "unknown")
        self.assertEqual(transport.project_file_reads, 1)

    def test_pdf_first_import_and_public_readback_need_no_factory_thumbnails(self):
        self.use_pdf_first_release()
        transport = FactoryTransport(include_thumbnails=False)
        writer = self.writer(transport)

        draft = writer(self.context, self.release, self.manifest)
        public = FactoryPublicTransition(
            self.ledger, writer.session
        ).publish(draft)

        for receipt in (draft, public):
            self.assertNotIn("cover_url", receipt.details)
            self.assertNotIn("server_cover_urls", receipt.details)
        self.assertTrue(public.is_verified_public)

    def test_legacy_import_rejects_factory_readback_without_thumbnails(self):
        transport = FactoryTransport(include_thumbnails=False)

        with self.assertRaisesRegex(
            AmbiguousEffectError, "exact readback is not proven"
        ):
            self.writer(transport)(self.context, self.release, self.manifest)

        intent = self.ledger.latest("verified-toy", "factory-import")
        self.assertEqual(intent.state, "unknown")
        self.assertEqual(transport.use_case_writes, 0)

    def test_unknown_pdf_first_import_recovers_without_resending(self):
        self.use_pdf_first_release()
        failed = FactoryTransport(fail_get=True)
        with self.assertRaises(AmbiguousEffectError):
            self.writer(failed)(self.context, self.release, self.manifest)
        intent = self.ledger.latest("verified-toy", "factory-import")
        self.assertEqual(intent.state, "unknown")

        recovery = FactoryTransport()
        receipt = self.writer(recovery)(self.context, self.release, self.manifest)

        self.assertEqual(receipt.details["manual_path"], "MANUAL.pdf")
        self.assertEqual(recovery.imports, 0)
        self.assertEqual(self.ledger.get(intent.intent_id).state, "succeeded")

    def test_mesh_handoff_accepts_made_without_legacy_project_json(self):
        product = self.root / "modern-product"
        product.mkdir()
        (product / "product.json").write_bytes(
            canonical_json(self.made.product) + b"\n"
        )
        (product / "assembled.step").write_bytes(TETRA_STEP)
        self.assertFalse((product / "project.json").exists())

        self.made = Made.from_root(product, self.made.product)
        self.context = ReleaseContext(self.made)
        release_page_path = self.release / "product.json"
        release_page = json.loads(release_page_path.read_text(encoding="utf-8"))
        release_page["product_artifact_sha256"] = self.made.artifact_sha256
        release_page_path.write_bytes(canonical_json(release_page))
        self.manifest = build_artifact_manifest(
            self.release, created_at="content-addressed"
        )

        transport = FactoryTransport()
        receipt = self.writer(transport)(self.context, self.release, self.manifest)

        self.assertTrue(receipt.is_verified_draft)
        self.assertEqual(receipt.details["primary_model_path"], "assembled.step")
        import_call = next(
            call for call in transport.calls if call[1].endswith("/designs/import")
        )
        parts = multipart_parts(import_call[2], import_call[3])
        with zipfile.ZipFile(io.BytesIO(parts["file"][0])) as archive:
            names = set(archive.namelist())
            self.assertIn("product.json", names)
            self.assertIn("assembled.step", names)
            counted_geometry = sorted(
                name
                for name in names
                if PurePosixPath(name).suffix.casefold()
                in {".step", ".stp"}
            )
            self.assertEqual(counted_geometry, ["assembled.step"])
            self.assertFalse((product / "project.json").exists())
            self.assertEqual(
                json.loads(archive.read("project.json")),
                {
                    "id": "verified-toy",
                    "name": "Verified Toy",
                    "summary": "An exact toy page authored before Factory import.",
                    "what_arrives": ["one puzzle", "one rule card"],
                    "limitations": ["digital Playtest only"],
                },
            )
            facts = json.loads(archive.read("workshop-product-facts.json"))
            self.assertEqual(
                facts["source_artifact_sha256"], self.made.artifact_sha256
            )
            self.assertEqual(facts["wish"], self.context.wish.to_dict())
            self.assertEqual(facts["product"], dict(self.made.product))

    def test_handoff_includes_all_sealed_make_files_except_cache_trees(self):
        self._add_make_artifact_tree()
        transport = FactoryTransport()

        self.writer(transport)(self.context, self.release, self.manifest)

        import_call = next(
            call for call in transport.calls if call[1].endswith("/designs/import")
        )
        parts = multipart_parts(import_call[2], import_call[3])
        with zipfile.ZipFile(io.BytesIO(parts["file"][0])) as archive:
            names = set(archive.namelist())
            declaration = json.loads(
                archive.read("workshop-product-facts.json")
            )["make_artifacts"]
            declared = {
                item["source_path"]: item for item in declaration["files"]
            }
            expected_sources = {
                entry.path
                for entry in self.made.artifact_manifest.entries
                if not {"__cadgen__", "__pycache__"}
                & {part.casefold() for part in PurePosixPath(entry.path).parts[:-1]}
            }
            self.assertEqual(set(declared), expected_sources)
            self.assertNotIn("cad/project/__cadgen__/cached.py", names)
            self.assertNotIn("cad/project/__pycache__/cached.py", names)
            for source_path, item in declared.items():
                content = archive.read(item["archive_path"])
                self.assertEqual(
                    content,
                    (self.made.artifact_root / source_path).read_bytes(),
                )
                self.assertEqual(item["bytes"], len(content))
                self.assertEqual(item["sha256"], hashlib.sha256(content).hexdigest())

    def test_client_rejects_changed_declared_make_artifact(self):
        self._add_make_artifact_tree()
        transport = FactoryTransport()
        self.writer(transport)(self.context, self.release, self.manifest)
        import_call = next(
            call for call in transport.calls if call[1].endswith("/designs/import")
        )
        parts = multipart_parts(import_call[2], import_call[3])
        tampered = io.BytesIO()
        with (
            zipfile.ZipFile(io.BytesIO(parts["file"][0])) as source,
            zipfile.ZipFile(tampered, "w", zipfile.ZIP_DEFLATED) as target,
        ):
            for item in source.infolist():
                content = source.read(item.filename)
                if item.filename == "cad/project/build.py":
                    content += b"# changed\n"
                target.writestr(item, content)

        client = FactoryClient(
            lambda *_args, **_kwargs: self.fail("tampered handoff reached transport")
        )
        with self.assertRaisesRegex(ContractError, "Make artifact differs"):
            client.import_model(
                filename="model-handoff.zip",
                content=tampered.getvalue(),
                metadata={
                    "status": "draft",
                    "title": "Verified Toy",
                    "description": "An exact toy page authored before Factory import.",
                    "category": FACTORY_TOY_CATEGORY_SLUG,
                    "tags": ["toy"],
                },
                idempotency_key="test-tampered-cad-python-source",
            )

    def test_release_manual_supersedes_made_manual_at_factory_boundary(self):
        product = self.made.artifact_root
        (product / "MANUAL.md").write_text(
            "# Engineering manual\n\nCreator-only build notes.\n", encoding="utf-8"
        )
        self.made = Made.from_root(product, self.made.product)
        self.context = ReleaseContext(self.made)
        release_page_path = self.release / "product.json"
        release_page = json.loads(release_page_path.read_text(encoding="utf-8"))
        release_page["product_artifact_sha256"] = self.made.artifact_sha256
        release_page_path.write_bytes(canonical_json(release_page))
        self.manifest = build_artifact_manifest(
            self.release, created_at="content-addressed"
        )

        transport = FactoryTransport()
        self.writer(transport)(self.context, self.release, self.manifest)

        import_call = next(
            call for call in transport.calls if call[1].endswith("/designs/import")
        )
        parts = multipart_parts(import_call[2], import_call[3])
        with zipfile.ZipFile(io.BytesIO(parts["file"][0])) as archive:
            self.assertEqual(
                archive.read("MANUAL.md"), (self.release / "MANUAL.md").read_bytes()
            )
            self.assertNotIn(b"Creator-only build notes", archive.read("MANUAL.md"))

    def test_generator_primary_and_complete_make_tree_are_included(self):
        product = self.made.artifact_root
        (product / "assembled.step").unlink()
        self.made = Made.from_root(product, self.made.product)
        self.context = ReleaseContext(self.made)
        release_facts_path = self.release / "product.json"
        release_facts = json.loads(release_facts_path.read_text(encoding="utf-8"))
        release_facts["product_artifact_sha256"] = self.made.artifact_sha256
        release_facts_path.write_bytes(canonical_json(release_facts))
        self.manifest = build_artifact_manifest(
            self.release, created_at="content-addressed"
        )

        transport = FactoryTransport()
        receipt = self.writer(transport)(self.context, self.release, self.manifest)

        self.assertTrue(receipt.is_verified_draft)
        import_call = next(
            call for call in transport.calls if call[1].endswith("/designs/import")
        )
        parts = multipart_parts(import_call[2], import_call[3])
        with zipfile.ZipFile(io.BytesIO(parts["file"][0])) as archive:
            names = set(archive.namelist())
            self.assertIn("main.py", names)
            self.assertNotIn("assembled.step", names)
            self.assertIn("unrelated.py", names)
            self.assertIn("page.json", names)
            self.assertIn("review.json", names)
            self.assertIn("marketing-copy.md", names)
            facts = json.loads(archive.read("workshop-product-facts.json"))
            self.assertEqual(
                facts["primary_model"],
                {
                    "kind": "generator",
                    "path": "main.py",
                    "sha256": hashlib.sha256(archive.read("main.py")).hexdigest(),
                },
            )

    def test_client_rejects_undeclared_file_in_legacy_model_archive(self):
        primary = b"solid exact\nendsolid exact\n"
        buffer = io.BytesIO()
        manual = b"# Exact Manual\n"
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr("assembled.step", primary)
            archive.writestr("MANUAL.md", manual)
            archive.writestr(
                "workshop-release-page.json", canonical_json(self.page)
            )
            archive.writestr(
                "workshop-product-facts.json",
                json.dumps(
                    {
                        "primary_model": {
                            "kind": "solid",
                            "path": "assembled.step",
                            "sha256": hashlib.sha256(primary).hexdigest(),
                        },
                        "manual": {
                            "path": "MANUAL.md",
                            "sha256": hashlib.sha256(manual).hexdigest(),
                        },
                    }
                ),
            )
            archive.writestr("page.json", '{"title":"must not cross"}')
            archive.writestr("unrelated.py", "raise RuntimeError('must not cross')")

        def must_not_send(method, url, headers, body, timeout):
            raise AssertionError("invalid model archive reached the transport")

        client = FactoryClient(must_not_send)
        with self.assertRaisesRegex(ContractError, "non-model output: page.json"):
            client.import_model(
                filename="model-handoff.zip",
                content=buffer.getvalue(),
                metadata={},
                idempotency_key="test-key",
            )

    def test_import_carries_the_product_token_budget_beside_the_sealed_zip(self):
        budget = {
            "schema_version": 3,
            "unit": "tokens",
            "limit_tokens": 30_000_000,
            "used_tokens": 4_821_334,
            "usage_status": "observed",
            "observation": {
                "schema_version": 1,
                "source": "codex-native-rollout-v1",
                "status": "observed",
                "root_thread_id": "0199a4c1-7b2e-7000-8f3a-1c2d3e4f5a6b",
                "threads": [
                    {
                        "thread_id": "0199a4c1-7b2e-7000-8f3a-1c2d3e4f5a6b",
                        "status": "observed",
                        "models": ["gpt-5-codex"],
                        "tokens": {
                            "input_tokens": 4_800_000,
                            "cached_input_tokens": 3_000_000,
                            "cache_write_input_tokens": 500_000,
                            "output_tokens": 21_334,
                            "reasoning_output_tokens": 11_000,
                        },
                    }
                ],
                "tokens": {
                    "input_tokens": 4_800_000,
                    "cached_input_tokens": 3_000_000,
                    "cache_write_input_tokens": 500_000,
                    "output_tokens": 21_334,
                    "reasoning_output_tokens": 11_000,
                },
                "total_tokens": 4_821_334,
            },
            "previous_budget": None,
        }
        self.context = ReleaseContext(self.made, token_usage=budget)

        transport = FactoryTransport()
        receipt = self.writer(transport)(self.context, self.release, self.manifest)

        self.assertTrue(receipt.is_verified_draft)
        import_call = next(
            call for call in transport.calls if call[1].endswith("/designs/import")
        )
        parts = multipart_parts(import_call[2], import_call[3])
        self.assertEqual(len(parts["usage"]), 1)
        self.assertEqual(json.loads(parts["usage"][0].decode("utf-8")), budget)
        # The five counter names stay exactly as Workshop reports them.
        observed = json.loads(parts["usage"][0].decode("utf-8"))["observation"]
        self.assertEqual(
            sorted(observed["tokens"]),
            [
                "cache_write_input_tokens",
                "cached_input_tokens",
                "input_tokens",
                "output_tokens",
                "reasoning_output_tokens",
            ],
        )
        # The sealed handoff is untouched: the budget never enters the ZIP.
        with zipfile.ZipFile(io.BytesIO(parts["file"][0])) as archive:
            payload = b"".join(
                archive.read(name) for name in sorted(archive.namelist())
            )
        self.assertNotIn(b"used_tokens", payload)
        self.assertNotIn(b"usage_status", payload)

    def test_unavailable_token_usage_ships_its_status_and_is_never_zeroed(self):
        self.context = ReleaseContext(
            self.made,
            token_usage={
                "schema_version": 3,
                "unit": "tokens",
                "limit_tokens": 30_000_000,
                "used_tokens": 0,
                "usage_status": "unavailable",
                "observation": None,
                "previous_budget": None,
            },
        )

        transport = FactoryTransport()
        self.writer(transport)(self.context, self.release, self.manifest)

        import_call = next(
            call for call in transport.calls if call[1].endswith("/designs/import")
        )
        parts = multipart_parts(import_call[2], import_call[3])
        usage = json.loads(parts["usage"][0].decode("utf-8"))
        self.assertEqual(usage["usage_status"], "unavailable")
        self.assertIsNone(usage["observation"])

    def test_import_without_token_usage_sends_no_usage_field(self):
        transport = FactoryTransport()
        self.writer(transport)(self.context, self.release, self.manifest)

        import_call = next(
            call for call in transport.calls if call[1].endswith("/designs/import")
        )
        parts = multipart_parts(import_call[2], import_call[3])
        self.assertNotIn("usage", parts)

    def test_token_usage_never_enters_the_effect_identity(self):
        """Lifetime usage grows between resumes; hashing it would mint a new
        intent on every retry and let one publication happen twice."""

        plain = FactoryTransport()
        self.writer(plain)(self.context, self.release, self.manifest)
        without = self.ledger.latest("verified-toy", "factory-import")

        self.setUp()
        self.context = ReleaseContext(
            self.made,
            token_usage={
                "schema_version": 3,
                "unit": "tokens",
                "limit_tokens": 30_000_000,
                "used_tokens": 9_999_999,
                "usage_status": "unavailable",
                "observation": None,
                "previous_budget": None,
            },
        )
        metered = FactoryTransport()
        self.writer(metered)(self.context, self.release, self.manifest)
        with_usage = self.ledger.latest("verified-toy", "factory-import")

        self.assertEqual(without.intent_id, with_usage.intent_id)
        self.assertEqual(without.idempotency_key, with_usage.idempotency_key)
        self.assertEqual(without.request_sha256, with_usage.request_sha256)
        self.assertNotIn("usage", without.request)
        self.assertNotIn("usage", with_usage.request)

    def test_malformed_token_usage_never_reaches_the_transport(self):
        sealed = FactoryTransport()
        self.writer(sealed)(self.context, self.release, self.manifest)
        import_call = next(
            call for call in sealed.calls if call[1].endswith("/designs/import")
        )
        handoff = multipart_parts(import_call[2], import_call[3])["file"][0]

        client = FactoryClient(
            lambda *_args, **_kwargs: self.fail("malformed usage reached transport")
        )
        for usage, expected in (
            ({"unit": "credits"}, "must be a token budget"),
            (
                {"unit": "tokens", "usage_status": "guessed", "used_tokens": 1},
                "usage status is unsupported",
            ),
            (
                {"unit": "tokens", "usage_status": "observed", "used_tokens": "1"},
                "usage total is malformed",
            ),
        ):
            with self.subTest(usage=usage):
                with self.assertRaisesRegex(ContractError, expected):
                    client.import_model_version(
                        "verified-toy",
                        content=handoff,
                        idempotency_key="test-usage-rejected",
                        usage=usage,
                    )

    def test_a_version_import_sends_a_kit_piece_count_only_when_given(self):
        sealed = FactoryTransport()
        self.writer(sealed)(self.context, self.release, self.manifest)
        import_call = next(call for call in sealed.calls if call[1].endswith("/designs/import"))
        handoff = multipart_parts(import_call[2], import_call[3])["file"][0]
        sent = []

        def transport(method, url, headers, body, timeout):
            sent.append(multipart_parts(headers, body))
            return HttpResponse(200, {}, b"{}")

        client = FactoryClient(transport)
        client.import_model_version("verified-toy", content=handoff, idempotency_key="k1", piece_count=119)
        client.import_model_version("verified-toy", content=handoff, idempotency_key="k2")
        self.assertEqual(sent[0]["piece_count"], [b"119"])
        self.assertNotIn("piece_count", sent[1])
        for bad in (0, -1, "119", 1.5, True):
            with self.subTest(piece_count=bad), self.assertRaisesRegex(ContractError, "piece_count"):
                client.import_model_version("verified-toy", content=handoff, idempotency_key="k3",
                                            piece_count=bad)
        self.assertEqual(len(sent), 2)

    def test_the_usage_field_name_is_not_one_factory_rejects(self):
        self.assertNotIn(FACTORY_USAGE_FIELD, FACTORY_USAGE_RESERVED_FIELDS)

    def test_an_oversized_budget_publishes_as_its_totals_alone(self):
        """Statistics never fail a publication: detail is dropped, not the import."""

        threads = [
            {
                "thread_id": "0199a4c1-7b2e-7000-8f3a-%012x" % index,
                "status": "observed",
                "models": ["gpt-5-codex"],
                "tokens": {name: 1 for name in USAGE_COUNTERS},
            }
            for index in range(20_000)
        ]
        budget = {
            "schema_version": 3,
            "unit": "tokens",
            "limit_tokens": 30_000_000,
            "used_tokens": 40_000,
            "usage_status": "observed",
            "observation": {
                "schema_version": 1,
                "source": "codex-native-rollout-v1",
                "status": "observed",
                "root_thread_id": threads[0]["thread_id"],
                "threads": threads,
            },
            "previous_budget": None,
        }
        self.assertGreater(len(json.dumps(budget).encode()), FACTORY_USAGE_MAX_BYTES)
        self.context = ReleaseContext(self.made, token_usage=budget)

        transport = FactoryTransport()
        receipt = self.writer(transport)(self.context, self.release, self.manifest)

        self.assertTrue(receipt.is_verified_draft)
        import_call = next(
            call for call in transport.calls if call[1].endswith("/designs/import")
        )
        parts = multipart_parts(import_call[2], import_call[3])
        usage = json.loads(parts["usage"][0].decode("utf-8"))
        self.assertEqual(usage["used_tokens"], 40_000)
        self.assertEqual(usage["usage_status"], "observed")
        self.assertIsNone(usage["observation"])

    def test_an_unusable_budget_is_dropped_and_the_import_still_lands(self):
        self.context = ReleaseContext(self.made, token_usage={"unit": "tokens"})

        transport = FactoryTransport()
        receipt = self.writer(transport)(self.context, self.release, self.manifest)

        self.assertTrue(receipt.is_verified_draft)
        import_call = next(
            call for call in transport.calls if call[1].endswith("/designs/import")
        )
        parts = multipart_parts(import_call[2], import_call[3])
        self.assertNotIn("usage", parts)

    def _seal_two_coloured_parts(self):
        """Seal an occurrence family whose STEP carries one colour per part."""

        product = self.made.artifact_root
        (product / "owl.step").write_bytes(step_solid_document([("owl", "#d8dee9")]))
        (product / "chick.step").write_bytes(
            step_solid_document([("chick", "#d89b3c")], start_index=1)
        )
        (product / "assembled.step").write_bytes(
            step_solid_document([("owl", "#d8dee9"), ("chick", "#d89b3c")])
        )
        (product / "assembled.step.json").write_bytes(
            canonical_json(
                {
                    "schemaVersion": 1,
                    "entryKind": "assembly",
                    "primaryPose": "assembled",
                    "parts": [
                        {"name": "owl", "stepPath": "owl.step"},
                        {"name": "chick", "stepPath": "chick.step"},
                    ],
                }
            )
            + b"\n"
        )
        self._reseal_product()

    def test_sealed_step_colours_recolour_the_imported_draft(self):
        self._seal_two_coloured_parts()
        transport = FactoryTransport(
            assembly_parts=[
                {"order": 0, "mesh_name": "owl", "part": "owl.step", "color": None},
                {
                    "order": 1,
                    "mesh_name": "chick",
                    "part": "chick.step",
                    "color": "#111111",
                },
            ]
        )

        receipt = self.writer(transport)(self.context, self.release, self.manifest)

        self.assertTrue(receipt.is_verified_draft)
        self.assertEqual(
            transport.part_color_writes,
            [[{"order": 0, "color": "#d8dee9"}, {"order": 1, "color": "#d89b3c"}]],
        )
        intent = self.ledger.latest("verified-toy", "factory-part-colors")
        self.assertEqual(intent.state, "succeeded")
        self.assertEqual(
            intent.receipt.details["part_colors"],
            {"chick": "#d89b3c", "owl": "#d8dee9"},
        )
        self.assertEqual(
            intent.receipt.details["factory_part_colors_mapping"],
            FACTORY_PART_COLORS_MAPPING,
        )

    def test_a_draft_already_in_the_sealed_colours_is_not_rewritten(self):
        self._seal_two_coloured_parts()
        transport = FactoryTransport(
            assembly_parts=[
                {"order": 0, "mesh_name": "owl", "part": "owl.step", "color": "#D8DEE9"},
                {
                    "order": 1,
                    "mesh_name": "chick",
                    "part": "chick.step",
                    "color": "#d89b3c",
                },
            ]
        )

        receipt = self.writer(transport)(self.context, self.release, self.manifest)

        self.assertTrue(receipt.is_verified_draft)
        self.assertEqual(transport.part_color_writes, [])
        intent = self.ledger.latest("verified-toy", "factory-part-colors")
        self.assertEqual(intent.state, "succeeded")

    def test_an_equivalent_hex_form_reads_back_as_the_same_colour(self):
        self._seal_two_coloured_parts()
        transport = FactoryTransport(
            assembly_parts=[
                {
                    "order": 0,
                    "mesh_name": "owl",
                    "part": "owl.step",
                    "color": "#d8dee9ff",
                },
                {"order": 1, "mesh_name": "chick", "part": "chick.step", "color": None},
            ]
        )

        self.writer(transport)(self.context, self.release, self.manifest)

        self.assertEqual(
            transport.part_color_writes, [[{"order": 1, "color": "#d89b3c"}]]
        )

    def test_one_rendered_mesh_takes_the_single_sealed_colour(self):
        product = self.made.artifact_root
        (product / "assembled.step").write_bytes(TETRA_STEP)
        (product / "assembled.step").write_bytes(
            step_solid_document([("crescent_rocker", "#7c838c")])
        )
        self._reseal_product()
        transport = FactoryTransport(
            assembly_parts=[
                {
                    "order": 0,
                    "mesh_name": "assembled",
                    "part": "assembled.step",
                    "color": None,
                }
            ]
        )

        self.writer(transport)(self.context, self.release, self.manifest)

        self.assertEqual(
            transport.part_color_writes, [[{"order": 0, "color": "#7c838c"}]]
        )

    def test_an_unstyled_step_leaves_the_draft_colours_alone(self):
        self._seal_two_coloured_parts()
        product = self.made.artifact_root
        (product / "assembled.step").write_bytes(
            step_solid_document([("owl", None), ("chick", None)])
        )
        (product / "owl.step").write_bytes(step_solid_document([("owl", None)]))
        (product / "chick.step").write_bytes(
            step_solid_document([("chick", None)], start_index=1)
        )
        self._reseal_product()
        transport = FactoryTransport(
            assembly_parts=[
                {"order": 0, "mesh_name": "owl", "part": "owl.step", "color": None},
                {"order": 1, "mesh_name": "chick", "part": "chick.step", "color": None},
            ]
        )

        self.writer(transport)(self.context, self.release, self.manifest)

        self.assertEqual(transport.part_color_writes, [])
        self.assertIsNone(self.ledger.latest("verified-toy", "factory-part-colors"))

    def test_a_design_with_no_addressable_mesh_owes_no_colour_write(self):
        self._seal_two_coloured_parts()
        product = self.made.artifact_root
        # No sealed colour anywhere, so the shop is owed no colour at all.
        (product / "assembled.step").write_bytes(
            step_solid_document([("owl", None), ("chick", None)])
        )
        (product / "owl.step").write_bytes(step_solid_document([("owl", None)]))
        (product / "chick.step").write_bytes(
            step_solid_document([("chick", None)], start_index=1)
        )
        self._reseal_product()
        transport = FactoryTransport()

        receipt = self.writer(transport)(self.context, self.release, self.manifest)

        self.assertTrue(receipt.is_verified_draft)
        self.assertEqual(transport.part_color_writes, [])
        self.assertIsNone(self.ledger.latest("verified-toy", "factory-part-colors"))

    def test_a_rejected_part_colour_write_is_not_retried(self):
        self._seal_two_coloured_parts()
        transport = FactoryTransport(
            assembly_parts=[
                {"order": 0, "mesh_name": "owl", "part": "owl.step", "color": None},
                {"order": 1, "mesh_name": "chick", "part": "chick.step", "color": None},
            ],
            part_colors_status=400,
        )

        with self.assertRaises(EffectError):
            self.writer(transport)(self.context, self.release, self.manifest)

        intent = self.ledger.latest("verified-toy", "factory-part-colors")
        self.assertEqual(intent.state, "rejected")
        with self.assertRaises(EffectError):
            self.writer(transport)(self.context, self.release, self.manifest)
        self.assertEqual(len(transport.part_color_writes), 2)

    def test_an_ambiguous_part_colour_write_strands_the_intent(self):
        self._seal_two_coloured_parts()
        transport = FactoryTransport(
            assembly_parts=[
                {"order": 0, "mesh_name": "owl", "part": "owl.step", "color": None},
                {"order": 1, "mesh_name": "chick", "part": "chick.step", "color": None},
            ],
            part_colors_status=503,
        )

        with self.assertRaises(AmbiguousEffectError):
            self.writer(transport)(self.context, self.release, self.manifest)

        intent = self.ledger.latest("verified-toy", "factory-part-colors")
        self.assertEqual(intent.state, "unknown")

    def test_product_specific_sidecar_is_archived_but_not_used_for_transport(self):
        product = self.made.artifact_root
        (product / "cad").mkdir()
        (product / "cad" / "star-arm.step").write_bytes(TETRA_STEP)
        (product / "assembled.step.json").write_bytes(
            canonical_json(
                {
                    "schema_version": 1,
                    "kind": "starfall.mechanism-assembly",
                    "occurrence_count": 1,
                    "occurrences": [
                        {
                            "id": "star-arm",
                            "part_stl": "cad/star-arm.step",
                            "pose": {"rotation_degrees": 0},
                        }
                    ],
                }
            )
            + b"\n"
        )
        self._reseal_product()

        transport = FactoryTransport()
        receipt = self.writer(transport)(self.context, self.release, self.manifest)

        self.assertTrue(receipt.is_verified_draft)
        import_call = next(
            call for call in transport.calls if call[1].endswith("/designs/import")
        )
        parts = multipart_parts(import_call[2], import_call[3])
        with zipfile.ZipFile(io.BytesIO(parts["file"][0])) as archive:
            names = set(archive.namelist())
            stls = sorted(
                name for name in names if PurePosixPath(name).suffix == ".step"
            )
            self.assertEqual(stls, ["assembled.step"])
            self.assertNotIn("assembled.step.json", names)
            self.assertIn("_workshop/make/assembled.step.json", names)
            facts = json.loads(archive.read("workshop-product-facts.json"))
            self.assertNotIn("factory_assembly", facts)

    def test_malformed_occurrence_metadata_is_archived_without_becoming_transport(self):
        product = self.made.artifact_root
        (product / "component.step").write_bytes(TETRA_STEP)
        (product / "assembled.step.json").write_bytes(
            canonical_json(
                {
                    "schemaVersion": 1,
                    "entryKind": "assembly",
                    "primaryPose": "assembled",
                    "parts": [
                        {"name": "escape", "stepPath": "../../outside.step"}
                    ],
                }
            )
            + b"\n"
        )
        self._reseal_product()

        transport = FactoryTransport()
        receipt = self.writer(transport)(self.context, self.release, self.manifest)

        self.assertTrue(receipt.is_verified_draft)
        import_call = next(
            call for call in transport.calls if call[1].endswith("/designs/import")
        )
        parts = multipart_parts(import_call[2], import_call[3])
        with zipfile.ZipFile(io.BytesIO(parts["file"][0])) as archive:
            names = set(archive.namelist())
            self.assertTrue(
                all(".." not in PurePosixPath(name).parts for name in names)
            )
            self.assertNotIn("assembled.step.json", names)
            self.assertIn("_workshop/make/assembled.step.json", names)
            self.assertEqual(
                sorted(
                    name
                    for name in names
                    if PurePosixPath(name).suffix == ".step"
                ),
                ["assembled.step"],
            )

    def test_only_the_assembled_step_crosses_to_factory(self):
        product = self.made.artifact_root
        (product / "cad").mkdir()
        (product / "cad" / "part_lantern.step").write_bytes(TETRA_STEP)
        (product / "cad" / "part_lantern.step.py").write_text("def gen_step():\n    return None\n")
        (product / "parts").mkdir()
        (product / "parts" / "base.STP").write_bytes(TETRA_STEP)
        (product / "play_scene.step").write_bytes(b"non-production play pose")
        (product / "verified-toy.step").write_bytes((product / "assembled.step").read_bytes())
        self._reseal_product()

        transport = FactoryTransport()
        receipt = self.writer(transport)(self.context, self.release, self.manifest)

        self.assertTrue(receipt.is_verified_draft)
        import_call = next(
            call for call in transport.calls if call[1].endswith("/designs/import")
        )
        parts = multipart_parts(import_call[2], import_call[3])
        with zipfile.ZipFile(io.BytesIO(parts["file"][0])) as archive:
            names = set(archive.namelist())
            self.assertEqual(
                sorted(
                    name
                    for name in names
                    if PurePosixPath(name).suffix.casefold() in {".step", ".stp"}
                ),
                ["assembled.step"],
            )
            self.assertIn("cad/part_lantern.step.py", names)
            facts = json.loads(archive.read("workshop-product-facts.json"))
            self.assertEqual(
                [
                    entry["source_path"]
                    for entry in facts["make_artifacts"]["files"]
                    if PurePosixPath(entry["source_path"]).suffix.casefold()
                    in {".step", ".stp"}
                ],
                ["assembled.step"],
            )
        self.assertEqual(receipt.details["handoff_transport"], "single-mesh")

    def test_unrepresentable_factory_copy_fails_before_remote_import(self):
        page = json.loads((self.release / "product.json").read_text(encoding="utf-8"))
        page["use_case"]["body"] = "Too short for the Factory page contract."
        (self.release / "product.json").write_bytes(canonical_json(page))
        manifest = build_artifact_manifest(
            self.release, created_at="content-addressed"
        )
        transport = FactoryTransport()

        with self.assertRaisesRegex(
            ContractError, "use_case body.*180-400"
        ):
            self.writer(transport)(self.context, self.release, manifest)

        self.assertEqual(transport.calls, [])
        self.assertIsNone(self.ledger.latest("verified-toy", "factory-import"))

    def test_unknown_content_write_recovers_exact_readback_without_resending(self):
        class LostStoryResponse(FactoryTransport):
            def __init__(self):
                super().__init__()
                self.lost = False

            def __call__(self, method, url, headers, body, timeout):
                response = super().__call__(method, url, headers, body, timeout)
                if method == "PUT" and url.endswith("/story-blocks") and not self.lost:
                    self.lost = True
                    raise RuntimeError("response lost after exact write")
                return response

        transport = LostStoryResponse()
        with self.assertRaises(AmbiguousEffectError):
            self.writer(transport)(self.context, self.release, self.manifest)
        intent = self.ledger.latest("verified-toy", "factory-content")
        self.assertIsNotNone(intent)
        self.assertEqual(intent.state, "unknown")

        receipt = self.writer(transport)(self.context, self.release, self.manifest)

        self.assertTrue(receipt.is_verified_draft)
        self.assertEqual(transport.imports, 1)
        self.assertEqual(transport.use_case_writes, 1)
        self.assertEqual(transport.story_block_writes, 1)
        self.assertEqual(self.ledger.get(intent.intent_id).state, "succeeded")

    def test_partial_content_write_resumes_only_the_missing_story_blocks(self):
        class RejectStoryBlocksOnce(FactoryTransport):
            def __init__(self):
                super().__init__()
                self.rejected_story_blocks = False

            def __call__(self, method, url, headers, body, timeout):
                if (
                    method == "PUT"
                    and url.endswith("/story-blocks")
                    and not self.rejected_story_blocks
                ):
                    self.rejected_story_blocks = True
                    self.calls.append((method, url, dict(headers), body, timeout))
                    self.story_block_writes += 1
                    return HttpResponse(422, {}, b'{"error":"rejected"}')
                return super().__call__(method, url, headers, body, timeout)

        transport = RejectStoryBlocksOnce()
        with self.assertRaises(AmbiguousEffectError):
            self.writer(transport)(self.context, self.release, self.manifest)
        intent = self.ledger.latest("verified-toy", "factory-content")
        self.assertIsNotNone(intent)
        self.assertEqual(intent.state, "unknown")
        self.assertIsNotNone(transport.use_case)
        self.assertEqual(transport.story_blocks, [])

        receipt = self.writer(transport)(self.context, self.release, self.manifest)

        self.assertTrue(receipt.is_verified_draft)
        self.assertEqual(transport.imports, 1)
        self.assertEqual(transport.use_case_writes, 1)
        self.assertEqual(transport.story_block_writes, 2)
        self.assertEqual(self.ledger.get(intent.intent_id).state, "succeeded")

    def test_existing_different_factory_content_is_never_overwritten(self):
        transport = FactoryTransport()
        transport.use_case = {
            "label": "Existing page",
            "body": "Existing independently authored Factory content remains in place. " * 4,
            "image": "https://cdn.example/existing.png",
        }

        with self.assertRaisesRegex(StateConflict, "refusing to overwrite"):
            self.writer(transport)(self.context, self.release, self.manifest)

        self.assertEqual(transport.imports, 1)
        self.assertEqual(transport.use_case_writes, 0)
        self.assertEqual(transport.story_block_writes, 0)

    def test_unknown_import_recovers_by_get_without_resending(self):
        failed = FactoryTransport(fail_get=True)
        with self.assertRaises(AmbiguousEffectError):
            self.writer(failed)(self.context, self.release, self.manifest)
        intent = self.ledger.latest("verified-toy", "factory-import")
        self.assertEqual(intent.state, "unknown")
        self.assertIsNotNone(intent.response)

        recovery = FactoryTransport()
        receipt = self.writer(recovery)(self.context, self.release, self.manifest)
        self.assertTrue(receipt.is_verified_draft)
        self.assertEqual(recovery.imports, 0)
        self.assertEqual(self.ledger.get(intent.intent_id).state, "succeeded")

    def test_lost_import_response_recovers_by_stable_slug_without_resending(self):
        class LostImportResponse(FactoryTransport):
            def __init__(self):
                super().__init__()
                self.lost = False

            def __call__(self, method, url, headers, body, timeout):
                response = super().__call__(method, url, headers, body, timeout)
                if method == "POST" and url.endswith("/designs/import") and not self.lost:
                    self.lost = True
                    raise RuntimeError("response lost after exact import")
                return response

        transport = LostImportResponse()
        with self.assertRaises(AmbiguousEffectError):
            self.writer(transport)(self.context, self.release, self.manifest)
        intent = self.ledger.latest("verified-toy", "factory-import")
        self.assertEqual(intent.state, "unknown")
        self.assertIsNone(intent.response)

        receipt = self.writer(transport)(self.context, self.release, self.manifest)

        self.assertTrue(receipt.is_verified_draft)
        self.assertEqual(transport.imports, 1)
        self.assertEqual(self.ledger.get(intent.intent_id).state, "succeeded")

    def test_import_category_must_survive_authenticated_readback(self):
        class CategoryChangesAfterImport(FactoryTransport):
            def __call__(self, method, url, headers, body, timeout):
                response = super().__call__(method, url, headers, body, timeout)
                if method == "POST" and url.endswith("/designs/import"):
                    self.category_slug = "vases"
                return response

        transport = CategoryChangesAfterImport()

        with self.assertRaisesRegex(
            AmbiguousEffectError,
            "exact readback is not proven",
        ):
            self.writer(transport)(self.context, self.release, self.manifest)

        intent = self.ledger.latest("verified-toy", "factory-import")
        self.assertIsNotNone(intent)
        self.assertEqual(intent.request["metadata"]["category"], "toys")
        self.assertEqual(intent.state, "unknown")

    def test_proven_no_effect_rejection_can_retry_after_host_correction(self):
        rejected = FactoryTransport(import_status=422)
        with self.assertRaises(EffectError):
            self.writer(rejected)(self.context, self.release, self.manifest)
        intent = self.ledger.latest("verified-toy", "factory-import")
        self.assertEqual(intent.state, "rejected")

        corrected = FactoryTransport()
        receipt = self.writer(corrected)(self.context, self.release, self.manifest)

        self.assertTrue(receipt.is_verified_draft)
        self.assertEqual(corrected.imports, 1)
        self.assertEqual(
            self.ledger.get(intent.intent_id).state,
            "succeeded",
        )

    def test_import_infrastructure_failures_are_safe_to_retry(self):
        for status in (500, 524):
            with self.subTest(status=status):
                ledger = EffectLedger(
                    self.root / ("state-%s" % status) / "factory-effects.sqlite3"
                )
                writer = FactoryReleaseWriter(
                    ledger,
                    "alice",
                    FactoryAgentCredentials("alice", "test-secret"),
                    transport=FactoryTransport(import_status=status),
                )
                with self.assertRaisesRegex(
                    EffectError, "rejected model import"
                ):
                    writer(self.context, self.release, self.manifest)
                intent = ledger.latest("verified-toy", "factory-import")
                self.assertIsNotNone(intent)
                self.assertEqual(intent.state, "rejected")

                corrected = FactoryReleaseWriter(
                    ledger,
                    "alice",
                    FactoryAgentCredentials("alice", "test-secret"),
                    transport=FactoryTransport(),
                )
                receipt = corrected(self.context, self.release, self.manifest)

                self.assertTrue(receipt.is_verified_draft)
                self.assertEqual(
                    ledger.get(intent.intent_id).state,
                    "succeeded",
                )


    # Factory weighs every solid of the one STEP that crosses. These pin
    # that it carries printed bodies only, alone, and that bought hardware
    # is billed as extra materials instead.

    def reseal_made(self, files, product=None):
        product_dir = self.root / "resealed-product"
        product_dir.mkdir()
        facts = dict(self.made.product if product is None else product)
        (product_dir / "product.json").write_bytes(canonical_json(facts) + b"\n")
        for path, content in files.items():
            target = product_dir / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(content)
        self.made = Made.from_root(product_dir, facts)
        self.context = ReleaseContext(self.made)
        page_path = self.release / "product.json"
        page = json.loads(page_path.read_text(encoding="utf-8"))
        page["product_artifact_sha256"] = self.made.artifact_sha256
        page_path.write_bytes(canonical_json(page))
        self.manifest = build_artifact_manifest(self.release, created_at="content-addressed")

    def assert_refused_before_any_effect(self, message):
        transport = FactoryTransport()
        with self.assertRaisesRegex(ContractError, message):
            self.writer(transport)(self.context, self.release, self.manifest)
        self.assertEqual(transport.imports, 0)
        self.assertIsNone(self.ledger.latest("verified-toy", "factory-import"))

    def test_a_bought_named_body_in_the_primary_is_refused(self):
        self.reseal_made({"assembled.step": step_solid_document(
            [("workshop", "#4c859e"), ("bought_cell_aaa", "#9aa0a6")])})
        self.assert_refused_before_any_effect("bought_cell_aaa")

    def test_a_magenta_not_printed_body_in_the_primary_is_refused(self):
        self.reseal_made({"assembled.step": step_solid_document(
            [("workshop", "#4c859e"), ("pin#1", "#ff00ff")])})
        self.assert_refused_before_any_effect("not-printed magenta")

    def test_a_kit_not_printed_report_in_made_is_refused(self):
        report = {"not_printed": [{"body": "P01-steel-pin#1", "part": "P01-steel-pin"}]}
        self.reseal_made({
            "assembled.step": TETRA_STEP,
            "measure/not-printed.json": canonical_json(report),
        })
        self.assert_refused_before_any_effect("P01-steel-pin#1")

    def test_a_printed_only_primary_is_not_refused(self):
        self.reseal_made({"assembled.step": step_solid_document(
            [("workshop", "#4c859e"), ("lid", "#d8dee9")])})
        receipt = self.writer(FactoryTransport())(self.context, self.release, self.manifest)
        self.assertTrue(receipt.is_verified_draft)

    def test_a_mesh_in_made_never_crosses_beside_the_primary(self):
        self.reseal_made({"assembled.step": TETRA_STEP, "extras/widget.stl": b"solid widget\n"})
        self.assert_refused_before_any_effect("mesh Factory would weigh")

    def test_the_handoff_check_refuses_a_second_step(self):
        transport = FactoryTransport()
        self.writer(transport)(self.context, self.release, self.manifest)
        call = next(call for call in transport.calls if call[1].endswith("/designs/import"))
        content = multipart_parts(call[2], call[3])["file"][0]
        buffer = io.BytesIO()
        with zipfile.ZipFile(io.BytesIO(content)) as source, zipfile.ZipFile(buffer, "w") as target:
            for info in source.infolist():
                target.writestr(info, source.read(info.filename))
            target.writestr("scene/review.step", TETRA_STEP)
        with self.assertRaisesRegex(ContractError, "exactly the primary STEP"):
            factory_module._assert_factory_handoff(buffer.getvalue())

    def test_bought_hardware_is_sent_as_extra_materials_and_bound_in_the_intent(self):
        product = dict(self.made.product)
        product["bought_hardware"] = [
            {"part": "m6-nut", "name": "M6 nut", "bodies": ["nut_a", "nut_b"], "count": 2,
             "unit_price_cents": 12, "price_source": "operator"},
            {"part": "rod", "name": "M6 rod 250 mm", "bodies": ["rod"], "count": 1,
             "unit_price_cents": 150, "price_source": "operator"},
        ]
        self.reseal_made({"assembled.step": TETRA_STEP}, product)
        transport = FactoryTransport()
        self.writer(transport)(self.context, self.release, self.manifest)
        call = next(call for call in transport.calls if call[1].endswith("/designs/import"))
        sent = json.loads(multipart_parts(call[2], call[3])["extra_materials"][0])
        expected = [{"name": "M6 nut (x2)", "price_cents": 24},
                    {"name": "M6 rod 250 mm", "price_cents": 150}]
        self.assertEqual(sent, expected)
        intent = self.ledger.latest("verified-toy", "factory-import")
        self.assertEqual(intent.request["extra_materials"], expected)

    def test_an_unpriced_bought_part_is_refused_not_billed_as_zero(self):
        product = dict(self.made.product)
        product["bought_hardware"] = [
            {"part": "m6-nut", "name": "M6 nut", "bodies": ["nut"], "count": 1,
             "unit_price_cents": None, "price_source": "operator"},
        ]
        self.reseal_made({"assembled.step": TETRA_STEP}, product)
        self.assert_refused_before_any_effect("no unit price")

    def test_no_bought_hardware_sends_no_extra_materials_field(self):
        transport = FactoryTransport()
        self.writer(transport)(self.context, self.release, self.manifest)
        call = next(call for call in transport.calls if call[1].endswith("/designs/import"))
        self.assertNotIn("extra_materials", multipart_parts(call[2], call[3]))
        intent = self.ledger.latest("verified-toy", "factory-import")
        self.assertNotIn("extra_materials", intent.request)

    # ADR 0095 (2026-11-07): the printed-only primary and the sealed extras.

    PRINTED = "cad/measure/electrical/printed.step"

    def seal_printed_primary(self, **changes):
        scene = step_solid_document([("workshop", "#4c859e"), ("bought_led", "#ff00ff")])
        self.reseal_made({"assembled.step": scene, self.PRINTED: TETRA_STEP})
        record = {
            "path": self.PRINTED, "sha256": hashlib.sha256(TETRA_STEP).hexdigest(),
            "scene_path": "assembled.step", "scene_sha256": hashlib.sha256(scene).hexdigest(),
            "removed": ["bought_led"], "printed_bodies": 1, "removed_bodies": 1,
        }
        record.update(changes)
        self.context = ReleaseContext(self.made, printed_primary=record)
        return scene

    def test_the_printed_only_primary_is_the_one_step_that_crosses(self):
        scene = self.seal_printed_primary()
        transport = FactoryTransport()
        receipt = self.writer(transport)(self.context, self.release, self.manifest)
        self.assertTrue(receipt.is_verified_draft)
        call = next(call for call in transport.calls if call[1].endswith("/designs/import"))
        with zipfile.ZipFile(io.BytesIO(multipart_parts(call[2], call[3])["file"][0])) as archive:
            steps = sorted(name for name in archive.namelist()
                           if PurePosixPath(name).suffix.casefold() in {".step", ".stp"})
            self.assertEqual(steps, ["assembled.step"])
            self.assertEqual(archive.read("assembled.step"), TETRA_STEP)
            facts = json.loads(archive.read("workshop-product-facts.json"))
        self.assertEqual(facts["primary_model"]["sha256"], hashlib.sha256(TETRA_STEP).hexdigest())
        self.assertEqual(facts["printed_primary"], {
            "source_path": self.PRINTED, "scene_path": "assembled.step",
            "scene_sha256": hashlib.sha256(scene).hexdigest(), "removed": ["bought_led"]})

    def test_a_scene_with_bought_bodies_and_no_printed_record_is_still_refused(self):
        self.seal_printed_primary()
        self.context = ReleaseContext(self.made)
        self.assert_refused_before_any_effect("bought_led")

    def test_a_printed_record_that_is_not_the_sealed_bytes_is_refused(self):
        for changes, message in (
            ({"sha256": "0" * 64}, "is not sealed in Made"),
            ({"path": "cad/measure/electrical/missing.step"}, "is not sealed in Made"),
            ({"scene_sha256": "0" * 64}, "checked against another scene"),
            ({"extra": True}, "malformed"),
        ):
            self.seal_printed_primary(**changes)
            self.assert_refused_before_any_effect(message)
            shutil.rmtree(self.root / "resealed-product")

    # ADR 0104 decision 4: a kit's print layout crosses in place of its scene.

    LAYOUT = "cad/measure/kit/print.step"
    LAYOUT_RECORD = "cad/measure/kit/print.json"

    def seal_kit_layout(self, **changes):
        scene = step_solid_document([("workshop", "#4c859e"), ("P01-steel-pin#1", "#ff00ff")])
        listed = canonical_json({"kind": "kit-not-printed",
                                 "bodies": [{"body": "P01-steel-pin#1", "part": "P01-steel-pin"}]})
        layout_record = canonical_json({"kind": "kit-print-layout"})
        self.reseal_made({"assembled.step": scene, self.LAYOUT: TETRA_STEP,
                          self.LAYOUT_RECORD: layout_record, "cad/measure/not-printed.json": listed})
        record = {
            "path": self.LAYOUT, "sha256": hashlib.sha256(TETRA_STEP).hexdigest(),
            "scene_path": "assembled.step", "scene_sha256": hashlib.sha256(scene).hexdigest(),
            "removed": ["P01-steel-pin#1"], "printed_bodies": 1, "removed_bodies": 1,
            "layout_path": self.LAYOUT_RECORD, "layout_sha256": hashlib.sha256(layout_record).hexdigest(),
        }
        record.update(changes)
        self.context = ReleaseContext(self.made, printed_primary=record)

    def test_a_kit_scene_listed_under_bodies_is_refused(self):
        report = {"kind": "kit-not-printed", "bodies": [{"body": "P01-steel-pin#1", "part": "P01-steel-pin"}]}
        self.reseal_made({"assembled.step": TETRA_STEP, "cad/measure/not-printed.json": canonical_json(report)})
        self.assert_refused_before_any_effect("P01-steel-pin#1")

    def test_a_kit_print_layout_is_the_one_step_that_crosses(self):
        self.seal_kit_layout()
        transport = FactoryTransport()
        receipt = self.writer(transport)(self.context, self.release, self.manifest)
        self.assertTrue(receipt.is_verified_draft)
        call = next(call for call in transport.calls if call[1].endswith("/designs/import"))
        with zipfile.ZipFile(io.BytesIO(multipart_parts(call[2], call[3])["file"][0])) as archive:
            steps = sorted(name for name in archive.namelist()
                           if PurePosixPath(name).suffix.casefold() in {".step", ".stp"})
            self.assertEqual(steps, ["assembled.step"])
            self.assertEqual(archive.read("assembled.step"), TETRA_STEP)
            facts = json.loads(archive.read("workshop-product-facts.json"))
        self.assertEqual(facts["printed_primary"]["source_path"], self.LAYOUT)
        self.assertEqual(facts["printed_primary"]["removed"], ["P01-steel-pin#1"])

    def test_a_kit_layout_record_that_is_not_sealed_is_refused(self):
        for changes, message in (
            ({"layout_sha256": "0" * 64}, "layout's record is not sealed"),
            ({"layout_path": "cad/measure/kit/missing.json"}, "layout's record is not sealed"),
            ({"sha256": "0" * 64}, "is not sealed in Made"),
        ):
            self.seal_kit_layout(**changes)
            self.assert_refused_before_any_effect(message)
            shutil.rmtree(self.root / "resealed-product")

    def test_a_kit_layout_may_say_it_ships_no_spares_and_list_shared_prints(self):
        # ADR 0104 amendment and ADR 0092 amendment 2026-11-26: the accepted
        # check carries "spares": "none" and its shared print codes; neither
        # is a malformed record, and a wrong value still is.
        self.seal_kit_layout(spares="none", shared_prints={"L37": ["L37-cap-a", "L38-cap-b"]})
        receipt = self.writer(FactoryTransport())(self.context, self.release, self.manifest)
        self.assertTrue(receipt.is_verified_draft)

    def test_a_kit_layout_may_say_which_write_of_each_step_it_kept(self):
        # 2026-11-30: with or without pcurves; it changes nothing that crosses.
        self.seal_kit_layout(step_writes={"cad/measure/kit/print.step": {
            "write": "no-pcurves", "max_boundary_mm": 2.4e-4, "bodies": 83}})
        receipt = self.writer(FactoryTransport())(self.context, self.release, self.manifest)
        self.assertTrue(receipt.is_verified_draft)

    def test_a_kit_layouts_optional_fields_are_still_checked(self):
        for changes in ({"spares": "some"}, {"shared_prints": {"L37": []}}, {"shared_prints": ["L37"]},
                        {"step_writes": ["no-pcurves"]}, {"step_writes": {"print.step": {"write": "maybe"}}}):
            self.seal_kit_layout(**changes)
            self.assert_refused_before_any_effect("printed-only primary is malformed")
            shutil.rmtree(self.root / "resealed-product")

    # ADR 0104 (2026-11-23): a kit that sealed its printed-only scene ships
    # it as the root primary and the layout under parts/.

    PRINTED_SCENE = "cad/measure/kit/scene.step"

    def seal_kit_scene(self, scene_bytes=None, **changes):
        printed = scene_bytes or step_solid_document([("workshop", "#4c859e"), ("T01-tray", "#d8dee9")])
        scene = step_solid_document([("workshop", "#4c859e"), ("T01-tray", "#d8dee9"),
                                     ("P01-steel-pin#1", "#ff00ff")])
        listed = canonical_json({"kind": "kit-not-printed",
                                 "bodies": [{"body": "P01-steel-pin#1", "part": "P01-steel-pin"}]})
        layout_record = canonical_json({"kind": "kit-print-layout"})
        self.reseal_made({"assembled.step": scene, self.LAYOUT: TETRA_STEP, self.PRINTED_SCENE: printed,
                          self.LAYOUT_RECORD: layout_record, "cad/measure/not-printed.json": listed})
        record = {
            "path": self.LAYOUT, "sha256": hashlib.sha256(TETRA_STEP).hexdigest(),
            "scene_path": "assembled.step", "scene_sha256": hashlib.sha256(scene).hexdigest(),
            "removed": ["P01-steel-pin#1"], "printed_bodies": 1, "removed_bodies": 1,
            "layout_path": self.LAYOUT_RECORD, "layout_sha256": hashlib.sha256(layout_record).hexdigest(),
            "printed_scene_path": self.PRINTED_SCENE,
            "printed_scene_sha256": hashlib.sha256(printed).hexdigest(), "pieces": 119,
        }
        record.update(changes)
        self.context = ReleaseContext(self.made, printed_primary=record)
        return printed

    def kit_scene_handoff(self, transport):
        call = next(call for call in transport.calls if call[1].endswith("/designs/import"))
        parts = multipart_parts(call[2], call[3])
        return parts, parts["file"][0]

    def test_a_kit_printed_scene_is_the_primary_and_its_layout_crosses_under_parts(self):
        printed = self.seal_kit_scene()
        transport = FactoryTransport()
        receipt = self.writer(transport)(self.context, self.release, self.manifest)
        self.assertTrue(receipt.is_verified_draft)
        parts, content = self.kit_scene_handoff(transport)
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            steps = sorted(name for name in archive.namelist()
                           if PurePosixPath(name).suffix.casefold() in {".step", ".stp"})
            self.assertEqual(steps, ["assembled.step", "parts/kit-print.step"])
            self.assertEqual(archive.read("assembled.step"), printed)
            self.assertEqual(archive.read("parts/kit-print.step"), TETRA_STEP)
            facts = json.loads(archive.read("workshop-product-facts.json"))
        self.assertNotIn("assembled", PurePosixPath(factory_module.FACTORY_KIT_LAYOUT_PATH).stem)
        self.assertEqual(facts["primary_model"]["sha256"], hashlib.sha256(printed).hexdigest())
        self.assertEqual(facts["printed_primary"]["source_path"], self.PRINTED_SCENE)
        self.assertEqual(facts["print_layout"], {
            "path": "parts/kit-print.step", "sha256": hashlib.sha256(TETRA_STEP).hexdigest(),
            "source_path": self.LAYOUT, "pieces": 119})
        self.assertEqual(parts["piece_count"], [b"119"])
        self.assertEqual(self.ledger.latest("verified-toy", "factory-import").request["piece_count"], 119)

    def test_a_kit_layout_without_a_scene_sends_no_piece_count(self):
        self.seal_kit_layout()
        transport = FactoryTransport()
        self.writer(transport)(self.context, self.release, self.manifest)
        parts, _content = self.kit_scene_handoff(transport)
        self.assertNotIn("piece_count", parts)
        self.assertNotIn("piece_count", self.ledger.latest("verified-toy", "factory-import").request)

    def test_a_kit_scene_record_that_is_not_sealed_or_counted_is_refused(self):
        for changes, message in (
            ({"printed_scene_sha256": "0" * 64}, "printed-only scene is not sealed"),
            ({"printed_scene_path": "cad/measure/kit/missing.step"}, "printed-only scene is not sealed"),
            ({"pieces": 0}, "piece count is malformed"),
            ({"pieces": "119"}, "piece count is malformed"),
            ({"pieces": None, "extra": 1}, "printed-only primary is malformed"),
        ):
            self.seal_kit_scene(**changes)
            self.assert_refused_before_any_effect(message)
            shutil.rmtree(self.root / "resealed-product")

    def test_a_kit_printed_scene_with_a_magenta_body_is_refused(self):
        self.seal_kit_scene(step_solid_document([("workshop", "#4c859e"), ("pin", "#ff00ff")]))
        self.assert_refused_before_any_effect("not-printed magenta")

    def test_the_handoff_check_binds_the_kit_layout(self):
        self.seal_kit_scene()
        transport = FactoryTransport()
        self.writer(transport)(self.context, self.release, self.manifest)
        _parts, content = self.kit_scene_handoff(transport)

        def rewritten(change):
            buffer = io.BytesIO()
            with zipfile.ZipFile(io.BytesIO(content)) as source, zipfile.ZipFile(buffer, "w") as target:
                for info in source.infolist():
                    data = source.read(info.filename)
                    name, data = change(info.filename, data)
                    if name is not None:
                        target.writestr(name, data)
            return buffer.getvalue()

        def facts(edit):
            def change(name, data):
                if name != "workshop-product-facts.json":
                    return name, data
                value = json.loads(data)
                edit(value)
                return name, json.dumps(value).encode()
            return change

        cases = (
            (lambda n, d: (n, b"other" if n == "parts/kit-print.step" else d), "kit print layout hash differs"),
            (lambda n, d: (None if n == "parts/kit-print.step" else n, d), "kit print layout is missing"),
            (facts(lambda v: v["print_layout"].update(path="parts/assembled.step")), "kit print layout is malformed"),
            (facts(lambda v: v["print_layout"].update(pieces=0)), "kit print layout is malformed"),
            (facts(lambda v: v.pop("print_layout")), "exactly the primary STEP"),
        )
        for change, message in cases:
            with self.subTest(message=message), self.assertRaisesRegex(ContractError, message):
                factory_module._assert_factory_handoff(rewritten(change))

    def sealed_lamp_context(self, board_price=400, glue_price=32):
        contract = {
            "electrical": {
                "parts": [
                    {"id": "usb", "role": "source", "external": True},
                    {"id": "usb-c", "bought": "usb-c-receptacle-power", "role": "inlet"},
                    {"id": "led-1", "bought": "led-2835-warm-2200k", "role": "load"},
                    {"id": "led-2", "bought": "led-2835-warm-2200k", "role": "load"},
                    {"id": "switch", "bought": "switch-push-latching-8x8", "role": "switch"},
                ],
                "pcba": {"parts": ["usb-c", "led-1", "led-2"], "bounds_mm": [[0, 0, 0], [1, 1, 1]]},
            },
            "bought_parts": {
                "parts": [{"bought": "steel-pin-1.5x29.5", "count": 10}, {"bought": "glue", "count": 1}],
                "pcba": {"unit_price_cents": board_price, "estimate": True, "source": "owner, 2026-11-07"},
            },
        }
        prices = {"usb-c-receptacle-power": 6, "led-2835-warm-2200k": 2, "steel-pin-1.5x29.5": 6,
                  "switch-push-latching-8x8": 10}
        if glue_price is not None:
            prices["glue"] = glue_price
        catalogue = {
            "bought_parts": {
                "usb-c-receptacle-power": {"name": "USB-C receptacle"},
                "led-2835-warm-2200k": {"name": "Warm LED 2835"},
                "switch-push-latching-8x8": {"name": "Latching push switch 8 x 8"},
                "steel-pin-1.5x29.5": {"name": "Steel pin 1.5 x 29.5"},
                "glue": {"name": "Glue"},
            },
            "unit_prices": prices,
        }
        self.context = ReleaseContext(
            self.made, wish_context={"design_contract": contract, "kit_catalogue": catalogue})

    def test_every_sealed_bought_part_and_the_board_are_billed_and_recorded(self):
        self.sealed_lamp_context()
        transport = FactoryTransport()
        receipt = self.writer(transport)(self.context, self.release, self.manifest)
        self.assertTrue(receipt.is_verified_draft)
        call = next(call for call in transport.calls if call[1].endswith("/designs/import"))
        sent = json.loads(multipart_parts(call[2], call[3])["extra_materials"][0])
        # The board's price includes its receptacle and LEDs (owner,
        # 2026-11-08); the off-board switch is billed.
        expected = [
            {"name": "Latching push switch 8 x 8", "price_cents": 10},
            {"name": "Steel pin 1.5 x 29.5 (x10)", "price_cents": 60},
            {"name": "Glue", "price_cents": 32},
            {"name": "Factory-assembled circuit board (PCBA)", "price_cents": 400},
        ]
        self.assertEqual(sent, expected)
        intent = self.ledger.latest("verified-toy", "factory-import")
        self.assertEqual(intent.request["extra_materials"], expected)
        board = intent.request["bought_parts"][-1]
        self.assertEqual((board["part"], board["unit_price_cents"], board["estimate"], board["source"]),
                         ("pcba", 400, True, "owner, 2026-11-07"))
        self.assertEqual({line["price_source"] for line in intent.request["bought_parts"][:-1]}, {"catalogue"})

    def test_an_unpriced_sealed_part_or_board_refuses_before_any_effect(self):
        self.sealed_lamp_context(glue_price=None)
        self.assert_refused_before_any_effect("no sealed price.*: glue")
        self.sealed_lamp_context()
        del self.context.wish.context["design_contract"]["bought_parts"]["pcba"]
        self.assert_refused_before_any_effect("no sealed price.*: pcba")

    def test_a_readback_without_the_requested_extras_is_not_accepted(self):
        self.sealed_lamp_context()
        transport = FactoryTransport()
        transport.drop_extra_materials = True
        # The import landed, so the effect is ambiguous rather than refused,
        # and its readback check names no price.
        with self.assertRaisesRegex(AmbiguousEffectError, "exact readback is not proven"):
            self.writer(transport)(self.context, self.release, self.manifest)
        self.assertEqual(transport.imports, 1)
        # The same import with its extras read back is accepted.
        transport.drop_extra_materials = False
        receipt = self.writer(transport)(self.context, self.release, self.manifest)
        self.assertTrue(receipt.is_verified_draft)
        self.assertEqual(transport.imports, 1, "the retry reconciles, never re-imports")

def draft_factory_content():
    return {
        "use_case": {
            "label": "A quick tabletop challenge",
            "body": "x" * 180,
            "image": "https://cdn.example/cover.png",
        },
        "story_blocks": [
            {
                "lead": "Digitally checked",
                "body": "y" * 180,
            }
        ],
    }


def draft_receipt():
    content = draft_factory_content()
    return Receipt(
        payload_sha256="f" * 64,
        artifact_sha256="a" * 64,
        adapter="factory",
        status="draft",
        observed_at=OBSERVED,
        reference="design-1",
        details={
            "product_id": "verified-toy",
            "release_sha256": "b" * 64,
            "playtest_evidence_sha256": "c" * 64,
            "handoff_artifact_sha256": "d" * 64,
            "product_page_sha256": "e" * 64,
            "manual_sha256": "1" * 64,
            "factory_category_slug": FACTORY_TOY_CATEGORY_SLUG,
            "factory_content_sha256": hashlib.sha256(
                canonical_json(content)
            ).hexdigest(),
            "factory_content": content,
            "factory_content_mapping": "workshop-release-v3-to-factory-content-v1",
            "page_url": "https://www.autonomous.ai/toys/product/verified-toy",
        },
        design_id="design-1",
        slug="verified-toy",
        owner_id="owner-alice",
        root_id="design-1",
        current_history_id="history-1",
        project_url="https://cdn.autonomous.ai/projects/history-1/",
    )


def pdf_draft_receipt():
    return Receipt(
        payload_sha256="f" * 64,
        artifact_sha256="a" * 64,
        adapter="factory",
        status="draft",
        observed_at=OBSERVED,
        reference="design-1",
        details={
            "product_id": "verified-toy",
            "release_sha256": "b" * 64,
            "playtest_evidence_sha256": "c" * 64,
            "handoff_artifact_sha256": "d" * 64,
            "product_page_sha256": "e" * 64,
            "manual_path": "MANUAL.pdf",
            "manual_sha256": hashlib.sha256(PDF_MANUAL).hexdigest(),
            "factory_category_slug": FACTORY_TOY_CATEGORY_SLUG,
            "page_url": "https://www.autonomous.ai/toys/product/verified-toy",
        },
        design_id="design-1",
        slug="verified-toy",
        owner_id="owner-alice",
        root_id="design-1",
        current_history_id="history-1",
        project_url="https://cdn.autonomous.ai/projects/history-1/",
    )


class FactoryPublicTransitionTest(unittest.TestCase):
    def test_explicit_transition_is_fenced_then_proven_by_get(self):
        with tempfile.TemporaryDirectory() as temporary:
            ledger = EffectLedger(Path(temporary) / "effects.sqlite3")
            transport = FactoryTransport()
            content = draft_factory_content()
            transport.use_case = content["use_case"]
            transport.story_blocks = content["story_blocks"]
            session = FactoryAgentSession(
                FactoryAgentCredentials("alice", "test-secret"), transport=transport
            )
            receipt = FactoryPublicTransition(ledger, session).publish(draft_receipt())
        self.assertTrue(receipt.is_verified_public)
        self.assertEqual(
            receipt.details["factory_category_slug"],
            FACTORY_TOY_CATEGORY_SLUG,
        )
        publish = [call for call in transport.calls if call[1].endswith("/publish")]
        self.assertEqual(len(publish), 1)
        self.assertIsNone(publish[0][3])
        self.assertIn("Idempotency-Key", publish[0][2])

    def test_pdf_first_transition_publishes_without_rich_content_writes(self):
        with tempfile.TemporaryDirectory() as temporary:
            ledger = EffectLedger(Path(temporary) / "effects.sqlite3")
            transport = FactoryTransport()
            session = FactoryAgentSession(
                FactoryAgentCredentials("alice", "test-secret"), transport=transport
            )

            receipt = FactoryPublicTransition(ledger, session).publish(
                pdf_draft_receipt()
            )

            intent = ledger.latest("verified-toy", "factory-publish")
        self.assertTrue(receipt.is_verified_public)
        self.assertEqual(receipt.details["manual_path"], "MANUAL.pdf")
        self.assertEqual(intent.request["manual_path"], "MANUAL.pdf")
        self.assertEqual(intent.request["category_slug"], "toys")
        self.assertNotIn("factory_content_sha256", intent.request)
        self.assertEqual(transport.use_case_writes, 0)
        self.assertEqual(transport.story_block_writes, 0)
        self.assertEqual(transport.project_file_reads, 2)
        self.assertEqual(
            receipt.details["manual_url"],
            "https://cdn.autonomous.ai/projects/history-1/manual.pdf",
        )
        self.assertEqual(
            receipt.details["manual_readback_sha256"],
            receipt.details["manual_sha256"],
        )

    def test_pdf_first_transition_checks_manual_before_publish(self):
        with tempfile.TemporaryDirectory() as temporary:
            ledger = EffectLedger(Path(temporary) / "effects.sqlite3")
            transport = FactoryTransport(manual_bytes=b"changed remote manual")
            session = FactoryAgentSession(
                FactoryAgentCredentials("alice", "test-secret"), transport=transport
            )

            with self.assertRaisesRegex(
                AmbiguousEffectError, "preflight is unavailable"
            ):
                FactoryPublicTransition(ledger, session).publish(
                    pdf_draft_receipt()
                )

        self.assertEqual(transport.project_file_reads, 1)
        self.assertFalse(
            any(call[1].endswith("/publish") for call in transport.calls)
        )

    def test_unknown_publication_never_blindly_retries(self):
        class UnknownPublish(FactoryTransport):
            def __call__(self, method, url, headers, body, timeout):
                if method == "POST" and url.endswith("/publish"):
                    self.calls.append((method, url, dict(headers), body, timeout))
                    raise RuntimeError("connection lost")
                return super().__call__(method, url, headers, body, timeout)

        with tempfile.TemporaryDirectory() as temporary:
            ledger = EffectLedger(Path(temporary) / "effects.sqlite3")
            transport = UnknownPublish()
            content = draft_factory_content()
            transport.use_case = content["use_case"]
            transport.story_blocks = content["story_blocks"]
            session = FactoryAgentSession(
                FactoryAgentCredentials("alice", "test-secret"), transport=transport
            )
            transition = FactoryPublicTransition(ledger, session)
            with self.assertRaises(AmbiguousEffectError):
                transition.publish(draft_receipt())
            with self.assertRaises(AmbiguousEffectError):
                transition.publish(draft_receipt())
        self.assertEqual(
            len([call for call in transport.calls if call[1].endswith("/publish")]),
            1,
        )

    def _settling_publish(self, transport, *, sleeper):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        ledger = EffectLedger(Path(temporary.name) / "effects.sqlite3")
        content = draft_factory_content()
        transport.use_case = content["use_case"]
        transport.story_blocks = content["story_blocks"]
        session = FactoryAgentSession(
            FactoryAgentCredentials("alice", "test-secret"),
            transport=transport,
            sleeper=sleeper,
        )
        return ledger, FactoryPublicTransition(ledger, session)

    def test_accepted_publication_waits_for_the_listing_to_go_active(self):
        transport = _SlowListingTransport(draft_reads=3)
        waits = []
        ledger, transition = self._settling_publish(transport, sleeper=waits.append)

        receipt = transition.publish(draft_receipt())

        self.assertTrue(receipt.is_verified_public)
        self.assertEqual(ledger.latest("verified-toy", "factory-publish").state, "succeeded")
        self.assertEqual(waits, [PUBLICATION_SETTLE_INTERVAL_SECONDS] * 3)
        self.assertEqual(transport.publish_posts, 1)

    def test_a_listing_that_never_settles_is_pending_after_a_bounded_wait(self):
        transport = _SlowListingTransport(draft_reads=10**6)
        waits = []
        ledger, transition = self._settling_publish(transport, sleeper=waits.append)

        with self.assertRaisesRegex(FactoryPublicationPending, "outcome is unknown"):
            transition.publish(draft_receipt())

        intent = ledger.latest("verified-toy", "factory-publish")
        self.assertEqual(intent.state, "unknown")
        self.assertEqual(len(waits), PUBLICATION_SETTLE_POLLS)
        self.assertEqual(transport.publish_posts, 1)

    def test_a_later_run_reconciles_a_settled_listing_without_resending(self):
        transport = _SlowListingTransport(draft_reads=10**6)
        ledger, transition = self._settling_publish(transport, sleeper=lambda seconds: None)
        with self.assertRaises(FactoryPublicationPending):
            transition.publish(draft_receipt())

        transport.draft_reads = 0
        receipt = transition.publish(draft_receipt())

        self.assertTrue(receipt.is_verified_public)
        self.assertEqual(ledger.latest("verified-toy", "factory-publish").state, "succeeded")
        self.assertEqual(transport.publish_posts, 1)

    def test_a_rerun_before_the_listing_settles_is_pending_and_never_waits_or_resends(self):
        transport = _SlowListingTransport(draft_reads=10**6)
        waits = []
        unused_ledger, transition = self._settling_publish(transport, sleeper=waits.append)
        with self.assertRaises(FactoryPublicationPending):
            transition.publish(draft_receipt())
        del waits[:]

        with self.assertRaises(FactoryPublicationPending):
            transition.publish(draft_receipt())

        self.assertEqual(waits, [])
        self.assertEqual(transport.publish_posts, 1)

    def test_transient_readback_failure_during_the_wait_keeps_waiting(self):
        transport = _SlowListingTransport(draft_reads=2, unavailable_reads=2)
        waits = []
        unused_ledger, transition = self._settling_publish(transport, sleeper=waits.append)

        self.assertTrue(transition.publish(draft_receipt()).is_verified_public)
        self.assertEqual(len(waits), 4)
        self.assertEqual(transport.publish_posts, 1)

    def test_a_lost_send_is_never_waited_on(self):
        class LostSend(_SlowListingTransport):
            def __call__(self, method, url, headers, body, timeout):
                if method == "POST" and url.endswith("/publish"):
                    self.publish_posts += 1
                    raise RuntimeError("connection lost")
                return super().__call__(method, url, headers, body, timeout)

        transport = LostSend(draft_reads=10**6)
        waits = []
        unused_ledger, transition = self._settling_publish(transport, sleeper=waits.append)

        with self.assertRaises(FactoryPublicationPending):
            transition.publish(draft_receipt())

        self.assertEqual(waits, [])
        self.assertEqual(transport.publish_posts, 1)

    def test_a_rejected_publication_is_not_waited_on(self):
        class Rejected(_SlowListingTransport):
            def __call__(self, method, url, headers, body, timeout):
                if method == "POST" and url.endswith("/publish"):
                    self.publish_posts += 1
                    return HttpResponse(403, {}, b"{}")
                return super().__call__(method, url, headers, body, timeout)

        transport = Rejected(draft_reads=10**6)
        waits = []
        ledger, transition = self._settling_publish(transport, sleeper=waits.append)

        with self.assertRaisesRegex(EffectError, "rejected publication"):
            transition.publish(draft_receipt())

        self.assertEqual(waits, [])
        self.assertEqual(ledger.latest("verified-toy", "factory-publish").state, "rejected")

    def test_changed_page_content_is_not_published(self):
        with tempfile.TemporaryDirectory() as temporary:
            ledger = EffectLedger(Path(temporary) / "effects.sqlite3")
            transport = FactoryTransport()
            transport.use_case = {
                **draft_factory_content()["use_case"],
                "label": "Changed elsewhere",
            }
            transport.story_blocks = draft_factory_content()["story_blocks"]
            session = FactoryAgentSession(
                FactoryAgentCredentials("alice", "test-secret"), transport=transport
            )

            with self.assertRaisesRegex(StateConflict, "content changed"):
                FactoryPublicTransition(ledger, session).publish(draft_receipt())

        self.assertFalse(
            any(call[1].endswith("/publish") for call in transport.calls)
        )

    def test_changed_category_is_not_published(self):
        with tempfile.TemporaryDirectory() as temporary:
            ledger = EffectLedger(Path(temporary) / "effects.sqlite3")
            transport = FactoryTransport(category_slug="vases")
            content = draft_factory_content()
            transport.use_case = content["use_case"]
            transport.story_blocks = content["story_blocks"]
            session = FactoryAgentSession(
                FactoryAgentCredentials("alice", "test-secret"), transport=transport
            )

            with self.assertRaisesRegex(StateConflict, "category changed"):
                FactoryPublicTransition(ledger, session).publish(draft_receipt())

        self.assertFalse(
            any(call[1].endswith("/publish") for call in transport.calls)
        )

    def test_changed_category_after_publish_keeps_outcome_unknown(self):
        class CategoryChangesOnPublish(FactoryTransport):
            def __call__(self, method, url, headers, body, timeout):
                response = super().__call__(method, url, headers, body, timeout)
                if method == "POST" and url.endswith("/publish"):
                    self.category_slug = "vases"
                return response

        with tempfile.TemporaryDirectory() as temporary:
            ledger = EffectLedger(Path(temporary) / "effects.sqlite3")
            transport = CategoryChangesOnPublish()
            content = draft_factory_content()
            transport.use_case = content["use_case"]
            transport.story_blocks = content["story_blocks"]
            session = FactoryAgentSession(
                FactoryAgentCredentials("alice", "test-secret"), transport=transport
            )

            with self.assertRaisesRegex(
                AmbiguousEffectError,
                "outcome is unknown",
            ):
                FactoryPublicTransition(ledger, session).publish(draft_receipt())
            intent = ledger.latest("verified-toy", "factory-publish")

        self.assertEqual(intent.state, "unknown")
        self.assertEqual(
            len([call for call in transport.calls if call[1].endswith("/publish")]),
            1,
        )

    def test_historical_categoryless_draft_remains_publishable(self):
        with tempfile.TemporaryDirectory() as temporary:
            ledger = EffectLedger(Path(temporary) / "effects.sqlite3")
            transport = FactoryTransport(category_slug="vases")
            content = draft_factory_content()
            transport.use_case = content["use_case"]
            transport.story_blocks = content["story_blocks"]
            session = FactoryAgentSession(
                FactoryAgentCredentials("alice", "test-secret"), transport=transport
            )
            historical = draft_receipt()
            historical = Receipt.from_dict(
                {
                    **historical.to_dict(),
                    "details": {
                        key: value
                        for key, value in historical.details.items()
                        if key != "factory_category_slug"
                    },
                }
            )

            receipt = FactoryPublicTransition(ledger, session).publish(historical)
            intent = ledger.latest("verified-toy", "factory-publish")

        self.assertTrue(receipt.is_verified_public)
        self.assertNotIn("factory_category_slug", receipt.details)
        self.assertNotIn("category_slug", intent.request)


if __name__ == "__main__":
    unittest.main()


def assembly_package_document(occurrences):
    """The cadgen assembly-package Make seals at assembled.step.json."""

    return {
        "schemaVersion": 2,
        "profile": "index",
        "entryKind": "assembly",
        "kind": "assembly-package",
        "packageSchemaVersion": 3,
        "rootName": "verified-toy",
        "units": "mm",
        "occurrences": [
            {
                "id": "o1.%d.1" % (index + 1),
                "name": name,
                "component": "c%d" % index,
                "transform": [
                    1.0, 0.0, 0.0, float(index * 10),
                    0.0, 1.0, 0.0, 0.0,
                    0.0, 0.0, 1.0, 0.0,
                    0.0, 0.0, 0.0, 1.0,
                ],
                "color": colour,
            }
            for index, (name, colour) in enumerate(occurrences)
        ],
        "stats": {"occurrenceCount": len(occurrences), "shapeCount": len(occurrences)},
    }


PNG_COVER = (
    b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\rIHDR" + b"\x00" * 13 + b"host hero render"
)


class AssemblyPackageHandoffTest(unittest.TestCase):
    """A sealed assembly-package still crosses as its one assembled STEP."""

    writer = FactoryReleaseTest.writer
    _reseal_product = FactoryReleaseTest._reseal_product

    def setUp(self):
        FactoryReleaseTest.setUp(self)

    def _seal_package(self, *, parts=True, step_colours=True, package_colours=True):
        product = self.made.artifact_root
        if parts:
            (product / "parts").mkdir(exist_ok=True)
            # Part STEPs carry the same styling decision as the assembly: a
            # sealed part colour would otherwise outvote the package's.
            (product / "parts/owl.step").write_bytes(
                step_solid_document(
                    [("owl", "#d8dee9" if step_colours else None)]
                )
            )
            (product / "parts/chick.step").write_bytes(
                step_solid_document(
                    [("chick", "#d89b3c" if step_colours else None)], start_index=1
                )
            )
        (product / "assembled.step").write_bytes(
            step_solid_document(
                [("owl", "#d8dee9"), ("chick", "#d89b3c")]
                if step_colours
                else [("owl", None), ("chick", None)]
            )
        )
        (product / "assembled.step.json").write_bytes(
            canonical_json(
                assembly_package_document(
                    [
                        ("owl", [0.3, 0.52, 0.62, 1.0] if package_colours else None),
                        ("chick", [0.82, 0.51, 0.18, 1.0] if package_colours else None),
                    ]
                )
            )
            + b"\n"
        )
        self._reseal_product()

    def _import_archive(self, transport):
        import_call = next(
            call for call in transport.calls if call[1].endswith("/designs/import")
        )
        parts = multipart_parts(import_call[2], import_call[3])
        return zipfile.ZipFile(io.BytesIO(parts["file"][0]))

    def test_a_packaged_assembly_ships_only_its_assembled_step(self):
        self._seal_package()
        transport = FactoryTransport(
            assembly_parts=[
                {"order": 0, "mesh_name": "owl", "part": "owl.step", "color": None},
                {"order": 1, "mesh_name": "chick", "part": "chick.step", "color": None},
            ]
        )

        receipt = self.writer(transport)(self.context, self.release, self.manifest)

        self.assertTrue(receipt.is_verified_draft)
        with self._import_archive(transport) as archive:
            steps = [name for name in archive.namelist() if name.endswith(".step")]
            self.assertEqual(steps, ["assembled.step"])
            facts = json.loads(archive.read("workshop-product-facts.json"))
            self.assertNotIn("factory_assembly", facts)
        self.assertEqual(receipt.details["handoff_transport"], "single-mesh")
        self.assertEqual(receipt.details["occurrence_count"], 1)
        self.assertEqual(
            transport.part_color_writes,
            [[{"order": 0, "color": "#d8dee9"}, {"order": 1, "color": "#d89b3c"}]],
        )

    def test_a_package_without_production_parts_degrades_to_one_mesh_visibly(self):
        self._seal_package(parts=False)
        transport = FactoryTransport()

        receipt = self.writer(transport)(self.context, self.release, self.manifest)

        with self._import_archive(transport) as archive:
            stls = [name for name in archive.namelist() if name.endswith(".step")]
            self.assertEqual(stls, ["assembled.step"])
        self.assertEqual(receipt.details["handoff_transport"], "single-mesh")
        self.assertEqual(receipt.details["occurrence_count"], 1)
        self.assertIsNone(self.ledger.latest("verified-toy", "factory-part-colors"))

    def test_package_colours_apply_when_the_step_is_unstyled(self):
        self._seal_package(step_colours=False)
        transport = FactoryTransport(
            assembly_parts=[
                {"order": 0, "mesh_name": "owl", "part": "owl.step", "color": None},
                {"order": 1, "mesh_name": "chick", "part": "chick.step", "color": None},
            ]
        )

        self.writer(transport)(self.context, self.release, self.manifest)

        self.assertEqual(
            transport.part_color_writes,
            [[{"order": 0, "color": "#4d859e"}, {"order": 1, "color": "#d1822e"}]],
        )

    def test_a_single_occurrence_package_is_the_root_mesh(self):
        product = self.made.artifact_root
        (product / "assembled.step").write_bytes(TETRA_STEP)
        (product / "assembled.step.json").write_bytes(
            canonical_json(assembly_package_document([("owl", [0.3, 0.52, 0.62, 1.0])]))
            + b"\n"
        )
        self._reseal_product()
        transport = FactoryTransport(
            assembly_parts=[
                {"order": 0, "mesh_name": "assembled", "part": "assembled.step", "color": None}
            ]
        )

        receipt = self.writer(transport)(self.context, self.release, self.manifest)

        self.assertEqual(receipt.details["handoff_transport"], "single-mesh")
        self.assertEqual(transport.part_color_writes, [[{"order": 0, "color": "#4c859e"}]])


class HostHandoffFilesTest(unittest.TestCase):
    """The host-rendered cover rides the archive beside the sealed model."""

    writer = FactoryReleaseTest.writer
    _reseal_product = FactoryReleaseTest._reseal_product

    def setUp(self):
        FactoryReleaseTest.setUp(self)

    def test_the_cover_rides_the_handoff_and_is_recorded(self):
        self.context.cover_render = PNG_COVER
        transport = FactoryTransport()
        writer = self.writer(transport)

        draft = writer(self.context, self.release, self.manifest)

        with AssemblyPackageHandoffTest._import_archive(self, transport) as archive:
            self.assertEqual(archive.read(FACTORY_COVER_RENDER_PATH), PNG_COVER)
            self.assertNotIn("conversation.jsonl", archive.namelist())
        self.assertEqual(
            draft.details["cover_render_sha256"], hashlib.sha256(PNG_COVER).hexdigest()
        )

        public = FactoryPublicTransition(self.ledger, writer.session).publish(draft)

        self.assertTrue(public.is_verified_public)
        self.assertNotIn("history_turns", public.details)

    def test_no_cover_means_no_cover_record(self):
        writer = self.writer(FactoryTransport())

        draft = writer(self.context, self.release, self.manifest)

        self.assertNotIn("cover_render_sha256", draft.details)

    def test_a_made_tree_claiming_a_host_path_is_rejected(self):
        product = self.made.artifact_root
        (product / "assembled_review").mkdir()
        (product / FACTORY_COVER_RENDER_PATH).write_bytes(PNG_COVER)
        self._reseal_product()

        with self.assertRaisesRegex(ContractError, "reserved Factory handoff path"):
            self.writer(FactoryTransport())(self.context, self.release, self.manifest)

    def test_a_cover_that_is_not_a_png_is_refused(self):
        self.context.cover_render = b"GIF89a not a png"

        with self.assertRaisesRegex(ContractError, "bounded PNG"):
            self.writer(FactoryTransport())(self.context, self.release, self.manifest)
