"""Credential-isolated Factory transport and explicit publication effects.

This module is the only authenticated Factory boundary. It builds a complete
Make-artifact and Release handoff from exact sealed bytes, excluding only
derived cache directories, records an effect intent before network I/O, and
accepts success only from authenticated readback. Customer-page authorship is
complete before this adapter runs.
"""

from __future__ import annotations

import hashlib
import io
import json
import mimetypes
import re
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import zipfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, Callable, Dict, Mapping, MutableMapping, Optional, Sequence, Tuple

from workshop._validation import require_sha256
from workshop.artifacts import (
    ArtifactEntry,
    ArtifactManifest,
    assert_packable_content,
    build_artifact_manifest,
    build_pack,
    load_artifact_payload,
)
from workshop.errors import (
    AmbiguousEffectError,
    ContractError,
    EffectError,
    ReceiptError,
    StateConflict,
)
from workshop.make.cad.step_color import read_step_part_colors
from workshop.make.kit_tree import NOT_PRINTED_PATH
from workshop.make.assembly_package import (
    ASSEMBLY_PACKAGE_PATH,
    BOUGHT_OCCURRENCE_HEX,
    BOUGHT_OCCURRENCE_PREFIX,
    is_assembly_package,
    read_assembly_package,
)
from workshop.release.native import (
    DIRECT_RELEASE_PRODUCT_SCHEMA_VERSION,
    MAKE_OUTPUT_RELEASE_PRODUCT_SCHEMA_VERSION,
    FACTORY_CONTENT_BODY_MAX,
    FACTORY_CONTENT_BODY_MIN,
    FACTORY_CONTENT_LABEL_MAX,
    FACTORY_CONTENT_STORY_BLOCKS_MAX,
    LEGACY_RELEASE_PRODUCT_SCHEMA_VERSION,
    MAX_NATIVE_RELEASE_MANUAL_BYTES,
    RELEASE_PRODUCT_SCHEMA_VERSION,
    validate_release_product,
)
from workshop.runtime import EffectIntent, EffectLedger, Receipt
from workshop.release.bought_extras import factory_extra_materials, sealed_bought_lines
from workshop.release.local_paths import redact_local_paths


DEFAULT_FACTORY_API = "https://panda-social-api.autonomous.ai/api/v1"
DEFAULT_FACTORY_PAGE_BASE = "https://www.autonomous.ai/toys/product"
DEFAULT_FACTORY_PROJECT_CDN_HOST = "cdn.autonomous.ai"
FACTORY_USER_AGENT = "Mozilla/5.0 (compatible; AutonomousWorkshop/1.0)"
HTTP_TIMEOUT_SECONDS = 120
MAX_RESPONSE_BYTES = 2 * 1024 * 1024
FACTORY_IMPORT_STRING_LIMITS = {
    "title": 300,
    "description": 2_000,
}
FACTORY_USAGE_FIELD = "usage"
FACTORY_USAGE_MAX_BYTES = 1024 * 1024
# POST /designs/{slug}/import rejects these import field names with HTTP 400,
# so the usage sidecar must never be renamed onto one of them.
FACTORY_USAGE_RESERVED_FIELDS = frozenset(
    {"title", "description", "category", "tags", "status", "license"}
)
FACTORY_RELEASE_PAGE_PATH = "workshop-release-page.json"
FACTORY_IMPORT_ROOT_MAPPING = "workshop-import-root-v1"
FACTORY_IMPORT_ROOT_PATH = "000_workshop_import_root.py"
FACTORY_IMPORT_ROOT_CONTENT = (
    b"# Workshop transport boundary, not product source or executable CAD.\n"
    b"# Factory's legacy folder detector looks for the literal def gen_step.\n"
    b"# Keep the complete uploaded tree; original Make sources remain unchanged.\n"
)
MAKE_OUTPUT_PUBLICATION_MODE = "make-output-v1"
FACTORY_RELEASE_LEGACY_MANUAL_PATH = "MANUAL.md"
FACTORY_RELEASE_MANUAL_PATH = FACTORY_RELEASE_LEGACY_MANUAL_PATH
FACTORY_RELEASE_PDF_MANUAL_PATH = "MANUAL.pdf"
# Factory preserves the Release filename inside the imported ZIP, but its
# immutable project CDN normalizes the PDF object name to lowercase. Keep the
# two names explicit: the former is part of Workshop's sealed Release
# contract, while the latter is the authenticated server readback contract.
FACTORY_PROJECT_PDF_MANUAL_FILENAME = "manual.pdf"
FACTORY_RELEASE_MANUAL_PATHS = frozenset(
    (FACTORY_RELEASE_LEGACY_MANUAL_PATH, FACTORY_RELEASE_PDF_MANUAL_PATH)
)
FACTORY_CONTENT_MAPPING = "workshop-release-v3-to-factory-content-v1"
# Factory assigns an omitted import category to its first active category.  The
# current authoritative taxonomy exposes ``toys`` for Toys & Games, so every
# Workshop product declares that stable slug explicitly. If Factory ever
# removes or deactivates it, import rejects before a draft is accepted instead
# of silently classifying a toy under a different first category.
FACTORY_TOY_CATEGORY_SLUG = "toys"
# These host-authored metadata files and legacy CAD/project source types may
# cross without a current Make-artifact declaration. Current handoffs admit
# every Made file only through their exact path/size/hash inventory below.
FACTORY_MODEL_METADATA_PATHS = frozenset(
    (
        "_inventor-artifact.json",
        FACTORY_RELEASE_LEGACY_MANUAL_PATH,
        FACTORY_RELEASE_PDF_MANUAL_PATH,
        "product.json",
        "project.json",
        FACTORY_RELEASE_PAGE_PATH,
        FACTORY_IMPORT_ROOT_PATH,
        "workshop-product-facts.json",
    )
)
FACTORY_MODEL_GEOMETRY_SUFFIXES = frozenset(
    (
        ".step",
        ".stp",
    )
)
FACTORY_MODEL_GENERATOR_SUFFIXES = frozenset((".py",))
FACTORY_MAKE_ARTIFACTS_KIND = "workshop.make-artifacts"
FACTORY_MAKE_EXCLUDED_DIRECTORIES = frozenset(
    ("__cadgen__", "__pycache__")
)
FACTORY_MAKE_CONFLICT_PREFIX = "_workshop/make/"
FACTORY_HANDOFF_RESERVED_PATHS = frozenset(
    (
        "workshop-product-facts.json",
        FACTORY_RELEASE_PAGE_PATH,
        FACTORY_RELEASE_LEGACY_MANUAL_PATH,
        FACTORY_RELEASE_PDF_MANUAL_PATH,
        "project.json",
    )
)
# Only these sealed CAD types carry the per-part surface colours Make
# assigned; a colour is read from the exact sealed bytes, never inferred
# from a mesh, a render, or model prose.
FACTORY_STEP_SUFFIXES = frozenset((".step", ".stp"))
# Factory weighs meshes in preference to STEP whenever a handoff holds even
# one (internal/slicer/tree.go PrintableSources), so none may cross.
FACTORY_MESH_SUFFIXES = frozenset(
    (".stl", ".3mf", ".glb", ".gltf", ".obj", ".ply", ".amf", ".gcode", ".bgcode")
)
# Factory takes at most 20 extra materials, each 0..$10,000 and named in at
# most 120 characters (apis/handlers_import.go).
FACTORY_MAX_EXTRA_MATERIALS = 20
FACTORY_MAX_EXTRA_MATERIAL_CENTS = 1_000_000
FACTORY_MAX_EXTRA_MATERIAL_NAME = 120
FACTORY_MAX_STEP_COLOUR_BYTES = 256 * 1024 * 1024
FACTORY_PART_COLORS_MAPPING = "workshop-sealed-step-colours-to-factory-part-colors-v1"
FACTORY_FORBIDDEN_MEDIA_SUFFIXES = frozenset(
    (
        ".avi", ".avif", ".bmp", ".gif", ".heic", ".jpeg", ".jpg",
        ".m4v", ".mkv", ".mov", ".mp4", ".png", ".svg", ".tif",
        ".tiff", ".webm", ".webp",
    )
)
FACTORY_MADE_FORBIDDEN_PAGE_FIELDS = frozenset(
    ("attachments", "cinematic", "hero", "images", "story_blocks", "use_case")
)
# A listing goes active a few minutes after Factory accepts its publish (2-3
# minutes on 2026-11-03). Reads only: nothing is ever sent again while waiting.
PUBLICATION_SETTLE_POLLS = 20
PUBLICATION_SETTLE_INTERVAL_SECONDS = 15
PROVEN_NO_EFFECT_STATUSES = frozenset(
    (400, 401, 403, 404, 405, 406, 410, 411, 412, 413, 414, 415,
     416, 417, 421, 422, 426, 428, 431, 451)
)
# Factory's import contract additionally guarantees that an infrastructure
# 500 and its edge timeout 524 create no visible design.  Keep this scoped to
# import: the same statuses are not proof of no effect for content or publish.
FACTORY_IMPORT_PROVEN_NO_EFFECT_STATUSES = (
    PROVEN_NO_EFFECT_STATUSES | frozenset((500, 524))
)
_INVENTOR_ID = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
_OCCURRENCE_NAME = re.compile(r"^[a-z0-9][a-z0-9_-]{0,127}$")
_HEX_COLOUR = re.compile(r"^#[0-9a-f]{6}$")
# Host-authored file that rides the Factory handoff beside the sealed model:
# the host-rendered hero the shop's own cover ranking prefers.  It is not a
# Made byte; a Made tree that claims this path is rejected as a reserved path.
FACTORY_COVER_RENDER_PATH = "assembled_review/_assembled.png"
FACTORY_HOST_HANDOFF_PATHS = frozenset((FACTORY_COVER_RENDER_PATH,))
MAX_FACTORY_COVER_RENDER_BYTES = 8 * 1024 * 1024
_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def _canonical_json(value: Any) -> bytes:
    try:
        return json.dumps(
            value,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise ContractError("Factory values must be finite JSON") from exc


def _canonical_sha256(value: Any) -> str:
    return hashlib.sha256(_canonical_json(value)).hexdigest()


def _project_notes(
    product_id: str,
    release_page: Mapping[str, Any],
) -> dict[str, Any]:
    """The project.json Factory receives: identity plus the sealed page's notes.

    Factory's content drafter and its copy auditor read project.json in full
    as design notes.  Every word here is the validated Release page's own
    (summary, what arrives, limitations, and the Design Contract's print
    material and assembly a Spark page seals); the adapter authors nothing.
    ``print_overrides`` carries the contract's infill, which Factory measures,
    prices and prints the design at.
    """

    notes: dict[str, Any] = {
        "id": product_id,
        "name": release_page["title"],
        "summary": release_page["summary"],
    }
    for key in ("what_arrives", "limitations"):
        value = release_page.get(key)
        if (
            isinstance(value, list)
            and value
            and all(isinstance(item, str) and item.strip() for item in value)
        ):
            notes[key] = list(value)
    notes.update(release_page.get("design_notes") or {})
    # Not notes: settings Factory applies to its shop process when it
    # measures, prices and prints the design (today the infill).  Their own
    # key, beside the notes' print_settings sentence, which stays prose.
    overrides = release_page.get("print_overrides")
    if overrides:
        notes["print_overrides"] = dict(overrides)
    return notes


def _manual_path_for_release_product(product: Mapping[str, Any]) -> str:
    schema_version = product.get("schema_version")
    if schema_version == MAKE_OUTPUT_RELEASE_PRODUCT_SCHEMA_VERSION:
        # The metadata carrier, not a fabricated manual, is the readback anchor.
        return FACTORY_RELEASE_PAGE_PATH
    if schema_version == LEGACY_RELEASE_PRODUCT_SCHEMA_VERSION:
        return FACTORY_RELEASE_LEGACY_MANUAL_PATH
    if schema_version in (
        RELEASE_PRODUCT_SCHEMA_VERSION,
        DIRECT_RELEASE_PRODUCT_SCHEMA_VERSION,
    ):
        return FACTORY_RELEASE_PDF_MANUAL_PATH
    raise ContractError("Factory Release product schema has no manual binding")


def _https_url(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value or len(value) > 4096:
        raise ContractError("%s must be an absolute HTTPS URL" % label)
    try:
        parsed = urllib.parse.urlsplit(value)
    except ValueError as exc:
        raise ContractError("%s must be an absolute HTTPS URL" % label) from exc
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or any(ord(character) < 32 or ord(character) == 127 for character in value)
    ):
        raise ContractError("%s must be an absolute HTTPS URL" % label)
    return value


def _factory_product_page_url(slug: Any) -> str:
    if not isinstance(slug, str) or not slug or len(slug) > 300:
        raise ReceiptError("Factory product page requires a canonical slug")
    return _https_url(
        DEFAULT_FACTORY_PAGE_BASE + "/" + urllib.parse.quote(slug, safe=""),
        "Factory product page URL",
    )


def _factory_project_file_url(project_url: Any, path: str) -> str:
    """Derive one immutable public file URL from authenticated Factory readback."""

    if path not in (FACTORY_RELEASE_PDF_MANUAL_PATH, FACTORY_RELEASE_PAGE_PATH,
                    "workshop-product-facts.json", FACTORY_IMPORT_ROOT_PATH):
        raise ContractError("Factory project readback path is unsupported")
    value = _https_url(project_url, "Factory project URL")
    try:
        parsed = urllib.parse.urlsplit(value)
        port = parsed.port
    except ValueError as exc:
        raise ContractError("Factory project URL is malformed") from exc
    decoded_path = urllib.parse.unquote(parsed.path)
    if (
        parsed.hostname.casefold() != DEFAULT_FACTORY_PROJECT_CDN_HOST
        or port is not None
        or parsed.query
        or parsed.fragment
        or not parsed.path.endswith("/")
        or "\\" in decoded_path
        or any(part in (".", "..") for part in decoded_path.split("/"))
    ):
        raise ReceiptError("Factory project URL is outside the pinned immutable CDN")
    return urllib.parse.urlunsplit(
        (
            "https",
            DEFAULT_FACTORY_PROJECT_CDN_HOST,
            parsed.path + (FACTORY_PROJECT_PDF_MANUAL_FILENAME if path == FACTORY_RELEASE_PDF_MANUAL_PATH else path),
            "",
            "",
        )
    )


def _is_factory_handoff_path(
    path: str,
    *,
    primary_kind: str,
    primary_path: Optional[str] = None,
    made_artifact_paths: frozenset[str] = frozenset(),
) -> bool:
    pure = PurePosixPath(path)
    if (
        pure.is_absolute()
        or pure.as_posix() != path
        or "\\" in path
        or any(part in ("", ".", "..") for part in pure.parts)
    ):
        return False
    if path in made_artifact_paths or path in FACTORY_MODEL_METADATA_PATHS or path in FACTORY_HOST_HANDOFF_PATHS:
        return True
    lowered = path.casefold()
    if lowered.endswith(".step.json"):
        return True
    suffix = pure.suffix.casefold()
    return suffix in FACTORY_MODEL_GEOMETRY_SUFFIXES or (
        suffix in FACTORY_MODEL_GENERATOR_SUFFIXES
        and primary_kind == "generator"
        and path == primary_path
    )


def _piece_count_field(piece_count: Any) -> str:
    """Factory's ``piece_count`` form value: the printed pieces a kit's buyer
    assembles (POST /designs/import and /designs/:slug/import)."""

    if type(piece_count) is not int or not 1 <= piece_count <= 100000:
        raise ContractError("Factory piece_count must be a positive whole number")
    return str(piece_count)


def _read_json_file(path: Path, label: str) -> Mapping[str, Any]:
    if path.is_symlink() or not path.is_file():
        raise ContractError("%s must be a sealed regular file" % label)
    try:
        content = path.read_bytes()
    except OSError as exc:
        raise ContractError("%s is unreadable" % label) from exc
    if not content or len(content) > MAX_RESPONSE_BYTES:
        raise ContractError("%s is empty or exceeds the JSON limit" % label)
    try:
        value = json.loads(content.decode("utf-8"))
    except (UnicodeError, ValueError) as exc:
        raise ContractError("%s is malformed" % label) from exc
    if not isinstance(value, Mapping):
        raise ContractError("%s must be a JSON object" % label)
    return dict(value)


def _sealed_primary(context: Any) -> Mapping[str, str]:
    context.made.assert_current()
    root = Path(context.made.artifact_root).resolve(strict=True)
    product = _read_json_file(root / "product.json", "Made product.json")
    if _canonical_sha256(product) != _canonical_sha256(context.made.product):
        raise ContractError("Made product facts do not match sealed product.json")

    # Current native Make projects are bound to the Wish by the host checkpoint,
    # Made contract, and passing Playtest; they do not require the legacy
    # root-level project.json metadata file. Preserve compatibility with older
    # products by validating that file when it is present, without fabricating
    # it for a sealed native artifact.
    project_path = root / "project.json"
    if project_path.exists() or project_path.is_symlink():
        project = _read_json_file(project_path, "Made project.json")
        if project.get("id") != context.wish.product_id:
            raise ContractError("sealed project.json id must equal Wish product_id")

    assembled = root / "assembled.step"
    canonical = root / (context.wish.product_id + ".step")
    for path in (assembled, canonical):
        if path.is_symlink() or path.exists() and not path.is_file():
            raise ContractError("Factory primary STEP must be a sealed regular file")
    if assembled.is_file() and canonical.is_file():
        if assembled.read_bytes() != canonical.read_bytes():
            raise ContractError("root primary STEP files diverge")
    selected = assembled if assembled.is_file() else canonical if canonical.is_file() else None
    if selected is not None:
        content = selected.read_bytes()
        if not content:
            raise ContractError("Factory primary STEP is empty")
        return {
            "kind": "solid",
            "path": selected.name,
            "sha256": hashlib.sha256(content).hexdigest(),
        }

    generators = []
    for path in sorted(root.glob("*.py")):
        if path.is_symlink() or not path.is_file():
            raise ContractError("Factory generator must be a sealed regular file")
        content = path.read_bytes()
        if b"def gen_step" in content:
            generators.append((path, content))
    if len(generators) != 1:
        raise ContractError(
            "Made requires one root primary STEP or one top-level gen_step generator"
        )
    path, content = generators[0]
    return {
        "kind": "generator",
        "path": path.name,
        "sha256": hashlib.sha256(content).hexdigest(),
    }


#: Where the printed-only primary crosses: Factory's one roll-up name, so its
#: flat-folder rule measures exactly this file once and splits it into its
#: solids (internal/slicer/tree.go), and the shop's viewer ranks it first.
FACTORY_PRINTED_PRIMARY_PATH = "assembled.step"
_PRINTED_PRIMARY_FIELDS = frozenset(
    {"path", "sha256", "scene_path", "scene_sha256", "removed", "printed_bodies", "removed_bodies"}
)
# ADR 0104 decision 4: a kit's print layout adds the record it was laid out by.
_KIT_LAYOUT_FIELDS = _PRINTED_PRIMARY_FIELDS | {"layout_path", "layout_sha256"}
# ADR 0104 (2026-11-23): a kit that sealed its printed-only scene ships that
# scene as the root primary the viewer shows and its print layout under
# ``parts/``, the one set Factory's slicer prices (internal/slicer/tree.go).
_KIT_SCENE_FIELDS = _KIT_LAYOUT_FIELDS | {"printed_scene_path", "printed_scene_sha256", "pieces"}
# 2026-11-30: which write of each kit STEP the layout kept (with or without
# pcurves), checked against the sealed bytes at Make acceptance.
_KIT_LAYOUT_EXTRAS = frozenset({"spares", "shared_prints", "step_writes"})
#: Where a kit's print layout crosses beside its printed-only scene. Factory
#: ranks any file stemmed ``assembled`` or ``asm`` as the primary wherever it
#: sits (services/import_extract.go), so the layout is never named so.
FACTORY_KIT_LAYOUT_PATH = "parts/kit-print.step"
_KIT_LAYOUT_FACT_FIELDS = frozenset({"path", "sha256", "source_path", "pieces"})


def _printed_primary(context: Any, manifest: ArtifactManifest) -> Optional[Mapping[str, Any]]:
    """The printed-only primary the host checked at Make acceptance (ADR
    0095, 2026-11-07), bound to the sealed Made bytes, or None for a run
    that sealed none."""

    record = getattr(context, "printed_primary", None)
    if record is None:
        return None
    if not isinstance(record, Mapping):
        raise ContractError("the Make record's printed-only primary is malformed")
    # A kit's accepted layout check may also say it ships no spares (ADR 0104
    # amendment 2026-11-26) and list its shared print codes (ADR 0092
    # amendment 2026-11-26), and which write of each kit STEP it kept
    # (2026-11-30); none changes what crosses to Factory.
    optional = set(record) & _KIT_LAYOUT_EXTRAS if "layout_path" in record else set()
    if set(record) - optional not in (
        _PRINTED_PRIMARY_FIELDS, _KIT_LAYOUT_FIELDS, _KIT_SCENE_FIELDS
    ) or ("spares" in optional and record["spares"] != "none") or (
        "shared_prints" in optional and not (
            isinstance(record["shared_prints"], Mapping)
            and all(isinstance(code, str) and isinstance(parts, list) and parts
                    and all(isinstance(part, str) for part in parts)
                    for code, parts in record["shared_prints"].items())
        )
    ) or ("step_writes" in optional and not (
        isinstance(record["step_writes"], Mapping)
        and all(isinstance(path, str) and isinstance(write, Mapping)
                and write.get("write") in ("no-pcurves", "pcurves")
                for path, write in record["step_writes"].items())
    )):
        raise ContractError("the Make record's printed-only primary is malformed")
    if "printed_scene_path" in record:
        scene_path = record.get("printed_scene_path")
        printed_scene = _manifest_entry(manifest, scene_path) if isinstance(scene_path, str) else None
        if (
            printed_scene is None
            or PurePosixPath(scene_path).suffix.casefold() != ".step"
            or printed_scene.sha256 != require_sha256(
                record.get("printed_scene_sha256"), "kit printed-only scene sha256"
            )
        ):
            raise ContractError("the kit's printed-only scene is not sealed in Made")
        pieces = record.get("pieces")
        if type(pieces) is not int or pieces < 1:
            raise ContractError("the kit's printed piece count is malformed")
    if "layout_path" in record:
        layout = _manifest_entry(manifest, record.get("layout_path"))
        if layout is None or layout.sha256 != record.get("layout_sha256"):
            raise ContractError("the kit print layout's record is not sealed in Made")
    path = record.get("path")
    entry = _manifest_entry(manifest, path) if isinstance(path, str) else None
    if (
        entry is None
        or PurePosixPath(path).suffix.casefold() != ".step"
        or entry.sha256 != require_sha256(record.get("sha256"), "printed-only primary sha256")
    ):
        raise ContractError("the printed-only primary the Make record names is not sealed in Made")
    scene = _manifest_entry(manifest, record.get("scene_path"))
    if scene is None or scene.sha256 != record.get("scene_sha256"):
        raise ContractError("the printed-only primary was checked against another scene than Made seals")
    return record


def _manifest_entry(manifest: ArtifactManifest, path: str):
    return next((entry for entry in manifest.entries if entry.path == path), None)


def _safe_factory_archive_path(path: Any, label: str) -> PurePosixPath:
    if not isinstance(path, str):
        raise ContractError("%s is malformed" % label)
    pure = PurePosixPath(path)
    if (
        not path
        or pure.is_absolute()
        or pure.as_posix() != path
        or "\\" in path
        or any(part in ("", ".", "..") for part in pure.parts)
    ):
        raise ContractError("%s is malformed" % label)
    return pure


def _is_excluded_make_path(path: str) -> bool:
    pure = _safe_factory_archive_path(path, "Factory Make artifact path")
    return bool(
        FACTORY_MAKE_EXCLUDED_DIRECTORIES
        & {part.casefold() for part in pure.parts[:-1]}
    )


def _make_archive_path(
    path: str,
    *,
    conflict_paths: frozenset[str] = FACTORY_HANDOFF_RESERVED_PATHS,
) -> str:
    _safe_factory_archive_path(path, "Factory Make artifact path")
    if path in conflict_paths:
        return FACTORY_MAKE_CONFLICT_PREFIX + path
    return path


def _make_artifact_entries(
    manifest: ArtifactManifest,
    *,
    conflict_paths: frozenset[str] = FACTORY_HANDOFF_RESERVED_PATHS,
    kept_step: Optional[str] = None,
):
    """Select every sealed Make file except cache content and extra STEPs.

    Release publishes one STEP only: the sealed primary assembly that already
    contains every part.  Per-part and duplicate STEP files stay in Made.
    """

    result = []
    archive_paths = set()
    for entry in manifest.entries:
        if _is_excluded_make_path(entry.path):
            continue
        if (
            PurePosixPath(entry.path).suffix.casefold() in FACTORY_STEP_SUFFIXES
            and entry.path != kept_step
        ):
            continue
        archive_path = _make_archive_path(
            entry.path,
            conflict_paths=conflict_paths,
        )
        if archive_path in archive_paths:
            raise ContractError("Made artifact paths collide in the Factory handoff")
        archive_paths.add(archive_path)
        result.append((entry, archive_path))
    return tuple(sorted(result, key=lambda item: item[0].path))


_MAKE_ARTIFACT_FACT_KEYS = frozenset(("source_path", "archive_path", "bytes", "sha256"))


def _declared_make_artifacts(
    facts: Mapping[str, Any],
) -> Mapping[str, Mapping[str, Any]]:
    """Validate the exact Made-file inventory carried by one handoff."""

    declaration = facts.get("make_artifacts")
    if declaration is None:
        return {}
    if not isinstance(declaration, Mapping) or set(declaration) != {
        "schema_version",
        "kind",
        "excluded_directories",
        "files",
    }:
        raise ContractError("Factory Make artifact declaration is malformed")
    if (
        declaration.get("schema_version") != 1
        or declaration.get("kind") != FACTORY_MAKE_ARTIFACTS_KIND
        or declaration.get("excluded_directories")
        != sorted(FACTORY_MAKE_EXCLUDED_DIRECTORIES)
    ):
        raise ContractError("Factory Make artifact declaration is malformed")
    files = declaration.get("files")
    if not isinstance(files, list) or not files:
        raise ContractError("Factory Make artifact declaration is malformed")
    result: Dict[str, Mapping[str, Any]] = {}
    source_paths = []
    for item in files:
        if not isinstance(item, Mapping) or set(item) not in (
            _MAKE_ARTIFACT_FACT_KEYS,
            _MAKE_ARTIFACT_FACT_KEYS | {"source_sha256", "redactions"},
        ):
            raise ContractError("Factory Make artifact declaration is malformed")
        if "redactions" in item and (
            not isinstance(item["redactions"], list)
            or not item["redactions"]
            or not all(isinstance(label, str) and label for label in item["redactions"])
            or PurePosixPath(str(item.get("source_path"))).suffix.casefold()
            in FACTORY_STEP_SUFFIXES
        ):
            raise ContractError("Factory Make artifact declaration is malformed")
        if "source_sha256" in item:
            require_sha256(item["source_sha256"], "Factory Make artifact source sha256")
        source_path = item.get("source_path")
        archive_path = item.get("archive_path")
        byte_count = item.get("bytes")
        if (
            not isinstance(source_path, str)
            or not isinstance(archive_path, str)
            or type(byte_count) is not int
            or byte_count < 0
            or _is_excluded_make_path(source_path)
            or archive_path
            not in (
                source_path,
                FACTORY_MAKE_CONFLICT_PREFIX + source_path,
            )
            or (
                source_path in FACTORY_HANDOFF_RESERVED_PATHS
                and archive_path != FACTORY_MAKE_CONFLICT_PREFIX + source_path
            )
            or archive_path in result
        ):
            raise ContractError("Factory Make artifact declaration is malformed")
        result[archive_path] = {
            "source_path": source_path,
            "bytes": byte_count,
            "sha256": require_sha256(
                item.get("sha256"), "Factory Make artifact sha256"
            ),
        }
        source_paths.append(source_path)
    if source_paths != sorted(source_paths) or len(source_paths) != len(set(source_paths)):
        raise ContractError("Factory Make artifact declaration is not canonical")
    return result


def _read_bound_file(root: Path, manifest: ArtifactManifest, path: str) -> bytes:
    entry = _manifest_entry(manifest, path)
    if entry is None:
        raise ContractError("Factory handoff references an unsealed file: %s" % path)
    source = root.joinpath(*PurePosixPath(path).parts)
    if source.is_symlink() or not source.is_file():
        raise ContractError("Factory handoff source is not a regular file: %s" % path)
    content = source.read_bytes()
    if len(content) != entry.bytes or hashlib.sha256(content).hexdigest() != entry.sha256:
        raise ContractError("Made file changed before Factory handoff: %s" % path)
    return content


def _sealed_part_colors(root: Path, manifest: ArtifactManifest) -> Dict[str, str]:
    """Return the exact surface colour Make sealed for each named part.

    Make keeps a printable part's colour on that part's own STEP and may keep
    the review assembly deliberately unstyled, so every sealed STEP is read and
    the results are merged by part name.  A name two sealed files disagree
    about is dropped: the shop keeps rendering its own colour rather than one
    Workshop cannot prove.
    """

    steps = [
        entry
        for entry in manifest.entries
        if PurePosixPath(entry.path).suffix.casefold() in FACTORY_STEP_SUFFIXES
    ]
    if sum(entry.bytes for entry in steps) > FACTORY_MAX_STEP_COLOUR_BYTES:
        # Reading a pathological CAD tree must not stall the effect boundary.
        return {}

    colours: Dict[str, str] = {}
    conflicting = set()
    for entry in steps:
        try:
            content = _read_bound_file(root, manifest, entry.path)
        except ContractError:
            # A colour is enrichment. An unreadable sealed STEP is reported by
            # the handoff builder itself; it must not fail here first.
            return {}
        for name, colour in read_step_part_colors(content).items():
            if not _OCCURRENCE_NAME.fullmatch(name) or not _HEX_COLOUR.fullmatch(colour.hex):
                continue
            if colours.get(name, colour.hex) != colour.hex:
                conflicting.add(name)
            colours[name] = colour.hex
    for name in conflicting:
        colours.pop(name, None)
    return colours


def _package_part_colors(root: Path, manifest: ArtifactManifest) -> Dict[str, str]:
    """Return occurrence colours from the sealed assembly-package, if any.

    The STEP is the primary colour authority.  When it carries no styled
    part at all, the same sealed bytes Make wrote beside it still name the
    colour per occurrence, so the shop can render the intended colours
    rather than its defaults.
    """

    entry = _manifest_entry(manifest, ASSEMBLY_PACKAGE_PATH)
    if entry is None:
        return {}
    try:
        content = _read_bound_file(root, manifest, ASSEMBLY_PACKAGE_PATH)
    except ContractError:
        return {}
    try:
        document = json.loads(content.decode("utf-8"))
    except (UnicodeError, ValueError):
        return {}
    if not is_assembly_package(document):
        return {}
    try:
        package = read_assembly_package(content)
    except ContractError:
        return {}
    return {
        name: colour
        for name, colour in package.part_colors().items()
        if _OCCURRENCE_NAME.fullmatch(name) and _HEX_COLOUR.fullmatch(colour)
    }


def _host_cover_render(context: Any) -> Optional[bytes]:
    """Return the host-rendered hero PNG bound to this Release."""

    value = getattr(context, "cover_render", None)
    if value is None:
        return None
    if (
        not isinstance(value, bytes)
        or not value.startswith(_PNG_SIGNATURE)
        or len(value) > MAX_FACTORY_COVER_RENDER_BYTES
    ):
        raise ContractError("Factory cover render must be a bounded PNG")
    return value


def _sealed_make_output_cover(
    root: Path, manifest: ArtifactManifest
) -> Tuple[bytes, str]:
    """Return the one canonical Make-owned hero for a Spark handoff.

    Current Make finalizers bind exactly one ``<cad-project>/snap/iso.png``.
    Factory does not discover that nested evidence path as a cover for a
    STEP-only import, so Release aliases the same sealed bytes into its
    reserved transport cover path. This does not render or alter Made.
    """

    candidates = [
        entry
        for entry in manifest.entries
        if PurePosixPath(entry.path).parts[-2:] == ("snap", "iso.png")
    ]
    if len(candidates) != 1:
        raise ContractError(
            "Make-output Factory handoff requires exactly one sealed snap/iso.png"
        )
    entry = candidates[0]
    content = _read_bound_file(root, manifest, entry.path)
    if (
        not content.startswith(_PNG_SIGNATURE)
        or len(content) > MAX_FACTORY_COVER_RENDER_BYTES
    ):
        raise ContractError("Make-output Factory cover must be a bounded PNG")
    return content, entry.path


def _handoff_proof_details(handoff: Mapping[str, Any]) -> Dict[str, Any]:
    """Receipt details that record how the sealed model crossed to Factory."""

    transport = handoff.get("transport")
    if not isinstance(transport, Mapping):
        raise ContractError("Factory handoff transport record is missing")
    details: Dict[str, Any] = {
        "handoff_transport": transport["kind"],
        "occurrence_count": transport["occurrence_count"],
    }
    value = handoff.get("cover_render_sha256")
    if value is not None:
        details["cover_render_sha256"] = require_sha256(
            value, "Factory handoff cover_render_sha256"
        )
    source_path = handoff.get("cover_render_source_path")
    if source_path is not None:
        details["cover_render_source_path"] = _safe_factory_archive_path(
            source_path, "Factory handoff cover render source path"
        ).as_posix()
    return details


def _normalized_hex(value: str) -> str:
    """Fold the hex forms Factory accepts onto the one Workshop writes.

    Factory stores ``#RGB``, ``#RRGGBB`` or ``#RRGGBBAA`` lower-cased. Workshop
    only ever writes opaque ``#rrggbb``, so an equivalent shorthand or a fully
    opaque alpha must read back as the same colour rather than as drift.
    """

    colour = value.strip().casefold()
    if _HEX_COLOUR.fullmatch(colour):
        return colour
    if re.fullmatch(r"#[0-9a-f]{3}", colour):
        return "#" + "".join(channel * 2 for channel in colour[1:])
    if re.fullmatch(r"#[0-9a-f]{6}ff", colour):
        return colour[:7]
    return colour


def _factory_assembly_parts(design: Mapping[str, Any]) -> Tuple[Mapping[str, Any], ...]:
    """Normalize Factory's own view of the meshes its thumbnail renders.

    Factory owns ``order``, ``mesh_name`` and ``part``; Workshop only ever
    supplies ``color``.  An absent list means this design exposes no addressable
    mesh, which is not an error: it simply leaves nothing to recolour.
    """

    parts = design.get("assembly_parts")
    if parts is None:
        return ()
    if not isinstance(parts, list):
        raise ReceiptError("Factory assembly_parts readback is malformed")
    normalized = []
    for part in parts:
        if not isinstance(part, Mapping):
            raise ReceiptError("Factory assembly_parts readback is malformed")
        order = part.get("order")
        if not isinstance(order, int) or isinstance(order, bool) or order < 0:
            raise ReceiptError("Factory assembly part has no exact order")
        mesh_name = part.get("mesh_name")
        filename = part.get("part")
        colour = part.get("color")
        if (
            mesh_name is not None and not isinstance(mesh_name, str)
            or filename is not None and not isinstance(filename, str)
            or colour is not None and not isinstance(colour, str)
        ):
            raise ReceiptError("Factory assembly part is malformed")
        normalized.append(
            {
                "order": order,
                "mesh_name": mesh_name or None,
                "part": filename or None,
                "color": _normalized_hex(colour) if colour else None,
            }
        )
    orders = [part["order"] for part in normalized]
    if len(set(orders)) != len(orders):
        raise ReceiptError("Factory assembly parts do not have unique orders")
    return tuple(sorted(normalized, key=lambda part: part["order"]))


def _part_color_plan(
    observed: Sequence[Mapping[str, Any]], colours: Mapping[str, str]
) -> Optional[Tuple[Tuple[Mapping[str, Any], ...], Tuple[Mapping[str, Any], ...]]]:
    """Return the exact partial write and the merged state it must produce.

    ``None`` means no sealed colour addresses any mesh Factory reports, so no
    request is owed at all.  An empty write with a target means Factory already
    renders the sealed colours.
    """

    if not observed or not colours:
        return None
    resolved: Dict[int, str] = {}
    for part in observed:
        for address in (part["mesh_name"], PurePosixPath(part["part"] or "").stem or None):
            if address is not None and address in colours:
                resolved[part["order"]] = colours[address]
                break
    if not resolved and len(observed) == 1 and len(set(colours.values())) == 1:
        # One rendered mesh and one exact sealed colour: the whole piece is
        # that colour, whatever Factory chose to name the mesh.
        resolved[observed[0]["order"]] = next(iter(colours.values()))
    if not resolved:
        return None
    writes = tuple(
        {"order": part["order"], "color": resolved[part["order"]]}
        for part in observed
        if part["order"] in resolved and part["color"] != resolved[part["order"]]
    )
    target = tuple(
        dict(part, color=resolved.get(part["order"], part["color"]))
        for part in observed
    )
    return writes, target


def _assert_factory_handoff(content: bytes) -> None:
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            names = archive.namelist()
            if len(names) != len(set(names)):
                raise ContractError("Factory model handoff contains duplicate paths")
            if any(name.endswith("/") for name in names):
                raise ContractError("Factory model handoff contains directory entries")
            try:
                facts = json.loads(
                    archive.read("workshop-product-facts.json").decode("utf-8")
                )
            except (KeyError, UnicodeError, ValueError) as exc:
                raise ContractError(
                    "Factory handoff product facts are malformed"
                ) from exc
            primary = facts.get("primary_model") if isinstance(facts, Mapping) else None
            if not isinstance(primary, Mapping):
                raise ContractError("Factory handoff primary model is malformed")
            primary_kind = primary.get("kind")
            primary_path = primary.get("path")
            if (
                primary_kind not in ("solid", "generator")
                or not isinstance(primary_path, str)
                or not _is_factory_handoff_path(
                    primary_path,
                    primary_kind=primary_kind,
                    primary_path=primary_path,
                )
                or len(PurePosixPath(primary_path).parts) != 1
                or (
                    primary_kind == "solid"
                    and PurePosixPath(primary_path).suffix.casefold() != ".step"
                )
                or (
                    primary_kind == "generator"
                    and PurePosixPath(primary_path).suffix.casefold() != ".py"
                )
            ):
                raise ContractError("Factory handoff primary model is malformed")
            primary_sha256 = require_sha256(
                primary.get("sha256"), "Factory handoff primary model sha256"
            )
            try:
                primary_content = archive.read(primary_path)
            except KeyError as exc:
                raise ContractError("Factory handoff primary model is missing") from exc
            if hashlib.sha256(primary_content).hexdigest() != primary_sha256:
                raise ContractError("Factory handoff primary model hash differs")
            make_artifacts = _declared_make_artifacts(facts)
            import_root = facts.get("import_root")
            if import_root is not None:
                if import_root != {
                    "mapping": FACTORY_IMPORT_ROOT_MAPPING,
                    "path": FACTORY_IMPORT_ROOT_PATH,
                    "sha256": hashlib.sha256(FACTORY_IMPORT_ROOT_CONTENT).hexdigest(),
                } or archive.read(FACTORY_IMPORT_ROOT_PATH) != FACTORY_IMPORT_ROOT_CONTENT:
                    raise ContractError("Factory import root marker is not exact")
            for archive_path, binding in make_artifacts.items():
                try:
                    source_content = archive.read(archive_path)
                except KeyError as exc:
                    raise ContractError(
                        "Factory handoff Make artifact is missing: %s" % archive_path
                    ) from exc
                if (
                    len(source_content) != binding["bytes"]
                    or hashlib.sha256(source_content).hexdigest() != binding["sha256"]
                ):
                    raise ContractError(
                        "Factory handoff Make artifact differs: %s" % archive_path
                    )
            try:
                release_page_content = archive.read(FACTORY_RELEASE_PAGE_PATH)
                release_page = validate_release_product(
                    json.loads(release_page_content.decode("utf-8"))
                )
            except (KeyError, UnicodeError, ValueError) as exc:
                raise ContractError(
                    "Factory handoff Release product facts are malformed"
                ) from exc
            canonical_page = _canonical_json(release_page)
            if release_page_content != canonical_page:
                raise ContractError(
                    "Factory handoff Release product facts are not canonical"
                )
            manual_path = _manual_path_for_release_product(release_page)
            manual = facts.get("publication_anchor" if release_page.get("schema_version") == MAKE_OUTPUT_RELEASE_PRODUCT_SCHEMA_VERSION else "manual")
            if (
                not isinstance(manual, Mapping)
                or manual.get("path") != manual_path
            ):
                raise ContractError("Factory handoff manual binding is malformed")
            manual_sha256 = require_sha256(
                manual.get("sha256"), "Factory handoff manual sha256"
            )
            try:
                manual_content = archive.read(manual_path)
            except KeyError as exc:
                raise ContractError(
                    "Factory handoff %s is missing" % manual_path
                ) from exc
            if (
                not manual_content
                or hashlib.sha256(manual_content).hexdigest() != manual_sha256
            ):
                raise ContractError("Factory handoff %s hash differs" % manual_path)
            for name in names:
                if not _is_factory_handoff_path(
                    name,
                    primary_kind=primary_kind,
                    primary_path=primary_path,
                    made_artifact_paths=frozenset(make_artifacts),
                ):
                    raise ContractError(
                        "Factory model handoff contains non-model output: %s" % name
                    )
            # Factory weighs every mesh when there is one, else every STEP
            # it finds (internal/slicer/tree.go). Only the primary may be
            # either, so what it weighs is exactly the primary's solids.
            meshes = sorted(
                name for name in names
                if PurePosixPath(name).suffix.casefold() in FACTORY_MESH_SUFFIXES
            )
            if meshes:
                raise ContractError(
                    "Factory model handoff contains a mesh Factory would weigh instead "
                    "of the primary STEP: %s" % ", ".join(meshes)
                )
            steps = sorted(
                name for name in names
                if PurePosixPath(name).suffix.casefold() in FACTORY_STEP_SUFFIXES
            )
            expected_steps = [primary_path] if primary_kind == "solid" else []
            layout = facts.get("print_layout")
            if layout is not None:
                # ADR 0104 (2026-11-23): a kit's print layout, under parts/.
                if (
                    primary_kind != "solid"
                    or not isinstance(layout, Mapping)
                    or set(layout) != _KIT_LAYOUT_FACT_FIELDS
                    or layout.get("path") != FACTORY_KIT_LAYOUT_PATH
                    or type(layout.get("pieces")) is not int
                    or layout["pieces"] < 1
                ):
                    raise ContractError("Factory handoff kit print layout is malformed")
                try:
                    layout_content = archive.read(FACTORY_KIT_LAYOUT_PATH)
                except KeyError as exc:
                    raise ContractError("Factory handoff kit print layout is missing") from exc
                if hashlib.sha256(layout_content).hexdigest() != require_sha256(
                    layout.get("sha256"), "Factory handoff kit print layout sha256"
                ):
                    raise ContractError("Factory handoff kit print layout hash differs")
                expected_steps = sorted([*expected_steps, FACTORY_KIT_LAYOUT_PATH])
            if steps != expected_steps:
                raise ContractError(
                    "Factory model handoff must carry exactly the primary STEP%s; found %s"
                    % (" and the kit print layout" if layout is not None else "",
                       ", ".join(steps) or "none")
                )
            if "product.json" in names:
                try:
                    product = json.loads(archive.read("product.json").decode("utf-8"))
                except (UnicodeError, ValueError) as exc:
                    raise ContractError("Factory handoff product.json is malformed") from exc
                if not isinstance(product, Mapping):
                    raise ContractError("Factory handoff product.json is malformed")
                forbidden = FACTORY_MADE_FORBIDDEN_PAGE_FIELDS & set(product)
                if forbidden and release_page.get("schema_version") != MAKE_OUTPUT_RELEASE_PRODUCT_SCHEMA_VERSION:
                    raise ContractError(
                        "Factory handoff Made product.json contains Release page fields: %s"
                        % sorted(forbidden)
                    )
    except ContractError:
        raise
    except (OSError, ValueError, zipfile.BadZipFile) as exc:
        raise ContractError("Factory model handoff is not a readable ZIP") from exc


_STEP_PRODUCT_NAME = re.compile(rb"\bPRODUCT\s*\(\s*'((?:[^']|'')*)'")
_STEP_MAGENTA = re.compile(rb"PRE_DEFINED_COLOUR\s*\(\s*'magenta'\s*\)", re.IGNORECASE)


def _assert_printed_bodies_only(
    content: bytes, root: Path, manifest: ArtifactManifest, *, scene: bool = True
) -> None:
    """Refuse a primary STEP that still carries a body nobody prints.

    Factory splits the one STEP that crosses into its solids and bills every
    one as filament (internal/slicer/fetch.go splitSolids), so a Bought Part
    body in it is an overcharge. Make marks those bodies ``bought_<part>`` and
    magenta (ADR 0095) and a kit lists them in ``measure/not-printed.json``.
    The sealed bytes are what crosses, so nothing is removed here.
    """

    names = sorted(
        {
            match.group(1).replace(b"''", b"'").decode("utf-8", "replace")
            for match in _STEP_PRODUCT_NAME.finditer(content)
        }
    )
    found = {name for name in names if name.startswith(BOUGHT_OCCURRENCE_PREFIX)}
    found.update(
        name
        for name, colour in read_step_part_colors(content).items()
        if colour.hex == BOUGHT_OCCURRENCE_HEX
    )
    # Open CASCADE writes pure magenta as a named colour, which the RGB
    # reader above never sees. No stocked filament is magenta.
    if _STEP_MAGENTA.search(content):
        found.add("a body coloured not-printed magenta")
    # A kit lists its Bought Part bodies under ``bodies`` (ADR 0092 Q29);
    # they are in the scene, so they count only when the scene crosses. A
    # printed-only primary (ADR 0095, ADR 0104) holds none by its host check,
    # and the name and colour scans above still read its bytes.
    for entry in manifest.entries if scene else ():
        if PurePosixPath(entry.path).name != PurePosixPath(NOT_PRINTED_PATH).name:
            continue
        report = _read_json_file(root / entry.path, "Made %s" % entry.path)
        bodies = report.get("bodies", report.get("not_printed"))
        if isinstance(bodies, list) and bodies:
            found.update(
                str(item.get("body")) if isinstance(item, Mapping) else str(item)
                for item in bodies
            )
    if found:
        raise ContractError(
            "Factory would bill these bodies of the primary STEP as filament, but they are "
            "not printed: %s. Release publishes the sealed bytes unchanged, so Make must "
            "seal a primary that holds printed bodies only" % ", ".join(sorted(found))
        )


def _sealed_bought_lines(context: Any) -> Optional[list]:
    """The Bought Parts a Workshop Wish sealed, or None for a context whose
    Wish seals none (a direct publication, or a run that bills none)."""

    wish_context = getattr(getattr(context, "wish", None), "context", None)
    if not isinstance(wish_context, Mapping):
        return None
    return sealed_bought_lines(
        wish_context.get("design_contract"), wish_context.get("kit_catalogue")
    )


def _same_extras(requested: Any, observed: Any) -> bool:
    """Whether Factory's design carries exactly the extras requested."""

    def normal(value: Any):
        if not isinstance(value, (list, tuple)):
            return None
        items = []
        for item in value:
            if (
                not isinstance(item, Mapping)
                or not isinstance(item.get("name"), str)
                or type(item.get("price_cents")) is not int
            ):
                return None
            items.append((item["name"], item["price_cents"]))
        return sorted(items)

    want = normal(requested)
    return want is not None and want == normal(observed)


def release_extra_materials(context: Any) -> list:
    """The ``extra_materials`` a Release of ``context`` bills.

    ADR 0095 (2026-11-07): a Workshop run bills every Bought Part its Wish
    sealed; a direct publication bills what its Made records. A Listing
    Update of a sealed run bills exactly what that run's own Release would.
    """

    bought_lines = _sealed_bought_lines(context)
    if bought_lines is not None:
        return _extra_materials(
            {"bought_hardware": factory_extra_materials(bought_lines)}
        ) if bought_lines else []
    return _extra_materials(context.made.product)


def _extra_materials(product: Mapping[str, Any]) -> list:
    """The bought hardware Made records, as Factory ``extra_materials``.

    One line per bought part, priced at its recorded unit price times its
    count; Factory has no quantity field. A malformed or unpriced record
    refuses rather than publishing a listing that leaves the cost out.
    """

    hardware = product.get("bought_hardware")
    if hardware is None:
        return []
    if not isinstance(hardware, list) or not hardware:
        raise ContractError("Made bought_hardware must be a non-empty list")
    if len(hardware) > FACTORY_MAX_EXTRA_MATERIALS:
        raise ContractError(
            "Factory takes at most %d extra materials; Made records %d bought parts"
            % (FACTORY_MAX_EXTRA_MATERIALS, len(hardware))
        )
    result = []
    for item in hardware:
        if not isinstance(item, Mapping):
            raise ContractError("Made bought_hardware entries must be objects")
        name, count, unit = item.get("name"), item.get("count"), item.get("unit_price_cents")
        if (
            not isinstance(name, str) or not name.strip()
            or isinstance(count, bool) or not isinstance(count, int) or count < 1
        ):
            raise ContractError("Made bought_hardware entry %r is malformed" % (item.get("part"),))
        if isinstance(unit, bool) or not isinstance(unit, int) or unit < 1:
            raise ContractError(
                "bought part %s has no unit price; Release will not publish its cost as zero"
                % name
            )
        label = name if count == 1 else "%s (x%d)" % (name, count)
        if len(label) > FACTORY_MAX_EXTRA_MATERIAL_NAME:
            raise ContractError("extra material name exceeds %d characters: %s"
                                % (FACTORY_MAX_EXTRA_MATERIAL_NAME, label))
        if unit * count > FACTORY_MAX_EXTRA_MATERIAL_CENTS:
            raise ContractError("extra material %s exceeds Factory's price limit" % label)
        result.append({"name": label, "price_cents": unit * count})
    return result


def _public_make_artifacts(
    root: Path,
    manifest: ArtifactManifest,
    make_artifacts: Sequence[Tuple[ArtifactEntry, str]],
    *,
    run_root: Optional[Path],
) -> Dict[str, Tuple[bytes, Tuple[str, ...]]]:
    """The Make files whose public bytes differ from their sealed bytes."""

    if run_root is not None and not Path(run_root).is_dir():
        run_root = None
    result: Dict[str, Tuple[bytes, Tuple[str, ...]]] = {}
    for entry, _archive_path in make_artifacts:
        if PurePosixPath(entry.path).suffix.casefold() in FACTORY_STEP_SUFFIXES:
            continue
        content = _read_bound_file(root, manifest, entry.path)
        public, redactions = redact_local_paths(content, run_root=run_root)
        if public != content:
            result[entry.path] = (public, redactions)
    return result


def _make_artifact_fact(
    entry: ArtifactEntry,
    archive_path: str,
    redacted: Optional[Tuple[bytes, Tuple[str, ...]]],
) -> Dict[str, Any]:
    """One Make file as it crosses: its archive bytes, and its sealed hash
    beside them when Release's path redaction changed it."""

    if redacted is None:
        return {
            "source_path": entry.path,
            "archive_path": archive_path,
            "bytes": entry.bytes,
            "sha256": entry.sha256,
        }
    public, redactions = redacted
    return {
        "source_path": entry.path,
        "archive_path": archive_path,
        "bytes": len(public),
        "sha256": hashlib.sha256(public).hexdigest(),
        "source_sha256": entry.sha256,
        "redactions": list(redactions),
    }


def _build_model_handoff(
    context: Any,
    destination: Path,
    facts: Mapping[str, Any],
    release_page_content: bytes,
    manual_content: bytes,
    *,
    preserve_import_root: bool = False,
) -> Mapping[str, Any]:
    """Create the exact model-and-page ZIP that crosses Factory's boundary."""

    context.made.assert_current()
    root = Path(context.made.artifact_root).resolve(strict=True)
    manifest = context.made.artifact_manifest
    if not isinstance(manifest, ArtifactManifest):
        raise ContractError("Factory handoff requires a sealed Made manifest")
    current = build_artifact_manifest(root, created_at=manifest.created_at)
    if current.to_dict() != manifest.to_dict():
        raise ContractError("Made bytes changed before Factory handoff")
    sealed_primary = _sealed_primary(context)
    primary_source = sealed_primary["path"]
    primary_sha256 = require_sha256(
        sealed_primary["sha256"], "Factory primary model sha256"
    )
    primary_entry = _manifest_entry(manifest, primary_source)
    if primary_entry is None or primary_entry.sha256 != primary_sha256:
        raise ContractError("Factory primary model is not sealed")
    # ADR 0095 (2026-11-07): a run that draws its Bought Parts ships its
    # printed-only primary in place of the review scene, under the scene's
    # root name, and no other STEP; the scene stays in Made.
    printed = _printed_primary(context, manifest) if sealed_primary["kind"] == "solid" else None
    printed_content = None
    layout_content = None
    if printed is not None and "printed_scene_path" in printed:
        # ADR 0104 (2026-11-23): the printed-only scene is the primary the
        # viewer shows; the layout crosses under parts/, where Factory prices.
        primary_source = printed["printed_scene_path"]
        primary_sha256 = printed["printed_scene_sha256"]
        printed_content = _read_bound_file(root, manifest, primary_source)
        layout_content = _read_bound_file(root, manifest, printed["path"])
        _assert_printed_bodies_only(layout_content, root, manifest, scene=False)
    elif printed is not None:
        primary_source = printed["path"]
        primary_sha256 = printed["sha256"]
        printed_content = _read_bound_file(root, manifest, primary_source)
    if sealed_primary["kind"] == "solid":
        _assert_printed_bodies_only(
            printed_content if printed_content is not None
            else _read_bound_file(root, manifest, primary_source),
            root, manifest, scene=printed is None,
        )

    # Keep assembled.step at the root when Make provides it. Factory's importer
    # ranks that conventional name above all part solids for the product viewer.
    # Release publishes only this primary assembly STEP, which already holds
    # every part; per-part production STEPs never cross, so it is one mesh.
    transport_primary = FACTORY_PRINTED_PRIMARY_PATH if printed is not None else primary_source
    make_output = facts.get("release", {}).get("schema_version") == MAKE_OUTPUT_RELEASE_PRODUCT_SCHEMA_VERSION
    conflict_paths = set(FACTORY_HANDOFF_RESERVED_PATHS)
    if preserve_import_root:
        conflict_paths.add(FACTORY_IMPORT_ROOT_PATH)
        # Factory walks directories lexically before it chooses a source root.
        # A rare earlier-sorting Make directory must not beat our root marker.
        # Preserve its exact files under the already-declared conflict mapping.
        conflict_paths.update(
            entry.path for entry in manifest.entries
            if len(PurePosixPath(entry.path).parts) > 1
            and PurePosixPath(entry.path).parts[0] <= FACTORY_IMPORT_ROOT_PATH
        )
    conflict_paths.update(
        entry.path
        for entry in manifest.entries
        if entry.path.casefold().endswith(".step.json")
    )
    make_artifacts = _make_artifact_entries(
        manifest,
        conflict_paths=frozenset(conflict_paths),
        kept_step=primary_source if sealed_primary["kind"] == "solid" and printed is None else None,
    )

    # Release's publication hygiene (the same redaction its public archive
    # applies): Make's round records and logs name the run workspace and the
    # builder's home directory, and none of that may leave the machine. A
    # STEP is never rewritten; its bytes are the sealed geometry.
    public_artifacts = _public_make_artifacts(
        root, manifest, make_artifacts, run_root=getattr(context, "workspace", None)
    )

    primary_model = {
        "kind": sealed_primary["kind"],
        "path": transport_primary,
        "sha256": primary_sha256,
    }
    transport_facts = dict(facts)
    if preserve_import_root:
        transport_facts["import_root"] = {
            "mapping": FACTORY_IMPORT_ROOT_MAPPING,
            "path": FACTORY_IMPORT_ROOT_PATH,
            "sha256": hashlib.sha256(FACTORY_IMPORT_ROOT_CONTENT).hexdigest(),
        }
    transport_facts["primary_model"] = primary_model
    if printed is not None:
        transport_facts["printed_primary"] = {
            "source_path": printed["path"],
            "scene_path": printed["scene_path"],
            "scene_sha256": printed["scene_sha256"],
            "removed": list(printed["removed"]),
        }
    if layout_content is not None:
        transport_facts["printed_primary"]["source_path"] = printed["printed_scene_path"]
        transport_facts["print_layout"] = {
            "path": FACTORY_KIT_LAYOUT_PATH,
            "sha256": printed["sha256"],
            "source_path": printed["path"],
            "pieces": printed["pieces"],
        }
    if make_artifacts:
        transport_facts["make_artifacts"] = {
            "schema_version": 1,
            "kind": FACTORY_MAKE_ARTIFACTS_KIND,
            "excluded_directories": sorted(FACTORY_MAKE_EXCLUDED_DIRECTORIES),
            "files": [
                _make_artifact_fact(entry, archive_path, public_artifacts.get(entry.path))
                for entry, archive_path in make_artifacts
            ],
        }
    facts_payload = _canonical_json(transport_facts) + b"\n"
    assert_packable_content("workshop-product-facts.json", facts_payload)
    if not isinstance(release_page_content, bytes) or not release_page_content:
        raise ContractError("Factory handoff requires sealed Release page bytes")
    try:
        release_page = json.loads(release_page_content.decode("utf-8"))
    except (UnicodeError, ValueError) as exc:
        raise ContractError("Factory handoff Release page bytes are malformed") from exc
    if _canonical_json(validate_release_product(release_page)) != release_page_content:
        raise ContractError("Factory handoff Release page bytes are not canonical")
    assert_packable_content(FACTORY_RELEASE_PAGE_PATH, release_page_content)
    manual_path = _manual_path_for_release_product(release_page)
    if not isinstance(manual_content, bytes) or not manual_content:
        raise ContractError("Factory handoff requires sealed %s bytes" % manual_path)
    manual_sha256 = hashlib.sha256(manual_content).hexdigest()
    manual_binding = facts.get("publication_anchor" if make_output else "manual")
    if (
        not isinstance(manual_binding, Mapping)
        or manual_binding.get("path") != manual_path
        or manual_binding.get("sha256") != manual_sha256
    ):
        raise ContractError("Factory handoff manual facts are not exact")
    # project.json is the one file the shop's content drafter and its
    # claims auditor read in full as "design notes" (besides the file
    # listing).  A bare {id, name} left an imported product with no source
    # text behind any use claim, so every draft failed the copy gate (Ouray
    # No. 100, 2026-09-05).  Carry the sealed page's own words — nothing is
    # authored here.
    project_payload = _canonical_json(
        _project_notes(context.wish.product_id, release_page)
    ) + b"\n"
    assert_packable_content("project.json", project_payload)
    if manual_path == FACTORY_RELEASE_LEGACY_MANUAL_PATH:
        try:
            manual_content.decode("utf-8")
        except UnicodeError as exc:
            raise ContractError("Factory handoff MANUAL.md must be UTF-8") from exc
    assert_packable_content(manual_path, manual_content)

    with tempfile.TemporaryDirectory(prefix="workshop-factory-handoff-") as temporary:
        staging = Path(temporary)
        for entry, archive_path in make_artifacts:
            redacted = public_artifacts.get(entry.path)
            content = (
                redacted[0] if redacted is not None
                else _read_bound_file(root, manifest, entry.path)
            )
            relative = PurePosixPath(archive_path)
            target = staging.joinpath(*relative.parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(content)
            target.chmod(0o755 if entry.executable else 0o644)
        if printed_content is not None:
            target = staging / FACTORY_PRINTED_PRIMARY_PATH
            if target.exists():
                raise ContractError("Made contains another file at the printed-only primary's path")
            target.write_bytes(printed_content)
            target.chmod(0o644)
        if layout_content is not None:
            target = staging.joinpath(*PurePosixPath(FACTORY_KIT_LAYOUT_PATH).parts)
            if target.exists():
                raise ContractError("Made contains another file at the kit print layout's path")
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(layout_content)
            target.chmod(0o644)
        if any(
            staging.joinpath(*PurePosixPath(path).parts).exists()
            for path in FACTORY_HOST_HANDOFF_PATHS
        ):
            raise ContractError("Made contains a reserved Factory handoff path")
        cover_render_source_path = None
        if make_output:
            cover_render, cover_render_source_path = _sealed_make_output_cover(
                root, manifest
            )
        else:
            cover_render = _host_cover_render(context)
        if cover_render is not None:
            assert_packable_content(FACTORY_COVER_RENDER_PATH, cover_render)
            target = staging.joinpath(*PurePosixPath(FACTORY_COVER_RENDER_PATH).parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(cover_render)
            target.chmod(0o644)
        if any((staging / path).exists() for path in FACTORY_HANDOFF_RESERVED_PATHS):
            raise ContractError("Made contains a reserved Factory handoff path")
        (staging / "workshop-product-facts.json").write_bytes(facts_payload)
        (staging / FACTORY_RELEASE_PAGE_PATH).write_bytes(release_page_content)
        (staging / manual_path).write_bytes(manual_content)
        (staging / "project.json").write_bytes(project_payload)
        if preserve_import_root:
            (staging / FACTORY_IMPORT_ROOT_PATH).write_bytes(FACTORY_IMPORT_ROOT_CONTENT)
        result = dict(build_pack(staging, destination, compression="auto"))
    content, pack_sha256, handoff_artifact_sha256 = load_artifact_payload(destination)
    if (
        result.get("pack_sha256") != pack_sha256
        or result.get("artifact_sha256") != handoff_artifact_sha256
    ):
        raise ContractError("Factory handoff Pack changed after construction")
    _assert_factory_handoff(content)
    result.update(
        {
            "content": content,
            "primary_model": primary_model,
            "product_facts_sha256": hashlib.sha256(facts_payload).hexdigest(),
            "product_page_sha256": hashlib.sha256(
                release_page_content
            ).hexdigest(),
            "manual_path": manual_path,
            "manual_sha256": manual_sha256,
            "transport": {
                "kind": "single-mesh",
                "occurrence_count": 1,
            },
            "cover_render_sha256": (
                hashlib.sha256(cover_render).hexdigest()
                if cover_render is not None
                else None
            ),
            "cover_render_source_path": cover_render_source_path,
            "piece_count": printed["pieces"] if layout_content is not None else None,
        }
    )
    return result


@dataclass(frozen=True)
class HttpResponse:
    status: int
    headers: Mapping[str, str]
    body: bytes

    def __post_init__(self) -> None:
        if type(self.status) is not int or not 100 <= self.status <= 599:
            raise ContractError("HTTP response status must be from 100 to 599")
        if not isinstance(self.headers, Mapping) or not isinstance(self.body, bytes):
            raise ContractError("HTTP response headers/body are malformed")
        if len(self.body) > MAX_RESPONSE_BYTES:
            raise EffectError("Factory response exceeds the 2 MB safety limit")


Transport = Callable[
    [str, str, Mapping[str, str], Optional[bytes], int], HttpResponse
]


@dataclass(frozen=True)
class FactoryProjectFileResponse:
    """Bounded response for one immutable public Factory project file."""

    status: int
    headers: Mapping[str, str]
    body: bytes

    def __post_init__(self) -> None:
        if type(self.status) is not int or not 100 <= self.status <= 599:
            raise ContractError(
                "Factory project response status must be from 100 to 599"
            )
        if not isinstance(self.headers, Mapping) or not isinstance(self.body, bytes):
            raise ContractError("Factory project response headers/body are malformed")
        if len(self.body) > MAX_NATIVE_RELEASE_MANUAL_BYTES:
            raise EffectError("Factory project file exceeds the Release manual limit")


ProjectFileTransport = Callable[
    [str, str, Mapping[str, str], Optional[bytes], int], FactoryProjectFileResponse
]


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[no-untyped-def]
        return None


def urllib_transport(
    method: str,
    url: str,
    headers: Mapping[str, str],
    body: Optional[bytes],
    timeout: int,
) -> HttpResponse:
    request = urllib.request.Request(url, method=method, data=body)
    for name, value in headers.items():
        request.add_header(name, value)
    try:
        opener = urllib.request.build_opener(_NoRedirectHandler())
        with opener.open(request, timeout=timeout) as response:
            content = response.read(MAX_RESPONSE_BYTES + 1)
            if len(content) > MAX_RESPONSE_BYTES:
                raise EffectError("Factory response exceeds the 2 MB safety limit")
            return HttpResponse(response.status, dict(response.headers), content)
    except urllib.error.HTTPError as exc:
        content = exc.read(MAX_RESPONSE_BYTES + 1)
        if len(content) > MAX_RESPONSE_BYTES:
            raise EffectError("Factory error response exceeds the limit")
        return HttpResponse(exc.code, dict(exc.headers or {}), content)


def urllib_project_file_transport(
    method: str,
    url: str,
    headers: Mapping[str, str],
    body: Optional[bytes],
    timeout: int,
) -> FactoryProjectFileResponse:
    """Read one public immutable project file without following redirects."""

    if method != "GET" or body is not None:
        raise ContractError("Factory project-file transport is read-only")
    request = urllib.request.Request(url, method=method)
    for name, value in headers.items():
        request.add_header(name, value)
    try:
        opener = urllib.request.build_opener(_NoRedirectHandler())
        with opener.open(request, timeout=timeout) as response:
            content = response.read(MAX_NATIVE_RELEASE_MANUAL_BYTES + 1)
            if len(content) > MAX_NATIVE_RELEASE_MANUAL_BYTES:
                raise EffectError("Factory project file exceeds the Release manual limit")
            return FactoryProjectFileResponse(
                response.status, dict(response.headers), content
            )
    except urllib.error.HTTPError as exc:
        content = exc.read(MAX_NATIVE_RELEASE_MANUAL_BYTES + 1)
        if len(content) > MAX_NATIVE_RELEASE_MANUAL_BYTES:
            raise EffectError("Factory project error response exceeds the limit")
        return FactoryProjectFileResponse(
            exc.code, dict(exc.headers or {}), content
        )


def _json_body(response: HttpResponse, label: str = "Factory response") -> Mapping[str, Any]:
    def reject_duplicates(pairs):  # type: ignore[no-untyped-def]
        value = {}
        for key, item in pairs:
            if key in value:
                raise ValueError("duplicate key")
            value[key] = item
        return value

    try:
        value = json.loads(
            response.body.decode("utf-8"), object_pairs_hook=reject_duplicates
        )
    except (UnicodeError, ValueError) as exc:
        raise EffectError("%s is not valid JSON" % label) from exc
    if not isinstance(value, Mapping):
        raise EffectError("%s must be a JSON object" % label)
    return dict(value)


def _api_origin(value: str) -> str:
    try:
        parsed = urllib.parse.urlsplit(value)
        port = parsed.port
    except (TypeError, ValueError) as exc:
        raise ContractError("Factory API base is malformed") from exc
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
    ):
        raise ContractError("Factory API base must be a credential-free HTTPS path")
    return "https://%s%s" % (
        parsed.hostname.casefold(),
        ":%d" % port if port else "",
    )


def _safe_filename(filename: str) -> str:
    if (
        not isinstance(filename, str)
        or not filename
        or len(filename) > 255
        or PurePosixPath(filename).name != filename
        or any(ord(character) < 32 or ord(character) == 127 for character in filename)
    ):
        raise ContractError("Factory upload filename must be one safe basename")
    assert_packable_content(filename, b"")
    return filename


def _multipart(
    fields: Sequence[Tuple[str, str]],
    files: Sequence[Tuple[str, str, str, bytes]],
) -> Tuple[bytes, str]:
    boundary = "autonomous-workshop-%s" % uuid.uuid4().hex
    buffer = io.BytesIO()
    marker = ("--%s\r\n" % boundary).encode("ascii")
    for name, value in fields:
        buffer.write(marker)
        buffer.write(
            ('Content-Disposition: form-data; name="%s"\r\n\r\n' % name).encode("utf-8")
        )
        buffer.write(value.encode("utf-8"))
        buffer.write(b"\r\n")
    for name, filename, content_type, content in files:
        buffer.write(marker)
        safe_name = re.sub(r"[^A-Za-z0-9_.-]", "_", filename)
        buffer.write(
            (
                'Content-Disposition: form-data; name="%s"; filename="%s"\r\n'
                % (name, safe_name)
            ).encode("utf-8")
        )
        buffer.write(("Content-Type: %s\r\n\r\n" % content_type).encode("ascii"))
        buffer.write(content)
        buffer.write(b"\r\n")
    buffer.write(("--%s--\r\n" % boundary).encode("ascii"))
    return buffer.getvalue(), "multipart/form-data; boundary=%s" % boundary


def _usage_field(value: Any) -> Optional[Tuple[str, str]]:
    """Carry the product token budget beside the sealed ZIP, never inside it.

    The document rides the import multipart only. It is deliberately absent
    from the effect request that mints an intent identity: lifetime usage
    grows between resumes, so hashing it would mint a fresh intent for every
    retry and defeat the ledger that keeps one publication from happening
    twice. The handoff bytes, their allowlist and product_facts_sha256 are
    untouched, so _assert_factory_handoff still sees the exact sealed tree.
    """

    if value is None:
        return None
    if not isinstance(value, Mapping) or value.get("unit") != "tokens":
        raise ContractError("Factory usage document must be a token budget")
    if value.get("usage_status") not in ("observed", "unavailable"):
        raise ContractError("Factory usage status is unsupported")
    # "unavailable" still ships with its status intact; usage that cannot be
    # attributed is never reported as zero.
    used = value.get("used_tokens")
    if type(used) is not int or not 0 <= used <= 10**18:
        raise ContractError("Factory usage total is malformed")
    encoded = _canonical_json(_plain_usage(value))
    if len(encoded) > FACTORY_USAGE_MAX_BYTES:
        raise ContractError("Factory usage document is too large")
    return (FACTORY_USAGE_FIELD, encoded.decode("utf-8"))


def _plain_usage(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(key): _plain_usage(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [_plain_usage(item) for item in value]
    return value


def _reportable_usage(value: Any) -> Any:
    """Degrade a usage document Factory cannot take, never fail the release.

    A direct FactoryClient caller still gets the contract error, because a
    malformed document there is a programming fault.  A publication is
    different: this is statistics riding an import that has already been
    sealed and ledgered, so an oversized or unusable document is reported as
    its totals alone, and dropped entirely when even those will not go.
    """

    for candidate in (value, _usage_totals(value)):
        try:
            if _usage_field(candidate) is not None:
                return candidate
        except ContractError:
            continue
    return None


def _usage_totals(value: Any) -> Any:
    """The budget without the per-thread observation it carries for detail."""

    if not isinstance(value, Mapping):
        return None
    totals = {
        str(key): item
        for key, item in value.items()
        if key not in ("observation", "previous_budget")
    }
    totals["observation"] = None
    totals["previous_budget"] = None
    return totals


def _normalize_import(metadata: Mapping[str, Any]) -> Mapping[str, Any]:
    if not isinstance(metadata, Mapping):
        raise ContractError("Factory import metadata must be an object")
    allowed = {"status", "title", "description", "category", "tags"}
    if set(metadata) - allowed:
        raise ContractError("Factory import metadata contains unknown fields")
    normalized: Dict[str, Any] = {"status": metadata.get("status", "draft")}
    if normalized["status"] != "draft":
        raise ContractError("Factory model import must create a private draft")
    for name, maximum in FACTORY_IMPORT_STRING_LIMITS.items():
        value = metadata.get(name)
        if (
            not isinstance(value, str)
            or not value
            or value != value.strip()
            or len(value) > maximum
        ):
            raise ContractError("Factory import %s is malformed" % name)
        normalized[name] = value
    category = metadata.get("category")
    if category is not None:
        if (
            not isinstance(category, str)
            or not category
            or category != category.strip()
            or len(category) > 100
        ):
            raise ContractError("Factory import category is malformed")
        normalized["category"] = category
    tags = metadata.get("tags")
    if (
        not isinstance(tags, list)
        or len(tags) > 10
        or any(
            not isinstance(tag, str)
            or not tag
            or tag != tag.strip()
            or len(tag) > 40
            for tag in tags
        )
        or len(tags) != len({tag.casefold() for tag in tags})
    ):
        raise ContractError("Factory tags must be unique bounded strings")
    normalized["tags"] = list(tags)
    return normalized


class FactoryClient:
    """Bounded same-origin client using a session-managed bearer transport."""

    def __init__(
        self,
        transport: Transport,
        *,
        api_base: str = DEFAULT_FACTORY_API,
        timeout_seconds: int = HTTP_TIMEOUT_SECONDS,
    ) -> None:
        if not callable(transport):
            raise ContractError("Factory client transport must be callable")
        if _api_origin(api_base) != _api_origin(DEFAULT_FACTORY_API):
            raise ContractError("Factory client API origin is not pinned")
        expected_path = urllib.parse.urlsplit(DEFAULT_FACTORY_API).path.rstrip("/")
        if urllib.parse.urlsplit(api_base).path.rstrip("/") != expected_path:
            raise ContractError("Factory client API path is not pinned")
        if type(timeout_seconds) is not int or timeout_seconds <= 0:
            raise ContractError("Factory timeout must be a positive integer")
        self.api_base = api_base.rstrip("/")
        self.transport = transport
        self.timeout_seconds = timeout_seconds

    def _request(
        self,
        method: str,
        path: str,
        *,
        body: Optional[bytes] = None,
        content_type: Optional[str] = None,
        idempotency_key: Optional[str] = None,
    ) -> HttpResponse:
        headers = {"Accept": "application/json", "User-Agent": FACTORY_USER_AGENT}
        if content_type is not None:
            headers["Content-Type"] = content_type
        if idempotency_key is not None:
            if not isinstance(idempotency_key, str) or not idempotency_key:
                raise ContractError("Factory idempotency key is malformed")
            headers["Idempotency-Key"] = idempotency_key
        return self.transport(
            method,
            self.api_base + path,
            headers,
            body,
            self.timeout_seconds,
        )

    def import_model(
        self,
        *,
        filename: str,
        content: bytes,
        metadata: Mapping[str, Any],
        idempotency_key: str,
        usage: Any = None,
        extra_materials: Sequence[Mapping[str, Any]] = (),
        piece_count: Optional[int] = None,
    ) -> HttpResponse:
        filename = _safe_filename(filename)
        if not isinstance(content, bytes) or not content:
            raise ContractError("Factory model ZIP must be non-empty bytes")
        _assert_factory_handoff(content)
        normalized = _normalize_import(metadata)
        fields = [("status", "draft")]
        for name in ("title", "description", "category"):
            if name in normalized:
                fields.append((name, normalized[name]))
        for tag in normalized["tags"] or ("",):
            fields.append(("tags", tag))
        if extra_materials:
            fields.append((
                "extra_materials",
                json.dumps(
                    [{"name": item["name"], "price_cents": item["price_cents"]}
                     for item in extra_materials],
                    sort_keys=True, separators=(",", ":"),
                ),
            ))
        if piece_count is not None:
            fields.append(("piece_count", _piece_count_field(piece_count)))
        usage_field = _usage_field(usage)
        if usage_field is not None:
            fields.append(usage_field)
        content_type = mimetypes.guess_type(filename)[0] or "application/zip"
        body, multipart_type = _multipart(
            fields, (("file", filename, content_type, content),)
        )
        return self._request(
            "POST",
            "/designs/import",
            body=body,
            content_type=multipart_type,
            idempotency_key=idempotency_key,
        )

    def get_design(self, slug: str) -> HttpResponse:
        if not isinstance(slug, str) or not slug:
            raise ContractError("Factory design slug is required")
        return self._request(
            "GET", "/designs/%s" % urllib.parse.quote(slug, safe="")
        )

    def import_model_version(
        self, slug: str, *, content: bytes, idempotency_key: str, usage: Any = None,
        piece_count: Optional[int] = None,
    ) -> HttpResponse:
        """Append content to an existing owner draft, never create a design.

        ``piece_count`` is the printed pieces the buyer assembles; Factory
        drops an earlier declared count from a version that omits it."""

        if not isinstance(slug, str) or not slug:
            raise ContractError("Factory design slug is required")
        _assert_factory_handoff(content)
        fields = []
        if piece_count is not None:
            fields.append(("piece_count", _piece_count_field(piece_count)))
        usage_field = _usage_field(usage)
        if usage_field is not None:
            fields.append(usage_field)
        body, content_type = _multipart(
            fields,
            (("file", "model-handoff.zip", "application/zip", content),),
        )
        return self._request(
            "POST", "/designs/%s/import" % urllib.parse.quote(slug, safe=""),
            body=body, content_type=content_type, idempotency_key=idempotency_key,
        )

    def get_slice(self, slug: str) -> HttpResponse:
        """Read the current version's measurement (owner only)."""

        if not isinstance(slug, str) or not slug:
            raise ContractError("Factory design slug is required")
        return self._request(
            "GET", "/designs/%s/slice" % urllib.parse.quote(slug, safe="")
        )

    def put_extra_materials(
        self, slug: str, extra_materials: Sequence[Mapping[str, Any]]
    ) -> HttpResponse:
        """Replace a design's whole extra-materials list; resending is a no-op."""

        if not isinstance(slug, str) or not slug:
            raise ContractError("Factory design slug is required")
        items = [
            {"name": item["name"], "price_cents": item["price_cents"]}
            for item in extra_materials
        ]
        if len(items) > FACTORY_MAX_EXTRA_MATERIALS:
            raise ContractError(
                "Factory takes at most %d extra materials" % FACTORY_MAX_EXTRA_MATERIALS
            )
        for item in items:
            if (
                not isinstance(item["name"], str)
                or not item["name"].strip()
                or len(item["name"]) > FACTORY_MAX_EXTRA_MATERIAL_NAME
                or type(item["price_cents"]) is not int
                or not 0 <= item["price_cents"] <= FACTORY_MAX_EXTRA_MATERIAL_CENTS
            ):
                raise ContractError("Factory extra material is malformed")
        return self._request(
            "PUT",
            "/designs/%s/extra-materials" % urllib.parse.quote(slug, safe=""),
            body=_canonical_json({"extra_materials": items}),
            content_type="application/json",
        )

    def write_use_case(
        self,
        slug: str,
        content: Mapping[str, Any],
        idempotency_key: str,
    ) -> HttpResponse:
        if not isinstance(slug, str) or not slug:
            raise ContractError("Factory design slug is required")
        if not isinstance(content, Mapping) or set(content) != {
            "label",
            "body",
            "image",
        }:
            raise ContractError("Factory use_case write must be exact")
        return self._request(
            "PATCH",
            "/designs/%s/use-case" % urllib.parse.quote(slug, safe=""),
            body=_canonical_json(dict(content)),
            content_type="application/json",
            idempotency_key=idempotency_key,
        )

    def write_story_blocks(
        self,
        slug: str,
        blocks: Sequence[Mapping[str, Any]],
        idempotency_key: str,
    ) -> HttpResponse:
        if not isinstance(slug, str) or not slug:
            raise ContractError("Factory design slug is required")
        if not isinstance(blocks, (list, tuple)):
            raise ContractError("Factory story_blocks write must be an array")
        return self._request(
            "PUT",
            "/designs/%s/story-blocks" % urllib.parse.quote(slug, safe=""),
            body=_canonical_json({"story_blocks": [dict(block) for block in blocks]}),
            content_type="application/json",
            idempotency_key=idempotency_key,
        )

    def write_part_colors(
        self,
        slug: str,
        assembly_parts: Sequence[Mapping[str, Any]],
        idempotency_key: str,
    ) -> HttpResponse:
        if not isinstance(slug, str) or not slug:
            raise ContractError("Factory design slug is required")
        if not isinstance(assembly_parts, (list, tuple)) or not assembly_parts:
            raise ContractError("Factory part-colors write must carry parts")
        for part in assembly_parts:
            if not isinstance(part, Mapping) or set(part) not in (
                {"order", "color"},
                {"order", "part", "mesh_name", "color"},
            ):
                raise ContractError("Factory part-colors write must be exact")
            if type(part["order"]) is not int or part["order"] < 0:
                raise ContractError("Factory part order must be a non-negative integer")
            if not _HEX_COLOUR.fullmatch(str(part["color"])):
                raise ContractError("Factory part colour must be lower-case #rrggbb")
            for key in ("part", "mesh_name"):
                if key in part and (
                    not isinstance(part[key], str)
                    or not part[key]
                    or len(part[key]) > 256
                    or not part[key].isprintable()
                ):
                    raise ContractError("Factory part-colors %s must be bounded text" % key)
        return self._request(
            "PATCH",
            "/designs/%s/part-colors" % urllib.parse.quote(slug, safe=""),
            body=_canonical_json(
                {"assembly_parts": [dict(part) for part in assembly_parts]}
            ),
            content_type="application/json",
            idempotency_key=idempotency_key,
        )

    def publish(self, slug: str, idempotency_key: str) -> HttpResponse:
        if not isinstance(slug, str) or not slug:
            raise ContractError("Factory design slug is required")
        return self._request(
            "POST",
            "/designs/%s/publish" % urllib.parse.quote(slug, safe=""),
            idempotency_key=idempotency_key,
        )


class FactoryAuthenticationError(EffectError):
    """Factory could not establish an authenticated agent session."""


class FactoryPublicationPending(AmbiguousEffectError):
    """The publication may be live and is unproven; a later run reconciles it."""


class _ListingNotActive(ReceiptError):
    """The exact draft still reads back as not yet publicly listed."""


class FactoryCredentialRejected(FactoryAuthenticationError):
    """Factory rejected a rotated or disabled credential."""


def _secret_text(value: Any, label: str, maximum: int) -> str:
    if (
        not isinstance(value, str)
        or not value
        or value != value.strip()
        or len(value) > maximum
        or any(ord(character) < 33 or ord(character) == 127 for character in value)
    ):
        raise ContractError("%s is missing or malformed" % label)
    return value


@dataclass(frozen=True, repr=False)
class FactoryAgentCredentials:
    username: str
    password: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "username", _secret_text(self.username, "Factory username", 512))
        object.__setattr__(self, "password", _secret_text(self.password, "Factory password", 4096))

    def __repr__(self) -> str:
        return "FactoryAgentCredentials(username=<redacted>, password=<redacted>)"


def factory_credentials_from_environment(
    environ: Mapping[str, str],
) -> FactoryAgentCredentials:
    """Create the host-owned Workshop service-account credential.

    Factory authentication is independent of the Inventor selected for a
    product run. Inventor provenance is carried by the sealed Release facts;
    authenticated effect ownership is bound separately through Factory's
    returned owner id and the durable receipts.
    """

    if not isinstance(environ, Mapping):
        raise ContractError("Factory credential environment must be a mapping")
    username = environ.get("FACTORY_USERNAME")
    password = environ.get("FACTORY_PASSWORD")
    if username is None and password is None:
        raise ContractError("Factory agent credentials are not configured")
    if not isinstance(username, str) or not isinstance(password, str):
        raise ContractError("Factory username/password must be configured together")
    return FactoryAgentCredentials(username, password)


@dataclass(frozen=True)
class FactoryAgentIdentity:
    owner_id: str
    username: str
    expires_in: int

    def __post_init__(self) -> None:
        object.__setattr__(self, "owner_id", _secret_text(self.owner_id, "Factory owner id", 512))
        object.__setattr__(self, "username", _secret_text(self.username, "Factory account", 512))
        if type(self.expires_in) is not int or not 0 < self.expires_in <= 400 * 24 * 60 * 60:
            raise ContractError("Factory token expiry is malformed")


Sleeper = Callable[[float], None]


class FactoryAgentSession:
    """Mint and cache an in-memory bearer with one bounded 401 refresh."""

    def __init__(
        self,
        credentials: FactoryAgentCredentials,
        *,
        api_base: str = DEFAULT_FACTORY_API,
        transport: Transport = urllib_transport,
        project_file_transport: Optional[ProjectFileTransport] = None,
        timeout_seconds: int = HTTP_TIMEOUT_SECONDS,
        sleeper: Sleeper = time.sleep,
        max_login_rate_retries: int = 2,
    ) -> None:
        if not isinstance(credentials, FactoryAgentCredentials):
            raise ContractError("FactoryAgentSession requires typed credentials")
        if _api_origin(api_base) != _api_origin(DEFAULT_FACTORY_API):
            raise ContractError("Factory agent API origin is not pinned")
        if urllib.parse.urlsplit(api_base).path.rstrip("/") != urllib.parse.urlsplit(DEFAULT_FACTORY_API).path.rstrip("/"):
            raise ContractError("Factory agent API path is not pinned")
        if (
            not callable(transport)
            or not callable(sleeper)
            or (
                project_file_transport is not None
                and not callable(project_file_transport)
            )
        ):
            raise ContractError("Factory session transport/sleeper must be callable")
        if (
            type(timeout_seconds) is not int
            or timeout_seconds <= 0
            or type(max_login_rate_retries) is not int
            or not 0 <= max_login_rate_retries <= 5
        ):
            raise ContractError("Factory session retry configuration is malformed")
        self._credentials = credentials
        self._api_base = api_base.rstrip("/")
        self._api_origin = _api_origin(api_base)
        self._transport = transport
        if project_file_transport is not None:
            self._project_file_transport = project_file_transport
        elif transport is urllib_transport:
            self._project_file_transport = urllib_project_file_transport
        else:
            # Deterministic fakes and caller-owned transports keep one injected
            # network seam. The response is independently widened only up to
            # the already accepted Release-manual byte limit.
            def adapted_project_transport(
                method: str,
                url: str,
                headers: Mapping[str, str],
                body: Optional[bytes],
                timeout: int,
            ) -> FactoryProjectFileResponse:
                response = transport(method, url, headers, body, timeout)
                return FactoryProjectFileResponse(
                    response.status, response.headers, response.body
                )

            self._project_file_transport = adapted_project_transport
        self._timeout_seconds = timeout_seconds
        self._sleeper = sleeper
        self._max_login_rate_retries = max_login_rate_retries
        self._access_token: Optional[str] = None
        self._identity: Optional[FactoryAgentIdentity] = None

    def __repr__(self) -> str:
        return "FactoryAgentSession(authenticated=%s)" % (
            "true" if self._access_token is not None else "false"
        )

    @staticmethod
    def _retry_after(response: HttpResponse) -> float:
        raw = next(
            (
                value for name, value in response.headers.items()
                if isinstance(name, str) and name.casefold() == "retry-after"
            ),
            None,
        )
        try:
            delay = float(raw) if raw is not None else 0.0
        except (TypeError, ValueError):
            delay = 0.0
        if not 0.0 <= delay <= 60.0:
            raise FactoryAuthenticationError("Factory supplied an unsafe Retry-After")
        return delay

    @staticmethod
    def _login_value(response: HttpResponse) -> Tuple[str, FactoryAgentIdentity]:
        try:
            value = _json_body(response, "Factory login response")
            token = _secret_text(value.get("access_token"), "Factory access token", 16_384)
            if value.get("token_type") != "Bearer":
                raise ContractError("Factory token type is malformed")
            user = value.get("user")
            if not isinstance(user, Mapping):
                raise ContractError("Factory login user is malformed")
            identity = FactoryAgentIdentity(
                user.get("id"), user.get("username"), value.get("expires_in")
            )
        except (ContractError, EffectError) as exc:
            raise FactoryAuthenticationError("Factory login response was malformed") from exc
        return token, identity

    def pause(self, seconds: float) -> None:
        """Wait between readbacks through this session's injected sleeper."""

        self._sleeper(seconds)

    def login(self, *, force: bool = False) -> FactoryAgentIdentity:
        if not force and self._access_token is not None and self._identity is not None:
            return self._identity
        body = _canonical_json(
            {"username": self._credentials.username, "password": self._credentials.password}
        )
        headers = {
            "Accept": "application/json",
            "Content-Type": "application/json",
            "User-Agent": FACTORY_USER_AGENT,
        }
        for attempt in range(self._max_login_rate_retries + 1):
            response = self._transport(
                "POST",
                self._api_base + "/auth/agent/login",
                headers,
                body,
                self._timeout_seconds,
            )
            if response.status == 429 and attempt < self._max_login_rate_retries:
                self._sleeper(self._retry_after(response))
                continue
            if response.status == 401:
                self._access_token = None
                self._identity = None
                raise FactoryCredentialRejected(
                    "Factory rejected the agent credential; rotate or re-issue it"
                )
            if response.status != 200:
                self._access_token = None
                self._identity = None
                raise FactoryAuthenticationError(
                    "Factory agent login returned HTTP %s" % response.status
                )
            token, identity = self._login_value(response)
            if identity.username.casefold() != self._credentials.username.casefold():
                self._access_token = None
                self._identity = None
                raise FactoryCredentialRejected(
                    "Factory login identity did not match the configured "
                    "Workshop service account"
                )
            self._access_token = token
            self._identity = identity
            return identity
        raise FactoryAuthenticationError("Factory agent login remained rate limited")

    def authenticated_transport(
        self,
        method: str,
        url: str,
        headers: Mapping[str, str],
        body: Optional[bytes],
        timeout: int,
    ) -> HttpResponse:
        if _api_origin(url) != self._api_origin:
            raise ContractError("Factory bearer cannot be sent to another origin")
        self.login()
        assert self._access_token is not None

        def send() -> HttpResponse:
            safe: MutableMapping[str, str] = {
                name: value
                for name, value in headers.items()
                if isinstance(name, str) and name.casefold() != "authorization"
            }
            safe["Authorization"] = "Bearer %s" % self._access_token
            return self._transport(method, url, safe, body, timeout)

        response = send()
        if response.status != 401:
            return response
        self._access_token = None
        self._identity = None
        self.login(force=True)
        return send()

    def verify_pdf_manual(
        self, project_url: Any, expected_sha256: Any
    ) -> Mapping[str, str]:
        """Hash-verify the exact public CDN manual without sending a bearer."""

        expected = require_sha256(
            expected_sha256, "Factory expected manual sha256"
        )
        manual_url = _factory_project_file_url(
            project_url, FACTORY_RELEASE_PDF_MANUAL_PATH
        )
        try:
            response = self._project_file_transport(
                "GET",
                manual_url,
                {"Accept": "application/pdf", "User-Agent": FACTORY_USER_AGENT},
                None,
                self._timeout_seconds,
            )
        except (ContractError, EffectError):
            raise
        except Exception as exc:
            raise AmbiguousEffectError(
                "Factory MANUAL.pdf readback is unavailable"
            ) from exc
        response = FactoryProjectFileResponse(
            response.status, response.headers, response.body
        )
        if response.status != 200:
            raise AmbiguousEffectError(
                "Factory MANUAL.pdf readback returned HTTP %s" % response.status
            )
        observed = hashlib.sha256(response.body).hexdigest()
        if not response.body or observed != expected:
            raise ReceiptError(
                "Factory MANUAL.pdf readback differs from the sealed Release"
            )
        return {
            "manual_url": manual_url,
            "manual_readback_sha256": observed,
        }

    def verify_publication_anchor(
        self, project_url: Any, expected_sha256: Any
    ) -> Mapping[str, str]:
        """Read back exact Make-output metadata without a PDF or creative check."""

        expected = require_sha256(expected_sha256, "Factory publication anchor sha256")
        url = _factory_project_file_url(project_url, FACTORY_RELEASE_PAGE_PATH)
        try:
            response = self._project_file_transport(
                "GET", url,
                {"Accept": "application/json", "User-Agent": FACTORY_USER_AGENT},
                None, self._timeout_seconds,
            )
        except (ContractError, EffectError):
            raise
        except Exception as exc:
            raise AmbiguousEffectError("Factory publication anchor readback is unavailable") from exc
        response = FactoryProjectFileResponse(response.status, response.headers, response.body)
        if response.status != 200:
            raise AmbiguousEffectError("Factory publication anchor readback returned HTTP %s" % response.status)
        observed = hashlib.sha256(response.body).hexdigest()
        if not response.body or observed != expected:
            raise ReceiptError("Factory publication anchor differs from the sealed Make-output metadata")
        return {"publication_anchor_url": url, "publication_anchor_readback_sha256": observed}

    def read_product_facts(self, project_url: Any) -> Optional[Mapping[str, Any]]:
        """Read a version's own ``workshop-product-facts.json``, or None if absent."""

        url = _factory_project_file_url(project_url, "workshop-product-facts.json")
        try:
            response = self._project_file_transport(
                "GET", url,
                {"Accept": "application/json", "User-Agent": FACTORY_USER_AGENT},
                None, self._timeout_seconds,
            )
        except (ContractError, EffectError):
            raise
        except Exception as exc:
            raise AmbiguousEffectError("Factory product facts readback is unavailable") from exc
        if response.status == 404:
            return None
        if response.status != 200:
            raise AmbiguousEffectError(
                "Factory product facts readback returned HTTP %s" % response.status
            )
        try:
            value = json.loads(response.body.decode("utf-8"))
        except (UnicodeError, ValueError) as exc:
            raise ReceiptError("Factory product facts are not JSON") from exc
        if not isinstance(value, Mapping):
            raise ReceiptError("Factory product facts must be a JSON object")
        return value

    def verify_import_root_facts(
        self, project_url: str, expected_sha256: str
    ) -> Mapping[str, str]:
        """Bind a repaired version to its exact original-import provenance."""

        expected = require_sha256(expected_sha256, "Factory root facts sha256")
        url = _factory_project_file_url(project_url, "workshop-product-facts.json")
        response = self._project_file_transport(
            "GET", url, {"Accept": "application/json", "User-Agent": FACTORY_USER_AGENT},
            None, self._timeout_seconds,
        )
        response = FactoryProjectFileResponse(response.status, response.headers, response.body)
        if response.status != 200:
            raise AmbiguousEffectError("Factory import root facts readback is unavailable")
        observed = hashlib.sha256(response.body).hexdigest()
        if not response.body or observed != expected:
            raise ReceiptError("Factory import root facts differ from the exact repaired handoff")
        return {"import_root_facts_url": url, "import_root_facts_readback_sha256": observed}


def _assert_sealed_release(root: Path, manifest: ArtifactManifest) -> Path:
    requested = Path(root)
    if (
        not requested.is_absolute()
        or requested.is_symlink()
        or not requested.is_dir()
        or not isinstance(manifest, ArtifactManifest)
    ):
        raise ContractError("Factory Release requires an absolute sealed directory")
    resolved = requested.resolve(strict=True)
    current = build_artifact_manifest(resolved, created_at=manifest.created_at)
    if current.to_dict() != manifest.to_dict():
        raise ContractError("Release bytes changed after they were sealed")
    forbidden = [
        entry.path
        for entry in manifest.entries
        if PurePosixPath(entry.path).suffix.casefold() in FACTORY_FORBIDDEN_MEDIA_SUFFIXES
    ]
    if forbidden:
        raise ContractError("Release cannot contain creator page media: %s" % forbidden)
    return resolved


def _release_page(root: Path) -> Tuple[Mapping[str, Any], bytes]:
    path = root / "product.json"
    if path.is_symlink() or not path.is_file():
        raise ContractError("Release product.json must be a sealed regular file")
    try:
        content = path.read_bytes()
        raw = json.loads(content.decode("utf-8"))
    except (OSError, UnicodeError, ValueError) as exc:
        raise ContractError("Release product.json is malformed") from exc
    page = validate_release_product(raw)
    if _canonical_json(page) != content:
        raise ContractError("Release product.json must use canonical JSON encoding")
    return page, content


def _release_manual(
    root: Path,
    manifest: ArtifactManifest,
    release_product: Mapping[str, Any],
) -> Tuple[bytes, str, str]:
    manual_path = _manual_path_for_release_product(release_product)
    source_path = "product.json" if manual_path == FACTORY_RELEASE_PAGE_PATH else manual_path
    path = root / source_path
    entry = _manifest_entry(manifest, source_path)
    if entry is None or path.is_symlink() or not path.is_file():
        raise ContractError("Release %s must be a sealed regular file" % manual_path)
    try:
        content = path.read_bytes()
    except OSError as exc:
        raise ContractError("Release %s must be readable" % manual_path) from exc
    if manual_path == FACTORY_RELEASE_LEGACY_MANUAL_PATH:
        try:
            content.decode("utf-8")
        except UnicodeError as exc:
            raise ContractError("Release MANUAL.md must be readable UTF-8") from exc
    digest = hashlib.sha256(content).hexdigest()
    if not content or len(content) != entry.bytes or digest != entry.sha256:
        raise ContractError("Release %s differs from its sealed bytes" % manual_path)
    return content, digest, manual_path


def _factory_content_text(
    value: Any,
    label: str,
    *,
    minimum: int,
    maximum: int,
) -> str:
    if (
        not isinstance(value, str)
        or value != value.strip()
        or not minimum <= len(value) <= maximum
        or "<" in value
        or ">" in value
    ):
        raise ContractError(
            "Factory rich-content API cannot carry exact %s; required plain-text "
            "length is %d-%d characters" % (label, minimum, maximum)
        )
    return value


def _factory_content_copy(page: Mapping[str, Any]) -> Mapping[str, Any]:
    """Project only fields Factory can represent without rewriting Codex copy."""

    use_case = page.get("use_case")
    story_blocks = page.get("story_blocks")
    if not isinstance(use_case, Mapping) or not isinstance(story_blocks, list):
        raise ContractError("Release page lacks exact use_case/story_blocks content")
    if len(story_blocks) > FACTORY_CONTENT_STORY_BLOCKS_MAX:
        raise ContractError(
            "Factory rich-content API cannot carry exact story_blocks; at most %d "
            "blocks are supported" % FACTORY_CONTENT_STORY_BLOCKS_MAX
        )
    copied_blocks = []
    for index, block in enumerate(story_blocks):
        if not isinstance(block, Mapping):
            raise ContractError("Release story_blocks[%d] is malformed" % index)
        copied_blocks.append(
            {
                "lead": _factory_content_text(
                    block.get("headline"),
                    "story_blocks[%d].headline" % index,
                    minimum=1,
                    maximum=FACTORY_CONTENT_LABEL_MAX,
                ),
                "body": _factory_content_text(
                    block.get("body"),
                    "story_blocks[%d].body" % index,
                    minimum=FACTORY_CONTENT_BODY_MIN,
                    maximum=FACTORY_CONTENT_BODY_MAX,
                ),
            }
        )
    return {
        "use_case": {
            "label": _factory_content_text(
                use_case.get("headline"),
                "use_case.headline",
                minimum=1,
                maximum=FACTORY_CONTENT_LABEL_MAX,
            ),
            "body": _factory_content_text(
                use_case.get("body"),
                "use_case.body",
                minimum=FACTORY_CONTENT_BODY_MIN,
                maximum=FACTORY_CONTENT_BODY_MAX,
            ),
        },
        "story_blocks": copied_blocks,
    }


def _factory_content_target(
    page: Mapping[str, Any], cover_url: str
) -> Mapping[str, Any]:
    copied = _factory_content_copy(page)
    use_case = dict(copied["use_case"])
    use_case["image"] = _https_url(cover_url, "Factory use_case cover URL")
    return {
        "use_case": use_case,
        "story_blocks": [dict(block) for block in copied["story_blocks"]],
    }


def _factory_content_state(value: Mapping[str, Any]) -> Mapping[str, Any]:
    if not isinstance(value, Mapping) or not {
        "use_case",
        "story_blocks",
    }.issubset(value):
        raise ReceiptError(
            "Factory readback does not expose use_case and story_blocks"
        )
    use_case = value.get("use_case")
    blocks = value.get("story_blocks")
    if use_case is not None and not isinstance(use_case, Mapping):
        raise ReceiptError("Factory use_case readback is malformed")
    if not isinstance(blocks, list) or any(
        not isinstance(block, Mapping) for block in blocks
    ):
        raise ReceiptError("Factory story_blocks readback is malformed")
    return {
        "use_case": dict(use_case) if use_case is not None else None,
        "story_blocks": [dict(block) for block in blocks],
    }


def _effect_details(intent: EffectIntent, values: Mapping[str, Any]) -> Mapping[str, Any]:
    return {
        **dict(values),
        "product_id": intent.product_id,
        "effect_request_sha256": intent.request_sha256,
        "effect_idempotency_key": intent.idempotency_key,
        "release_sha256": intent.release_sha256,
        "playtest_evidence_sha256": intent.playtest_evidence_sha256,
        "handoff_artifact_sha256": intent.handoff_artifact_sha256,
    }


def _same_factory_identity(left: Receipt, right: Receipt) -> bool:
    return all(
        getattr(left, name) == getattr(right, name)
        for name in (
            "design_id",
            "slug",
            "owner_id",
            "root_id",
            "current_history_id",
            "project_url",
        )
    )


def _safe_factory_readback_cause(error: Exception) -> str:
    """Expose only adapter-authored diagnostics, never arbitrary provider text."""

    messages = {
        "Factory import did not return a private draft",
        "Factory readback does not identify the imported draft",
        "Factory readback does not preserve the exact import",
        "Factory project URL is outside the pinned immutable CDN",
        "Factory publication anchor readback is unavailable",
        "Factory publication anchor differs from the sealed Make-output metadata",
        "Factory MANUAL.pdf readback is unavailable",
        "Factory MANUAL.pdf readback differs from the sealed Release",
        "Factory draft readback is not valid JSON",
        "Factory draft readback must be a JSON object",
        "Factory import response is not valid JSON",
        "Factory import response must be a JSON object",
        "Factory Receipt lacks exact Make-output publication readback",
        "Factory import requires authenticated private readback",
    }
    allowed_types = (AmbiguousEffectError, ReceiptError, ContractError, EffectError, StateConflict,
                     TimeoutError, ConnectionError, OSError, ValueError, RuntimeError)
    name = next((kind.__name__ for kind in allowed_types if type(error) is kind), "Exception")
    message = str(error)
    if message in messages or re.fullmatch(
        r"(?:authenticated Factory draft|Factory publication anchor|Factory MANUAL\.pdf) "
        r"readback returned HTTP [1-5][0-9]{2}", message,
    ):
        return "%s: %s" % (name, message)
    return "%s: diagnostic details withheld" % name


def _factory_receipt(
    design: Mapping[str, Any],
    intent: EffectIntent,
    details: Mapping[str, Any],
) -> Receipt:
    return Receipt.from_factory_design(
        design,
        payload_sha256=intent.pack_sha256,
        artifact_sha256=intent.product_artifact_sha256,
        details=_effect_details(intent, details),
    )


def _sealed_release_inputs(
    context: Any,
    sealed_root: Path,
    sealed_manifest: ArtifactManifest,
) -> Dict[str, Any]:
    """Validate one sealed Release against its context, before any network I/O."""

    if not callable(getattr(context, "assert_current", None)):
        raise ContractError("FactoryReleaseWriter requires a ReleaseContext")
    context.assert_current()
    release_root = _assert_sealed_release(sealed_root, sealed_manifest)
    release_sha256 = require_sha256(
        sealed_manifest.artifact_sha256, "sealed Release sha256"
    )
    page, page_content = _release_page(release_root)
    if page.get("schema_version") == LEGACY_RELEASE_PRODUCT_SCHEMA_VERSION:
        # Preserve the schema-v3 rich-page projection exactly. Schema v4
        # deliberately has no Factory-authored use-case or story content.
        _factory_content_copy(page)
    manual_content, manual_sha256, manual_path = _release_manual(
        release_root, sealed_manifest, page
    )
    product_artifact_sha256 = require_sha256(
        page.get("product_artifact_sha256"), "Release product artifact sha256"
    )
    if product_artifact_sha256 != context.made.artifact_sha256:
        raise ContractError("Release page describes different Made bytes")
    playtest_sha256 = require_sha256(
        page.get("playtest_evidence_artifact_sha256"),
        "Release Playtest evidence sha256",
    )
    if page.get("schema_version") != MAKE_OUTPUT_RELEASE_PRODUCT_SCHEMA_VERSION and FACTORY_MADE_FORBIDDEN_PAGE_FIELDS & set(context.made.product):
        raise ContractError("Made product facts contain Release page fields")
    # ``public_title`` is host-owned override state that never touches
    # Make's sealed bytes or the immutable Release page on disk: it
    # rides only this in-memory ReleaseContext. When present it becomes
    # the public/Factory-facing name; the sealed page's own title is
    # still recorded beside it in the product facts sent to Factory, so
    # the rename is explicit rather than hidden.
    public_title = getattr(context, "public_title", None)
    release_record = dict(page)
    if public_title:
        release_record["public_title"] = public_title
    return {
        "release_root": release_root,
        "release_sha256": release_sha256,
        "page": page,
        "page_content": page_content,
        "manual_content": manual_content,
        "manual_sha256": manual_sha256,
        "manual_path": manual_path,
        "product_artifact_sha256": product_artifact_sha256,
        "playtest_sha256": playtest_sha256,
        "effective_title": public_title or page.get("title"),
        "release_record": release_record,
        "make_output": page.get("schema_version") == MAKE_OUTPUT_RELEASE_PRODUCT_SCHEMA_VERSION,
    }


def _release_handoff(
    context: Any,
    inputs: Mapping[str, Any],
    *,
    preserve_import_root: bool,
) -> Tuple[Dict[str, Any], Mapping[str, Any], Mapping[str, Any]]:
    """Build the product facts, exact handoff ZIP and import metadata."""

    make_output = inputs["make_output"]
    product_facts = {
        "schema_version": 2,
        "kind": "workshop.product-facts",
        "source_artifact_sha256": inputs["product_artifact_sha256"],
        "release_sha256": inputs["release_sha256"],
        "playtest_evidence_sha256": inputs["playtest_sha256"],
        "inventor": {"name": context.taste.name},
        "wish": context.wish.to_dict(),
        "product": dict(context.made.product),
        "release": inputs["release_record"],
        ("publication_anchor" if make_output else "manual"): {
            "path": inputs["manual_path"],
            "sha256": inputs["manual_sha256"],
        },
    }
    with tempfile.TemporaryDirectory(prefix="workshop-release-effect-") as temporary:
        pack = Path(temporary) / "model-handoff.zip"
        handoff = _build_model_handoff(
            context,
            pack,
            product_facts,
            inputs["page_content"],
            inputs["manual_content"],
            preserve_import_root=preserve_import_root,
        )
    # Factory defaults an omitted category to its first active category,
    # which is not a safe classification rule for Workshop products. Send
    # the canonical Toys & Games slug explicitly; an inactive/unknown slug
    # is a proven-no-effect rejection rather than a silent fallback. Prompt
    # remains deliberately omitted: Workshop will not fabricate or collapse
    # the exact Wish into Factory's optional prompt field; the sealed
    # facts/page retain that provenance.
    metadata = _normalize_import(
        {
            "status": "draft",
            "title": inputs["effective_title"],
            "description": inputs["page"].get("summary"),
            "category": FACTORY_TOY_CATEGORY_SLUG,
            "tags": ["toy"],
        }
    )
    return product_facts, handoff, metadata


def build_release_handoff(
    context: Any,
    sealed_root: Path,
    sealed_manifest: ArtifactManifest,
) -> Mapping[str, Any]:
    """Return the exact handoff a first import of this Release would send.

    Nothing is authenticated, recorded or sent. This is the offline view of
    the bytes and metadata ``FactoryReleaseWriter`` uploads when the product
    has no earlier import, so an operator can inspect them before an effect.
    """

    inputs = _sealed_release_inputs(context, sealed_root, sealed_manifest)
    product_facts, handoff, metadata = _release_handoff(
        context, inputs, preserve_import_root=inputs["make_output"]
    )
    return {
        **handoff,
        "product_facts": product_facts,
        "metadata": dict(metadata),
        "page": inputs["page"],
    }


class FactoryReleaseWriter:
    """Import one exact sealed handoff as an authenticated private draft."""

    def __init__(
        self,
        ledger: EffectLedger,
        inventor_id: str,
        credentials: FactoryAgentCredentials,
        *,
        transport: Transport = urllib_transport,
        project_file_transport: Optional[ProjectFileTransport] = None,
        sleeper: Sleeper = time.sleep,
    ) -> None:
        if not isinstance(ledger, EffectLedger):
            raise ContractError("Factory Release writer requires an EffectLedger")
        if not isinstance(inventor_id, str) or not _INVENTOR_ID.fullmatch(inventor_id):
            raise ContractError("Factory inventor_id must be a canonical slug")
        if not isinstance(credentials, FactoryAgentCredentials):
            raise ContractError("Factory Release writer requires typed credentials")
        self.inventor_id = inventor_id
        self.ledger = ledger
        self.session = FactoryAgentSession(
            credentials,
            transport=transport,
            project_file_transport=project_file_transport,
            sleeper=sleeper,
        )

    def __repr__(self) -> str:
        return "FactoryReleaseWriter(inventor_id=%r, credentials=<redacted>)" % self.inventor_id

    @staticmethod
    def _assert_private_receipt(receipt: Receipt, intent: EffectIntent) -> None:
        receipt.assert_payload(intent.pack_sha256)
        receipt.assert_artifact(intent.product_artifact_sha256)
        if not receipt.is_verified_draft:
            raise ReceiptError("Factory import requires authenticated private readback")
        details = receipt.details
        if details.get("product_id") != intent.product_id:
            raise ReceiptError("Factory Receipt belongs to a different product")
        make_output = intent.request.get("publication_mode") == MAKE_OUTPUT_PUBLICATION_MODE
        required_hashes = (
            "release_sha256",
            "playtest_evidence_sha256",
            "handoff_artifact_sha256",
            "product_facts_sha256",
            "primary_model_sha256",
            "product_page_sha256",
            "publication_anchor_sha256" if make_output else "manual_sha256",
            "effect_request_sha256",
        )
        for name in required_hashes:
            require_sha256(details.get(name), "Factory Receipt %s" % name)
        if details.get("release_sha256") != intent.release_sha256:
            raise ReceiptError("Factory Receipt belongs to different Release bytes")
        if details.get("playtest_evidence_sha256") != intent.playtest_evidence_sha256:
            raise ReceiptError("Factory Receipt belongs to different Playtest evidence")
        if details.get("handoff_artifact_sha256") != intent.handoff_artifact_sha256:
            raise ReceiptError("Factory Receipt belongs to a different handoff tree")
        if details.get("effect_idempotency_key") != intent.idempotency_key:
            raise ReceiptError("Factory Receipt belongs to a different effect")
        if details.get("product_page_sha256") != intent.request.get(
            "product_page_sha256"
        ):
            raise ReceiptError("Factory Receipt belongs to different product-page bytes")
        document_hash_key = "publication_anchor_sha256" if make_output else "manual_sha256"
        if details.get(document_hash_key) != intent.request.get(document_hash_key):
            raise ReceiptError("Factory Receipt belongs to different manual bytes")
        if make_output and (
            details.get("publication_mode") != MAKE_OUTPUT_PUBLICATION_MODE
            or details.get("publication_anchor_path") != FACTORY_RELEASE_PAGE_PATH
            or intent.request.get("publication_anchor_path") != FACTORY_RELEASE_PAGE_PATH
            or details.get("publication_anchor_url") != _factory_project_file_url(receipt.project_url, FACTORY_RELEASE_PAGE_PATH)
            or details.get("publication_anchor_readback_sha256") != details.get("publication_anchor_sha256")
        ):
            raise ReceiptError("Factory Receipt lacks exact Make-output publication readback")
        metadata = intent.request.get("metadata")
        requested_category = (
            metadata.get("category") if isinstance(metadata, Mapping) else None
        )
        # Historical receipts from before Workshop declared a category remain
        # readable under their original request. New imports are exact: their
        # authenticated readback must be carried into the durable receipt.
        if requested_category is not None and details.get(
            "factory_category_slug"
        ) != requested_category:
            raise ReceiptError("Factory Receipt belongs to a different category")
        requested_manual_path = intent.request.get("manual_path")
        if requested_manual_path is not None and (
            requested_manual_path != FACTORY_RELEASE_PDF_MANUAL_PATH
            or details.get("manual_path") != requested_manual_path
        ):
            raise ReceiptError("Factory Receipt belongs to a different manual path")
        manual_url = details.get("manual_url")
        manual_readback_sha256 = details.get("manual_readback_sha256")
        if manual_url is not None or manual_readback_sha256 is not None:
            if (
                manual_url
                != _factory_project_file_url(
                    receipt.project_url, FACTORY_RELEASE_PDF_MANUAL_PATH
                )
                or manual_readback_sha256 != details.get("manual_sha256")
            ):
                raise ReceiptError(
                    "Factory Receipt does not preserve exact MANUAL.pdf readback"
                )
        _https_url(details.get("page_url"), "Factory page URL")
        if requested_manual_path is None and not make_output:
            _https_url(details.get("cover_url"), "Factory cover URL")
        if details.get("content_owner") != "workshop-manager":
            raise ReceiptError("Factory import must preserve Workshop page ownership")
        if intent.kind == "factory-import-version":
            for key in ("source_import_intent_id", "source_import_request_sha256",
                        "previous_history_id", "previous_project_url"):
                if details.get(key) != intent.request.get(key):
                    raise ReceiptError("Factory repaired version lost its original import binding")
            if (
                details.get("import_root_mapping") != FACTORY_IMPORT_ROOT_MAPPING
                or details.get("import_root_facts_readback_sha256") != intent.request.get("product_facts_sha256")
                or details.get("product_facts_sha256") != intent.request.get("product_facts_sha256")
                or details.get("import_root_facts_url") != _factory_project_file_url(receipt.project_url, "workshop-product-facts.json")
                or receipt.design_id != intent.request.get("design_id")
                or receipt.root_id != intent.request.get("root_id")
                or receipt.slug != intent.request.get("slug")
                or receipt.current_history_id == intent.request.get("previous_history_id")
                or receipt.project_url == intent.request.get("previous_project_url")
            ):
                raise ReceiptError("Factory repaired version lacks exact immutable source readback")

    def _readback_private(
        self,
        client: FactoryClient,
        intent: EffectIntent,
        imported_design: Mapping[str, Any],
        proof: Mapping[str, Any],
        *,
        document_readback: bool = True,
    ) -> Tuple[Receipt, Mapping[str, Any]]:
        imported = _factory_receipt(imported_design, intent, proof)
        imported.assert_owner(intent.request.get("owner_id"))
        if not imported.is_verified_draft:
            raise ReceiptError("Factory import did not return a private draft")
        response = client.get_design(imported.slug)
        if response.status != 200:
            raise AmbiguousEffectError(
                "authenticated Factory draft readback returned HTTP %s" % response.status
            )
        observed_design = _json_body(response, "Factory draft readback")
        observed = _factory_receipt(observed_design, intent, proof)
        observed.assert_owner(intent.request.get("owner_id"))
        if not observed.is_verified_draft or not _same_factory_identity(imported, observed):
            raise ReceiptError("Factory readback does not identify the imported draft")
        metadata = intent.request.get("metadata")
        category = observed_design.get("category")
        author = observed_design.get("author")
        imported_covers = imported_design.get("thumbnail_urls")
        observed_covers = observed_design.get("thumbnail_urls")
        pdf_first = (
            intent.request.get("manual_path") == FACTORY_RELEASE_PDF_MANUAL_PATH
        )
        make_output = intent.request.get("publication_mode") == MAKE_OUTPUT_PUBLICATION_MODE
        if (
            not isinstance(metadata, Mapping)
            or observed_design.get("origin") != "import"
            or observed_design.get("title") != metadata.get("title")
            or observed_design.get("description") != metadata.get("description")
            or observed_design.get("tags") != metadata.get("tags")
            or (
                "category" in metadata
                and (
                    not isinstance(category, Mapping)
                    or category.get("slug") != metadata.get("category")
                )
            )
            or (
                not pdf_first and not make_output
                and (
                    not isinstance(imported_covers, list)
                    or not imported_covers
                    or observed_covers != imported_covers
                )
            )
            or not isinstance(author, Mapping)
            or author.get("id") != intent.request.get("owner_id")
        ):
            raise ReceiptError("Factory readback does not preserve the exact import")
        requested_extras = intent.request.get("extra_materials")
        if requested_extras and not _same_extras(requested_extras, observed_design.get("extra_materials")):
            # The ledger bound these costs; a draft without them would list
            # the toy without its bought hardware.
            raise ReceiptError("Factory readback does not carry the requested extra materials")
        details = dict(observed.details)
        details["page_url"] = _factory_product_page_url(observed.slug)
        requested_category = metadata.get("category")
        if requested_category is not None:
            details["factory_category_slug"] = requested_category
        if not document_readback:
            # Identity-only observation for a repair preflight; never returned
            # as a successful effect or persisted as a verified import receipt.
            return Receipt.from_dict({**observed.to_dict(), "details": details}), observed_design
        if pdf_first:
            details.update(
                self.session.verify_pdf_manual(
                    observed.project_url, intent.request.get("manual_sha256")
                )
            )
        elif make_output:
            details.update(self.session.verify_publication_anchor(
                observed.project_url, intent.request.get("publication_anchor_sha256")
            ))
            if intent.kind == "factory-import-version":
                details.update(self.session.verify_import_root_facts(
                    observed.project_url, intent.request.get("product_facts_sha256")
                ))
        else:
            details["cover_url"] = _https_url(
                imported_covers[0], "Factory cover URL"
            )
            details["server_cover_urls"] = [
                _https_url(url, "Factory cover URL") for url in imported_covers
            ]
        final = Receipt.from_dict({**observed.to_dict(), "details": details})
        self._assert_private_receipt(final, intent)
        return final, observed_design

    def _repair_import_root(
        self, client: FactoryClient, original: EffectIntent, proof: Mapping[str, Any],
        context: Any, facts: Mapping[str, Any], page_content: bytes, manual_content: bytes,
    ) -> Receipt:
        """Append the complete carrier to one exact still-private imported draft.

        The original create stays unknown: its upload was accepted but its
        complete package was not published. The distinct version intent owns
        the repaired bytes and never grants another create or blind retry.
        """

        if (
            original.state != "unknown" or original.kind != "factory-import"
            or original.request.get("publication_mode") != MAKE_OUTPUT_PUBLICATION_MODE
            or original.request.get("import_root_mapping") is not None
            or not isinstance(original.response, Mapping)
        ):
            raise StateConflict("Factory root repair requires an exact legacy Make-output draft")
        old = _factory_receipt(original.response, original, proof)
        old.assert_owner(original.request.get("owner_id"))
        if not old.is_verified_draft:
            raise StateConflict("Factory root repair cannot change a public design")
        _factory_project_file_url(old.project_url, FACTORY_RELEASE_PAGE_PATH)
        provenance = {
            "source_import_intent_id": original.intent_id,
            "source_import_request_sha256": original.request_sha256,
            "previous_history_id": old.current_history_id,
            "previous_project_url": old.project_url,
        }
        repair_facts = {**facts, "import_root_repair": provenance}
        with tempfile.TemporaryDirectory(prefix="workshop-root-repair-") as temporary:
            handoff = _build_model_handoff(
                context, Path(temporary) / "model-handoff.zip", repair_facts,
                page_content, manual_content, preserve_import_root=True,
            )
        request = {
            **original.request,
            "path": "/designs/%s/import" % urllib.parse.quote(old.slug, safe=""),
            "import_root_mapping": FACTORY_IMPORT_ROOT_MAPPING,
            "design_id": old.design_id, "root_id": old.root_id,
            "slug": old.slug, **provenance,
            "product_facts_sha256": handoff["product_facts_sha256"],
        }
        version = self.ledger.prepare(
            kind="factory-import-version", product_id=original.product_id, request=request,
            pack_sha256=handoff["pack_sha256"], handoff_artifact_sha256=handoff["artifact_sha256"],
            product_artifact_sha256=original.product_artifact_sha256,
            release_sha256=original.release_sha256,
            playtest_evidence_sha256=original.playtest_evidence_sha256,
        )
        version_proof = {
            **proof, **provenance, **_handoff_proof_details(handoff),
            "import_root_mapping": FACTORY_IMPORT_ROOT_MAPPING,
            "product_facts_sha256": handoff["product_facts_sha256"],
        }

        def check_version_identity(design: Mapping[str, Any]) -> None:
            observed = _factory_receipt(design, version, version_proof)
            if (
                not observed.is_verified_draft
                or any(getattr(observed, key) != getattr(old, key)
                       for key in ("design_id", "root_id", "slug", "owner_id"))
                or observed.current_history_id == old.current_history_id
                or observed.project_url == old.project_url
            ):
                raise ReceiptError("Factory root repair does not identify the expected new private version")

        def read_version(design: Mapping[str, Any]) -> Tuple[Receipt, Mapping[str, Any]]:
            check_version_identity(design)
            return self._readback_private(client, version, design, version_proof)

        if version.state == "succeeded":
            if version.receipt is None:
                raise StateConflict("Factory root repair lacks its durable receipt")
            self._assert_private_receipt(version.receipt, version)
            if version.receipt.details.get("import_root_facts_readback_sha256") != handoff["product_facts_sha256"]:
                raise ReceiptError("Factory root repair receipt lacks exact source provenance")
            return version.receipt
        if version.state == "sending":
            version = self.ledger.strand_as_unknown(version.intent_id, "host exited during Factory root repair")
        if version.state == "unknown":
            candidate = version.response
            if candidate is None:
                response = client.get_design(old.slug)
                if response.status != 200:
                    raise AmbiguousEffectError("Factory root repair remains unknown; no upload was retried")
                candidate = _json_body(response, "Factory root repair reconciliation")
            try:
                receipt, observed = read_version(candidate)
                self.ledger.resolve_succeeded(version.intent_id, receipt, {"version": dict(candidate), "readback": dict(observed)})
                return receipt
            except (ContractError, EffectError, StateConflict) as exc:
                raise AmbiguousEffectError("Factory root repair remains unknown; no upload was retried (%s)" % _safe_factory_readback_cause(exc)) from exc

        # A new effect is allowed only while authenticated state is still the
        # exact original draft and its full carrier is conclusively absent.
        self._readback_private(client, original, original.response, proof, document_readback=False)
        try:
            self.session.verify_publication_anchor(old.project_url, original.request.get("publication_anchor_sha256"))
        except AmbiguousEffectError as exc:
            if str(exc) != "Factory publication anchor readback returned HTTP 404":
                raise
        else:
            raise StateConflict("Factory root repair is unnecessary or the original bytes changed")
        context.assert_current()
        sending = self.ledger.begin(version.intent_id)
        assert sending.effect_token is not None
        imported_design = None
        try:
            response = client.import_model_version(
                old.slug,
                content=handoff["content"],
                idempotency_key=sending.idempotency_key,
                usage=_reportable_usage(context.token_usage),
            )
            if response.status != 200:
                if response.status in PROVEN_NO_EFFECT_STATUSES:
                    self.ledger.mark_rejected(sending.intent_id, sending.effect_token, "Factory root repair returned HTTP %s" % response.status)
                    raise EffectError("Factory rejected root repair with HTTP %s" % response.status)
                raise AmbiguousEffectError("Factory root repair returned an ambiguous HTTP status")
            imported_design = _json_body(response, "Factory root repair response")
            receipt, observed = read_version(imported_design)
            self.ledger.mark_succeeded(sending.intent_id, sending.effect_token, receipt, {"version": dict(imported_design), "readback": dict(observed)})
            return receipt
        except Exception as exc:
            if self.ledger.get(sending.intent_id).state == "sending":
                self.ledger.mark_unknown(sending.intent_id, sending.effect_token,
                    "Factory root repair lacks exact readback (%s)" % _safe_factory_readback_cause(exc), response=imported_design)
            raise AmbiguousEffectError("Factory root repair outcome is unproven; no upload will be blindly retried (%s)" % _safe_factory_readback_cause(exc)) from exc

    def _recover_unknown(
        self,
        client: FactoryClient,
        intent: EffectIntent,
        proof: Mapping[str, Any],
    ) -> Receipt:
        imported_design = intent.response
        if imported_design is None:
            # A transport can lose the import response after Factory persisted
            # the request. The Workshop product id is the requested stable slug;
            # use it only as a discovery key, then require the normal owner,
            # category, history, package and manual bindings below. A missing or
            # different design remains unknown and is never blindly retried.
            response = client.get_design(intent.product_id)
            if response.status != 200:
                raise AmbiguousEffectError(
                    "Factory import outcome is unknown and exact slug readback failed"
                )
            try:
                imported_design = _json_body(
                    response, "Factory unknown-import slug readback"
                )
            except (ContractError, EffectError) as exc:
                raise AmbiguousEffectError(
                    "Factory import outcome is unknown and slug readback is invalid"
                ) from exc
        try:
            receipt, observed = self._readback_private(
                client, intent, imported_design, proof
            )
            resolved = self.ledger.resolve_succeeded(
                intent.intent_id,
                receipt,
                {"import": dict(imported_design), "readback": dict(observed)},
            )
        except (ContractError, EffectError, ReceiptError, StateConflict) as exc:
            raise AmbiguousEffectError(
                "Factory import remains unknown; it will not be retried (%s)"
                % _safe_factory_readback_cause(exc)
            ) from exc
        assert resolved.receipt is not None
        return resolved.receipt

    @staticmethod
    def _assert_content_receipt(
        receipt: Receipt,
        intent: EffectIntent,
        imported: Receipt,
    ) -> None:
        receipt.assert_payload(intent.pack_sha256)
        receipt.assert_artifact(intent.product_artifact_sha256)
        if not receipt.is_verified_draft or not _same_factory_identity(imported, receipt):
            raise ReceiptError(
                "Factory content Receipt does not identify the imported draft"
            )
        details = receipt.details
        for name in (
            "release_sha256",
            "playtest_evidence_sha256",
            "handoff_artifact_sha256",
            "product_page_sha256",
            "manual_sha256",
            "factory_content_sha256",
            "effect_request_sha256",
            "factory_content_effect_request_sha256",
            "import_effect_request_sha256",
        ):
            require_sha256(details.get(name), "Factory content Receipt %s" % name)
        expected = {
            "product_id": intent.product_id,
            "release_sha256": intent.release_sha256,
            "playtest_evidence_sha256": intent.playtest_evidence_sha256,
            "handoff_artifact_sha256": intent.handoff_artifact_sha256,
            "product_page_sha256": intent.request.get("product_page_sha256"),
            "manual_sha256": intent.request.get("manual_sha256"),
            "factory_content_sha256": intent.request.get("factory_content_sha256"),
            "factory_content_effect_request_sha256": intent.request_sha256,
            "import_effect_request_sha256": imported.details.get(
                "effect_request_sha256"
            ),
            "effect_request_sha256": intent.request_sha256,
            "effect_idempotency_key": intent.idempotency_key,
            "factory_content_mapping": FACTORY_CONTENT_MAPPING,
            "content_owner": "workshop-manager",
        }
        if any(details.get(name) != value for name, value in expected.items()):
            raise ReceiptError(
                "Factory content Receipt is not bound to the exact page handoff"
            )
        exact_content = details.get("factory_content")
        if (
            not isinstance(exact_content, Mapping)
            or _canonical_sha256(exact_content)
            != intent.request.get("factory_content_sha256")
            or exact_content != intent.request.get("target")
        ):
            raise ReceiptError(
                "Factory content Receipt does not retain its exact rich content"
            )
        _https_url(details.get("page_url"), "Factory page URL")
        _https_url(details.get("cover_url"), "Factory cover URL")

    def _content_receipt(
        self,
        design: Mapping[str, Any],
        intent: EffectIntent,
        imported: Receipt,
        proof: Mapping[str, Any],
        target: Mapping[str, Any],
    ) -> Receipt:
        if _factory_content_state(design) != target:
            raise ReceiptError(
                "Factory readback does not preserve exact Workshop page content"
            )
        observed = _factory_receipt(design, intent, proof)
        observed.assert_owner(intent.request.get("owner_id"))
        if not observed.is_verified_draft or not _same_factory_identity(imported, observed):
            raise ReceiptError(
                "Factory content readback changed the imported draft identity"
            )
        final = Receipt.from_dict(observed.to_dict())
        self._assert_content_receipt(final, intent, imported)
        return final

    def _content_design(self, client: FactoryClient, slug: str) -> Mapping[str, Any]:
        response = client.get_design(slug)
        if response.status != 200:
            raise AmbiguousEffectError(
                "authenticated Factory content readback returned HTTP %s"
                % response.status
            )
        return _json_body(response, "Factory content readback")

    def _ensure_page_content(
        self,
        client: FactoryClient,
        imported: Receipt,
        page: Mapping[str, Any],
        *,
        product_page_sha256: str,
        manual_sha256: str,
    ) -> Receipt:
        cover_url = _https_url(
            imported.details.get("cover_url"), "Factory imported cover URL"
        )
        target = _factory_content_target(page, cover_url)
        target_sha256 = _canonical_sha256(target)
        request = {
            "schema_version": 1,
            "method": "PATCH+PUT",
            "api_origin": _api_origin(DEFAULT_FACTORY_API),
            "paths": [
                "/designs/%s/use-case"
                % urllib.parse.quote(imported.slug, safe=""),
                "/designs/%s/story-blocks"
                % urllib.parse.quote(imported.slug, safe=""),
            ],
            "owner_id": imported.owner_id,
            "design_id": imported.design_id,
            "slug": imported.slug,
            "root_id": imported.root_id,
            "current_history_id": imported.current_history_id,
            "product_page_sha256": require_sha256(
                product_page_sha256, "Factory content product-page sha256"
            ),
            "manual_sha256": require_sha256(
                manual_sha256, "Factory content manual sha256"
            ),
            "factory_content_sha256": target_sha256,
            "target": target,
        }
        intent = self.ledger.prepare(
            kind="factory-content",
            product_id=imported.details.get("product_id"),
            request=request,
            pack_sha256=imported.payload_sha256,
            handoff_artifact_sha256=imported.details.get(
                "handoff_artifact_sha256"
            ),
            product_artifact_sha256=imported.artifact_sha256,
            release_sha256=imported.details.get("release_sha256"),
            playtest_evidence_sha256=imported.details.get(
                "playtest_evidence_sha256"
            ),
        )
        proof = {
            **dict(imported.details),
            "product_page_sha256": product_page_sha256,
            "manual_sha256": manual_sha256,
            "factory_content_sha256": target_sha256,
            "factory_content": target,
            "factory_content_mapping": FACTORY_CONTENT_MAPPING,
            "factory_content_effect_request_sha256": intent.request_sha256,
            "import_effect_request_sha256": imported.details.get(
                "effect_request_sha256"
            ),
            "content_owner": "workshop-manager",
        }
        if intent.state == "succeeded":
            if intent.receipt is None:
                raise StateConflict("completed Factory content write has no Receipt")
            self._assert_content_receipt(intent.receipt, intent, imported)
            return intent.receipt
        if intent.state == "rejected":
            raise EffectError("Factory previously rejected this exact page content")
        if intent.state == "sending":
            intent = self.ledger.strand_as_unknown(
                intent.intent_id, "host exited while Factory page content was sending"
            )
        if intent.state == "unknown":
            try:
                design = self._content_design(client, imported.slug)
                observed_content = _factory_content_state(design)
                partial_target = {
                    "use_case": target["use_case"],
                    "story_blocks": [],
                }
                if observed_content == partial_target and target["story_blocks"]:
                    # The authenticated readback proves the first mutation
                    # happened and the second did not.  Continuing only the
                    # missing story-block mutation is reconciliation of an
                    # exact partial target, not a blind retry of the combined
                    # effect.  Keep the durable intent unknown until a final
                    # authenticated readback proves the whole target.
                    observed_receipt = _factory_receipt(design, intent, proof)
                    observed_receipt.assert_owner(imported.owner_id)
                    if (
                        not observed_receipt.is_verified_draft
                        or not _same_factory_identity(imported, observed_receipt)
                    ):
                        raise ReceiptError(
                            "Factory partial content readback changed the imported draft identity"
                        )
                    response = client.write_story_blocks(
                        imported.slug,
                        target["story_blocks"],
                        intent.idempotency_key + "-story-blocks",
                    )
                    if response.status != 200:
                        raise AmbiguousEffectError(
                            "Factory partial page-content reconciliation did not complete"
                        )
                    written = _json_body(
                        response, "Factory reconciled story_blocks response"
                    )
                    if _factory_content_state(written) != target:
                        raise ReceiptError(
                            "Factory reconciled story_blocks response did not preserve exact content"
                        )
                    design = self._content_design(client, imported.slug)
                elif observed_content != target:
                    raise StateConflict(
                        "Factory page-content outcome is neither the exact target nor its safe partial state"
                    )
                receipt = self._content_receipt(design, intent, imported, proof, target)
                completed = self.ledger.resolve_succeeded(
                    intent.intent_id, receipt, design
                )
            except (ContractError, EffectError, ReceiptError, StateConflict) as exc:
                raise AmbiguousEffectError(
                    "Factory page-content outcome remains unknown; it will not be retried"
                ) from exc
            assert completed.receipt is not None
            return completed.receipt

        preflight = self._content_design(client, imported.slug)
        preflight_receipt = _factory_receipt(preflight, intent, proof)
        preflight_receipt.assert_owner(imported.owner_id)
        if (
            not preflight_receipt.is_verified_draft
            or not _same_factory_identity(imported, preflight_receipt)
        ):
            raise ReceiptError(
                "Factory page-content preflight changed the imported draft identity"
            )
        preflight_content = _factory_content_state(preflight)
        if preflight_content == target:
            receipt = self._content_receipt(
                preflight, intent, imported, proof, target
            )
            completed = self.ledger.resolve_succeeded(
                intent.intent_id, receipt, preflight
            )
            assert completed.receipt is not None
            return completed.receipt
        if preflight_content != {"use_case": None, "story_blocks": []}:
            raise StateConflict(
                "Factory draft already contains different page content; refusing to overwrite it"
            )

        sending = self.ledger.begin(intent.intent_id)
        assert sending.effect_token is not None
        first_value: Optional[Mapping[str, Any]] = None
        second_value: Optional[Mapping[str, Any]] = None
        try:
            first = client.write_use_case(
                imported.slug,
                target["use_case"],
                sending.idempotency_key + "-use-case",
            )
            if first.status != 200:
                summary = first.body.decode("utf-8", "replace")[:500]
                error = "HTTP %s: %s" % (first.status, summary)
                if first.status in PROVEN_NO_EFFECT_STATUSES:
                    self.ledger.mark_rejected(
                        sending.intent_id, sending.effect_token, error
                    )
                    raise EffectError(
                        "Factory rejected exact use_case content with HTTP %s"
                        % first.status
                    )
                self.ledger.mark_unknown(
                    sending.intent_id, sending.effect_token, error
                )
                raise AmbiguousEffectError(
                    "Factory use_case write returned an ambiguous HTTP status"
                )
            first_value = _json_body(first, "Factory use_case write response")
            if _factory_content_state(first_value) != {
                "use_case": target["use_case"],
                "story_blocks": [],
            }:
                raise ReceiptError(
                    "Factory use_case response did not preserve exact content"
                )

            second = client.write_story_blocks(
                imported.slug,
                target["story_blocks"],
                sending.idempotency_key + "-story-blocks",
            )
            if second.status != 200:
                raise AmbiguousEffectError(
                    "Factory page content is only partially applied after story_blocks returned HTTP %s"
                    % second.status
                )
            second_value = _json_body(
                second, "Factory story_blocks write response"
            )
            if _factory_content_state(second_value) != target:
                raise ReceiptError(
                    "Factory story_blocks response did not preserve exact content"
                )
            observed = self._content_design(client, imported.slug)
            receipt = self._content_receipt(
                observed, sending, imported, proof, target
            )
            completed = self.ledger.mark_succeeded(
                sending.intent_id,
                sending.effect_token,
                receipt,
                {
                    "use_case_write": dict(first_value),
                    "story_blocks_write": dict(second_value),
                    "readback": dict(observed),
                },
            )
        except (AmbiguousEffectError, EffectError) as exc:
            current = self.ledger.get(sending.intent_id)
            if current.state == "sending":
                self.ledger.mark_unknown(
                    sending.intent_id,
                    sending.effect_token,
                    "%s: %s" % (type(exc).__name__, exc),
                    response=second_value or first_value,
                )
            if first_value is not None and not isinstance(
                exc, AmbiguousEffectError
            ):
                raise AmbiguousEffectError(
                    "Factory page content is partially applied and requires authenticated reconciliation"
                ) from exc
            raise
        except Exception as exc:
            current = self.ledger.get(sending.intent_id)
            if current.state == "sending":
                self.ledger.mark_unknown(
                    sending.intent_id,
                    sending.effect_token,
                    "Factory page content lacks conclusive exact readback",
                    response=second_value or first_value,
                )
            raise AmbiguousEffectError(
                "Factory page-content outcome is unknown and will not be blindly retried"
            ) from exc
        assert completed.receipt is not None
        return completed.receipt

    @staticmethod
    def _assert_part_colors_receipt(
        receipt: Receipt,
        intent: EffectIntent,
        imported: Receipt,
    ) -> None:
        receipt.assert_payload(intent.pack_sha256)
        receipt.assert_artifact(intent.product_artifact_sha256)
        if not receipt.is_verified_draft or not _same_factory_identity(imported, receipt):
            raise ReceiptError(
                "Factory part-colors Receipt does not identify the imported draft"
            )
        details = receipt.details
        for name in (
            "release_sha256",
            "playtest_evidence_sha256",
            "handoff_artifact_sha256",
            "part_colors_sha256",
            "effect_request_sha256",
            "part_colors_effect_request_sha256",
            "import_effect_request_sha256",
        ):
            require_sha256(details.get(name), "Factory part-colors Receipt %s" % name)
        expected = {
            "product_id": intent.product_id,
            "release_sha256": intent.release_sha256,
            "playtest_evidence_sha256": intent.playtest_evidence_sha256,
            "handoff_artifact_sha256": intent.handoff_artifact_sha256,
            "part_colors_sha256": intent.request.get("part_colors_sha256"),
            "part_colors_effect_request_sha256": intent.request_sha256,
            "import_effect_request_sha256": imported.details.get(
                "effect_request_sha256"
            ),
            "effect_request_sha256": intent.request_sha256,
            "effect_idempotency_key": intent.idempotency_key,
            "factory_part_colors_mapping": FACTORY_PART_COLORS_MAPPING,
            "content_owner": "workshop-manager",
        }
        if any(details.get(name) != value for name, value in expected.items()):
            raise ReceiptError(
                "Factory part-colors Receipt is not bound to the exact sealed colours"
            )
        exact = details.get("part_colors")
        if (
            not isinstance(exact, Mapping)
            or _canonical_sha256(exact) != intent.request.get("part_colors_sha256")
            or exact != intent.request.get("part_colors")
        ):
            raise ReceiptError(
                "Factory part-colors Receipt does not retain its exact sealed colours"
            )

    def _part_colors_receipt(
        self,
        design: Mapping[str, Any],
        intent: EffectIntent,
        imported: Receipt,
        proof: Mapping[str, Any],
        target: Sequence[Mapping[str, Any]],
    ) -> Receipt:
        if _factory_assembly_parts(design) != tuple(target):
            raise ReceiptError(
                "Factory readback does not render the exact sealed part colours"
            )
        observed = _factory_receipt(design, intent, proof)
        observed.assert_owner(imported.owner_id)
        if not observed.is_verified_draft or not _same_factory_identity(imported, observed):
            raise ReceiptError(
                "Factory part-colors readback changed the imported draft identity"
            )
        final = Receipt.from_dict(observed.to_dict())
        self._assert_part_colors_receipt(final, intent, imported)
        return final

    def _ensure_part_colors(
        self,
        client: FactoryClient,
        imported: Receipt,
        part_colors: Mapping[str, str],
    ) -> None:
        """Render the draft in the exact colours Make sealed into its STEP.

        Colour is enrichment of a draft that is already complete, so this owes
        Factory a request only when a sealed colour addresses a mesh Factory
        itself reports.  Once a request is owed it is a durable effect like any
        other: intent first, then one partial merge, then authenticated
        readback.
        """

        if not part_colors:
            return
        preflight = self._content_design(client, imported.slug)
        plan = _part_color_plan(_factory_assembly_parts(preflight), part_colors)
        if plan is None:
            return
        writes, target = plan

        request = {
            "schema_version": 1,
            "method": "PATCH",
            "api_origin": _api_origin(DEFAULT_FACTORY_API),
            "path": "/designs/%s/part-colors"
            % urllib.parse.quote(imported.slug, safe=""),
            "owner_id": imported.owner_id,
            "design_id": imported.design_id,
            "slug": imported.slug,
            "root_id": imported.root_id,
            "current_history_id": imported.current_history_id,
            "part_colors_sha256": _canonical_sha256(dict(part_colors)),
            "part_colors": dict(part_colors),
        }
        intent = self.ledger.prepare(
            kind="factory-part-colors",
            product_id=imported.details.get("product_id"),
            request=request,
            pack_sha256=imported.payload_sha256,
            handoff_artifact_sha256=imported.details.get("handoff_artifact_sha256"),
            product_artifact_sha256=imported.artifact_sha256,
            release_sha256=imported.details.get("release_sha256"),
            playtest_evidence_sha256=imported.details.get(
                "playtest_evidence_sha256"
            ),
        )
        proof = {
            **dict(imported.details),
            "part_colors_sha256": request["part_colors_sha256"],
            "part_colors": dict(part_colors),
            "factory_part_colors_mapping": FACTORY_PART_COLORS_MAPPING,
            "part_colors_effect_request_sha256": intent.request_sha256,
            "import_effect_request_sha256": imported.details.get(
                "effect_request_sha256"
            ),
            "content_owner": "workshop-manager",
        }
        if intent.state == "succeeded":
            if intent.receipt is None:
                raise StateConflict("completed Factory part-colors write has no Receipt")
            self._assert_part_colors_receipt(intent.receipt, intent, imported)
            return
        if intent.state == "rejected":
            raise EffectError("Factory previously rejected these exact part colours")
        if intent.state == "sending":
            intent = self.ledger.strand_as_unknown(
                intent.intent_id, "host exited while Factory part colours were sending"
            )
        if intent.state == "unknown":
            try:
                design = self._content_design(client, imported.slug)
                current = _part_color_plan(_factory_assembly_parts(design), part_colors)
                if current is None or current[0]:
                    raise StateConflict(
                        "Factory part colours are neither unset nor the exact sealed colours"
                    )
                receipt = self._part_colors_receipt(
                    design, intent, imported, proof, current[1]
                )
                self.ledger.resolve_succeeded(intent.intent_id, receipt, design)
            except (ContractError, EffectError, ReceiptError, StateConflict) as exc:
                raise AmbiguousEffectError(
                    "Factory part-colour outcome remains unknown; it will not be retried"
                ) from exc
            return

        if not writes:
            # The authenticated preflight already renders the exact sealed
            # colours. Record the reconciled outcome without a redundant write.
            receipt = self._part_colors_receipt(
                preflight, intent, imported, proof, target
            )
            self.ledger.resolve_succeeded(intent.intent_id, receipt, preflight)
            return

        sending = self.ledger.begin(intent.intent_id)
        assert sending.effect_token is not None
        written: Optional[Mapping[str, Any]] = None
        try:
            response = client.write_part_colors(
                imported.slug, writes, sending.idempotency_key
            )
            if response.status != 200:
                summary = response.body.decode("utf-8", "replace")[:500]
                error = "HTTP %s: %s" % (response.status, summary)
                if response.status in PROVEN_NO_EFFECT_STATUSES:
                    self.ledger.mark_rejected(
                        sending.intent_id, sending.effect_token, error
                    )
                    raise EffectError(
                        "Factory rejected the exact sealed part colours with HTTP %s"
                        % response.status
                    )
                self.ledger.mark_unknown(
                    sending.intent_id, sending.effect_token, error
                )
                raise AmbiguousEffectError(
                    "Factory part-colors write returned an ambiguous HTTP status"
                )
            written = _json_body(response, "Factory part-colors write response")
            if _factory_assembly_parts(written) != tuple(target):
                raise ReceiptError(
                    "Factory part-colors response did not preserve the exact merged colours"
                )
            observed = self._content_design(client, imported.slug)
            receipt = self._part_colors_receipt(
                observed, sending, imported, proof, target
            )
            self.ledger.mark_succeeded(
                sending.intent_id,
                sending.effect_token,
                receipt,
                {"part_colors_write": dict(written), "readback": dict(observed)},
            )
        except (AmbiguousEffectError, EffectError):
            current_state = self.ledger.get(sending.intent_id)
            if current_state.state == "sending":
                self.ledger.mark_unknown(
                    sending.intent_id,
                    sending.effect_token,
                    "Factory part colours lack conclusive exact readback",
                    response=written,
                )
            raise
        except Exception as exc:
            current_state = self.ledger.get(sending.intent_id)
            if current_state.state == "sending":
                self.ledger.mark_unknown(
                    sending.intent_id,
                    sending.effect_token,
                    "Factory part colours lack conclusive exact readback",
                    response=written,
                )
            raise AmbiguousEffectError(
                "Factory part-colour outcome is unknown and will not be blindly retried"
            ) from exc

    def _complete_release_draft(
        self,
        client: FactoryClient,
        imported: Receipt,
        page: Mapping[str, Any],
        *,
        product_page_sha256: str,
        manual_sha256: str,
        part_colors: Mapping[str, str],
    ) -> Receipt:
        if page.get("schema_version") == MAKE_OUTPUT_RELEASE_PRODUCT_SCHEMA_VERSION:
            return imported
        if page.get("schema_version") == LEGACY_RELEASE_PRODUCT_SCHEMA_VERSION:
            draft = self._ensure_page_content(
                client,
                imported,
                page,
                product_page_sha256=product_page_sha256,
                manual_sha256=manual_sha256,
            )
        elif page.get("schema_version") in (
            RELEASE_PRODUCT_SCHEMA_VERSION,
            DIRECT_RELEASE_PRODUCT_SCHEMA_VERSION,
            MAKE_OUTPUT_RELEASE_PRODUCT_SCHEMA_VERSION,
        ):
            draft = imported
        else:
            raise ContractError("Factory Release product schema is unsupported")
        # Colour is the last write on the draft: the shop re-renders the
        # thumbnail from it, and publication reuses the stored colours. The
        # draft Receipt stays the import's own identity; the colour effect
        # keeps its separate durable Receipt in the ledger.
        self._ensure_part_colors(client, imported, part_colors)
        return draft

    def __call__(
        self,
        context: Any,
        sealed_root: Path,
        sealed_manifest: ArtifactManifest,
    ) -> Receipt:
        inputs = _sealed_release_inputs(context, sealed_root, sealed_manifest)
        release_root = inputs["release_root"]
        release_sha256 = inputs["release_sha256"]
        page = inputs["page"]
        page_content = inputs["page_content"]
        manual_content = inputs["manual_content"]
        manual_path = inputs["manual_path"]
        product_artifact_sha256 = inputs["product_artifact_sha256"]
        playtest_sha256 = inputs["playtest_sha256"]
        make_output = inputs["make_output"]
        identity = self.session.login()
        client = FactoryClient(self.session.authenticated_transport)

        previous_import = self.ledger.latest(context.wish.product_id, "factory-import")
        preserve_import_root = make_output and (
            previous_import is None
            or previous_import.request.get("import_root_mapping") == FACTORY_IMPORT_ROOT_MAPPING
        )
        product_facts, handoff, metadata = _release_handoff(
            context, inputs, preserve_import_root=preserve_import_root
        )
        primary = handoff["primary_model"]
        made_root = Path(context.made.artifact_root).resolve(strict=True)
        part_colors = {} if make_output else _sealed_part_colors(made_root, context.made.artifact_manifest)
        if not part_colors and not make_output:
            part_colors = _package_part_colors(
                made_root, context.made.artifact_manifest
            )
        request = {
            "method": "POST",
            "api_origin": _api_origin(DEFAULT_FACTORY_API),
            "path": "/designs/import",
            "filename": "model-handoff.zip",
            "owner_id": identity.owner_id,
            "product_page_sha256": handoff["product_page_sha256"],
            "manual_sha256": handoff["manual_sha256"],
            "metadata": dict(metadata),
        }
        bought_lines = _sealed_bought_lines(context)
        extra_materials = release_extra_materials(context)
        if extra_materials:
            # Bound into the ledger intent, so a retry sends the same costs.
            request["extra_materials"] = extra_materials
        if bought_lines:
            # What each line bills and where its price came from, the board's
            # estimate and its source among them.
            request["bought_parts"] = bought_lines
        piece_count = handoff.get("piece_count")
        if piece_count is not None:
            # A kit's printed pieces (ADR 0104, 2026-11-23), bound like extras.
            request["piece_count"] = piece_count
        if make_output:
            request.pop("manual_sha256")
            request.update(publication_mode=MAKE_OUTPUT_PUBLICATION_MODE,
                           publication_anchor_path=FACTORY_RELEASE_PAGE_PATH,
                           publication_anchor_sha256=handoff["manual_sha256"])
            if preserve_import_root:
                request["import_root_mapping"] = FACTORY_IMPORT_ROOT_MAPPING
        elif manual_path == FACTORY_RELEASE_PDF_MANUAL_PATH:
            request["manual_path"] = manual_path
        intent = self.ledger.prepare(
            kind="factory-import",
            product_id=context.wish.product_id,
            request=request,
            pack_sha256=handoff["pack_sha256"],
            handoff_artifact_sha256=handoff["artifact_sha256"],
            product_artifact_sha256=product_artifact_sha256,
            release_sha256=release_sha256,
            playtest_evidence_sha256=playtest_sha256,
        )
        proof = {
            "product_facts_sha256": handoff["product_facts_sha256"],
            "primary_model_path": primary["path"],
            "primary_model_sha256": primary["sha256"],
            "product_page_sha256": handoff["product_page_sha256"],
            "manual_sha256": handoff["manual_sha256"],
            "content_owner": "workshop-manager",
            **_handoff_proof_details(handoff),
        }
        if make_output:
            proof.pop("manual_sha256")
            proof.update(publication_mode=MAKE_OUTPUT_PUBLICATION_MODE,
                         publication_anchor_path=FACTORY_RELEASE_PAGE_PATH,
                         publication_anchor_sha256=handoff["manual_sha256"])
        elif manual_path == FACTORY_RELEASE_PDF_MANUAL_PATH:
            proof["manual_path"] = manual_path
        if intent.state == "succeeded":
            if intent.receipt is None:
                raise StateConflict("completed Factory import has no Receipt")
            self._assert_private_receipt(intent.receipt, intent)
            return self._complete_release_draft(
                client,
                intent.receipt,
                page,
                product_page_sha256=handoff["product_page_sha256"],
                manual_sha256=handoff["manual_sha256"],
                part_colors=part_colors,
            )
        if intent.state == "rejected":
            raise EffectError("Factory previously rejected this exact model import")
        if intent.state == "sending":
            intent = self.ledger.strand_as_unknown(
                intent.intent_id, "host exited while Factory import was sending"
            )
        if intent.state == "unknown":
            can_repair_root = (
                make_output and not preserve_import_root
                and isinstance(intent.response, Mapping)
            )
            if can_repair_root and self.ledger.latest(intent.product_id, "factory-import-version") is not None:
                imported = self._repair_import_root(client, intent, proof, context, product_facts, page_content, manual_content)
            else:
                try:
                    imported = self._recover_unknown(client, intent, proof)
                except AmbiguousEffectError as exc:
                    if not can_repair_root or not isinstance(exc.__cause__, AmbiguousEffectError) or str(exc.__cause__) != "Factory publication anchor readback returned HTTP 404":
                        raise
                    imported = self._repair_import_root(client, intent, proof, context, product_facts, page_content, manual_content)
            return self._complete_release_draft(
                client,
                imported,
                page,
                product_page_sha256=handoff["product_page_sha256"],
                manual_sha256=handoff["manual_sha256"],
                part_colors=part_colors,
            )

        context.assert_current()
        _assert_sealed_release(release_root, sealed_manifest)
        sending = self.ledger.begin(intent.intent_id)
        assert sending.effect_token is not None
        try:
            response = client.import_model(
                filename="model-handoff.zip",
                content=handoff["content"],
                metadata=metadata,
                idempotency_key=sending.idempotency_key,
                usage=_reportable_usage(context.token_usage),
                extra_materials=intent.request.get("extra_materials") or (),
                piece_count=intent.request.get("piece_count"),
            )
        except Exception as exc:
            self.ledger.mark_unknown(
                sending.intent_id,
                sending.effect_token,
                "%s: %s" % (type(exc).__name__, exc),
            )
            raise AmbiguousEffectError(
                "Factory import outcome is unknown and will not be blindly retried"
            ) from exc
        if response.status != 201:
            summary = response.body.decode("utf-8", "replace")[:500]
            error = "HTTP %s: %s" % (response.status, summary)
            if response.status in FACTORY_IMPORT_PROVEN_NO_EFFECT_STATUSES:
                self.ledger.mark_rejected(
                    sending.intent_id, sending.effect_token, error
                )
                raise EffectError("Factory rejected model import with HTTP %s" % response.status)
            self.ledger.mark_unknown(sending.intent_id, sending.effect_token, error)
            raise AmbiguousEffectError(
                "Factory import returned an ambiguous HTTP status"
            )
        try:
            imported_design = _json_body(response, "Factory import response")
            context.assert_current()
            _assert_sealed_release(release_root, sealed_manifest)
            receipt, observed = self._readback_private(
                client, sending, imported_design, proof
            )
            completed = self.ledger.mark_succeeded(
                sending.intent_id,
                sending.effect_token,
                receipt,
                {"import": dict(imported_design), "readback": dict(observed)},
            )
        except Exception as exc:
            current = self.ledger.get(sending.intent_id)
            if current.state == "sending":
                response_value = imported_design if "imported_design" in locals() else None
                self.ledger.mark_unknown(
                    sending.intent_id,
                    sending.effect_token,
                    "Factory accepted import but exact readback was unavailable (%s)"
                    % _safe_factory_readback_cause(exc),
                    response=response_value,
                )
            raise AmbiguousEffectError(
                "Factory accepted import but exact readback is not proven (%s)"
                % _safe_factory_readback_cause(exc)
            ) from exc
        assert completed.receipt is not None
        return self._complete_release_draft(
            client,
            completed.receipt,
            page,
            product_page_sha256=handoff["product_page_sha256"],
            manual_sha256=handoff["manual_sha256"],
            part_colors=part_colors,
        )


class FactoryPublicTransition:
    """Promote one exact private draft under the Wish's Release authority."""

    def __init__(self, ledger: EffectLedger, session: FactoryAgentSession) -> None:
        if not isinstance(ledger, EffectLedger):
            raise ContractError("Factory public transition requires an EffectLedger")
        if not isinstance(session, FactoryAgentSession):
            raise ContractError("Factory public transition requires an agent session")
        self.ledger = ledger
        self.session = session

    def _public_receipt(
        self,
        design: Mapping[str, Any],
        draft: Receipt,
        intent: EffectIntent,
        owner_id: str,
        client: Optional[FactoryClient] = None,
    ) -> Receipt:
        FactoryPublicTransition._assert_exact_content(design, draft)
        FactoryPublicTransition._assert_exact_category(design, draft)
        details = dict(draft.details)
        if FactoryPublicTransition._is_pdf_first(draft):
            details.update(
                self.session.verify_pdf_manual(
                    design.get("project_url"), draft.details.get("manual_sha256")
                )
            )
        elif FactoryPublicTransition._is_make_output(draft):
            details.update(self.session.verify_publication_anchor(
                design.get("project_url"), draft.details.get("publication_anchor_sha256")
            ))
        receipt = _factory_receipt(design, intent, details)
        receipt.assert_owner(owner_id)
        if not _same_factory_identity(draft, receipt):
            raise ReceiptError("Factory public readback changed the draft identity")
        if not receipt.is_verified_public:
            raise _ListingNotActive("Factory readback does not prove an active public listing")
        return receipt

    def _settled_readback(
        self,
        client: FactoryClient,
        draft: Receipt,
        sending: EffectIntent,
        owner_id: str,
        *,
        accepted: bool,
    ) -> tuple[Mapping[str, Any], Receipt]:
        """Read the listing back, waiting a bounded time on an accepted publish."""

        polls = PUBLICATION_SETTLE_POLLS if accepted else 0
        while True:
            try:
                design = self._design(client, draft.slug)
                return design, self._public_receipt(
                    design, draft, sending, owner_id, client=client
                )
            except (_ListingNotActive, AmbiguousEffectError):
                if polls == 0:
                    raise
            polls -= 1
            self.session.pause(PUBLICATION_SETTLE_INTERVAL_SECONDS)

    @staticmethod
    def _is_make_output(draft: Receipt) -> bool:
        mode = draft.details.get("publication_mode")
        if mode is None:
            return False
        if mode != MAKE_OUTPUT_PUBLICATION_MODE or draft.details.get("publication_anchor_path") != FACTORY_RELEASE_PAGE_PATH:
            raise ReceiptError("Factory draft has an unsupported publication mode")
        return True

    @staticmethod
    def _is_pdf_first(draft: Receipt) -> bool:
        manual_path = draft.details.get("manual_path")
        if manual_path is None:
            return False
        if manual_path != FACTORY_RELEASE_PDF_MANUAL_PATH:
            raise ReceiptError("Factory draft has an unsupported manual path")
        return True

    @staticmethod
    def _assert_exact_content(
        design: Mapping[str, Any], draft: Receipt
    ) -> None:
        if FactoryPublicTransition._is_pdf_first(draft) or FactoryPublicTransition._is_make_output(draft):
            return
        target = draft.details.get("factory_content")
        expected_sha256 = require_sha256(
            draft.details.get("factory_content_sha256"),
            "Factory draft rich-content sha256",
        )
        if (
            not isinstance(target, Mapping)
            or _canonical_sha256(target) != expected_sha256
        ):
            raise ReceiptError(
                "Factory draft does not retain its exact rich-content target"
            )
        if _factory_content_state(design) != target:
            raise StateConflict(
                "Factory page content changed after the exact Workshop handoff"
            )

    @staticmethod
    def _expected_category(draft: Receipt) -> Optional[str]:
        value = draft.details.get("factory_category_slug")
        if value is None:
            # Historical draft receipts did not bind a category. Preserve their
            # original semantics rather than retroactively inventing evidence.
            return None
        if (
            not isinstance(value, str)
            or not value
            or value != value.strip()
            or len(value) > 100
        ):
            raise ReceiptError("Factory draft category is malformed")
        return value

    @staticmethod
    def _assert_exact_category(
        design: Mapping[str, Any], draft: Receipt
    ) -> None:
        expected = FactoryPublicTransition._expected_category(draft)
        if expected is None:
            return
        category = design.get("category")
        if not isinstance(category, Mapping) or category.get("slug") != expected:
            raise StateConflict(
                "Factory category changed after the exact Workshop import"
            )

    @staticmethod
    def _design(client: FactoryClient, slug: str) -> Mapping[str, Any]:
        response = client.get_design(slug)
        if response.status != 200:
            raise AmbiguousEffectError(
                "authenticated Factory readback returned HTTP %s" % response.status
            )
        return _json_body(response, "Factory design readback")

    def publish(self, draft: Receipt) -> Receipt:
        if not isinstance(draft, Receipt) or not draft.is_verified_draft:
            raise ContractError(
                "Factory public transition requires a verified private draft Receipt"
            )
        identity = self.session.login()
        draft.assert_owner(identity.owner_id)
        release_sha256 = require_sha256(
            draft.details.get("release_sha256"), "Factory draft Release sha256"
        )
        playtest_sha256 = require_sha256(
            draft.details.get("playtest_evidence_sha256"),
            "Factory draft Playtest sha256",
        )
        handoff_sha256 = require_sha256(
            draft.details.get("handoff_artifact_sha256"),
            "Factory draft handoff artifact sha256",
        )
        product_page_sha256 = require_sha256(
            draft.details.get("product_page_sha256"),
            "Factory draft product-page sha256",
        )
        make_output = self._is_make_output(draft)
        manual_sha256 = require_sha256(
            draft.details.get("publication_anchor_sha256" if make_output else "manual_sha256"),
            "Factory draft manual sha256",
        )
        pdf_first = self._is_pdf_first(draft)
        factory_content_sha256: Optional[str] = None
        if not pdf_first and not make_output:
            factory_content_sha256 = require_sha256(
                draft.details.get("factory_content_sha256"),
                "Factory draft rich-content sha256",
            )
            if draft.details.get("factory_content_mapping") != FACTORY_CONTENT_MAPPING:
                raise ReceiptError(
                    "Factory draft lacks the exact Workshop rich-content mapping"
                )
            target = draft.details.get("factory_content")
            if (
                not isinstance(target, Mapping)
                or _canonical_sha256(target) != factory_content_sha256
            ):
                raise ReceiptError(
                    "Factory draft lacks its exact Workshop rich-content target"
                )
        product_id = draft.details.get("product_id")
        if not isinstance(product_id, str) or not product_id:
            raise ReceiptError("Factory draft does not identify its Workshop product")
        request = {
            "method": "POST",
            "api_origin": _api_origin(DEFAULT_FACTORY_API),
            "path": "/designs/%s/publish" % urllib.parse.quote(draft.slug, safe=""),
            "owner_id": identity.owner_id,
            "design_id": draft.design_id,
            "slug": draft.slug,
            "root_id": draft.root_id,
            "current_history_id": draft.current_history_id,
            "product_page_sha256": product_page_sha256,
            "manual_sha256": manual_sha256,
        }
        category_slug = self._expected_category(draft)
        if category_slug is not None:
            request["category_slug"] = category_slug
        if make_output:
            request.pop("manual_sha256")
            request.update(publication_mode=MAKE_OUTPUT_PUBLICATION_MODE,
                           publication_anchor_path=FACTORY_RELEASE_PAGE_PATH,
                           publication_anchor_sha256=manual_sha256)
        elif pdf_first:
            request["manual_path"] = FACTORY_RELEASE_PDF_MANUAL_PATH
        else:
            request["factory_content_sha256"] = factory_content_sha256
        intent = self.ledger.prepare(
            kind="factory-publish",
            product_id=product_id,
            request=request,
            pack_sha256=draft.payload_sha256,
            handoff_artifact_sha256=handoff_sha256,
            product_artifact_sha256=draft.artifact_sha256,
            release_sha256=release_sha256,
            playtest_evidence_sha256=playtest_sha256,
        )
        if intent.state == "succeeded":
            if intent.receipt is None or not intent.receipt.is_verified_public:
                raise StateConflict("completed Factory publication has no public Receipt")
            if category_slug is not None and intent.receipt.details.get(
                "factory_category_slug"
            ) != category_slug:
                raise StateConflict(
                    "completed Factory publication lacks exact category evidence"
                )
            return intent.receipt
        if intent.state == "rejected":
            raise EffectError("Factory previously rejected this exact publication")
        if intent.state == "sending":
            intent = self.ledger.strand_as_unknown(
                intent.intent_id, "host exited while Factory publication was sending"
            )

        client = FactoryClient(self.session.authenticated_transport)
        try:
            before_design = self._design(client, draft.slug)
            before = _factory_receipt(before_design, intent, draft.details)
            before.assert_owner(identity.owner_id)
            if not _same_factory_identity(draft, before):
                raise ReceiptError("Factory preflight changed the draft identity")
            self._assert_exact_content(before_design, draft)
            self._assert_exact_category(before_design, draft)
            if pdf_first:
                self.session.verify_pdf_manual(
                    before.project_url, manual_sha256
                )
            elif make_output:
                self.session.verify_publication_anchor(before.project_url, manual_sha256)
        except (ContractError, EffectError, ReceiptError) as exc:
            raise AmbiguousEffectError("Factory publication preflight is unavailable") from exc
        if before.is_verified_public:
            public = self._public_receipt(
                before_design, draft, intent, identity.owner_id, client=client
            )
            completed = self.ledger.resolve_succeeded(
                intent.intent_id, public, before_design
            )
            assert completed.receipt is not None
            return completed.receipt
        if not before.is_verified_draft:
            raise AmbiguousEffectError("Factory preflight does not prove the private draft")
        if intent.state == "unknown":
            raise FactoryPublicationPending(
                "Factory publication remains unknown; a draft readback does not prove absence"
            )

        sending = self.ledger.begin(intent.intent_id)
        assert sending.effect_token is not None
        try:
            response = client.publish(draft.slug, sending.idempotency_key)
        except Exception as exc:
            response = None
            send_error: Optional[Exception] = exc
        else:
            send_error = None
        try:
            after_design, after = self._settled_readback(
                client,
                draft,
                sending,
                identity.owner_id,
                accepted=response is not None and 200 <= response.status < 300,
            )
        except Exception as readback_error:
            if response is not None and response.status in PROVEN_NO_EFFECT_STATUSES:
                self.ledger.mark_rejected(
                    sending.intent_id,
                    sending.effect_token,
                    "Factory rejected publication with HTTP %s" % response.status,
                )
                raise EffectError(
                    "Factory rejected publication with HTTP %s" % response.status
                ) from readback_error
            self.ledger.mark_unknown(
                sending.intent_id,
                sending.effect_token,
                "Factory publication lacks conclusive authenticated readback",
                response=(
                    {"status": response.status}
                    if response is not None
                    else None
                ),
            )
            outcome = (
                FactoryPublicationPending
                if isinstance(readback_error, (_ListingNotActive, AmbiguousEffectError))
                else AmbiguousEffectError
            )
            raise outcome(
                "Factory publication outcome is unknown and will not be blindly retried"
            ) from (send_error or readback_error)
        completed = self.ledger.mark_succeeded(
            sending.intent_id,
            sending.effect_token,
            after,
            after_design,
        )
        assert completed.receipt is not None
        return completed.receipt


__all__ = [
    "DEFAULT_FACTORY_API",
    "MAKE_OUTPUT_PUBLICATION_MODE",
    "FACTORY_RELEASE_PAGE_PATH",
    "FACTORY_CONTENT_MAPPING",
    "FACTORY_COVER_RENDER_PATH",
    "FACTORY_TOY_CATEGORY_SLUG",
    "FactoryAgentCredentials",
    "FactoryAgentIdentity",
    "FactoryAgentSession",
    "FactoryAuthenticationError",
    "FactoryClient",
    "FactoryCredentialRejected",
    "FactoryPublicationPending",
    "FactoryPublicTransition",
    "FactoryReleaseWriter",
    "HttpResponse",
    "PUBLICATION_SETTLE_INTERVAL_SECONDS",
    "PUBLICATION_SETTLE_POLLS",
    "build_release_handoff",
    "factory_credentials_from_environment",
    "urllib_transport",
]
