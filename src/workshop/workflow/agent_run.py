"""Pure host protocol for one native-agent Workshop run.

This module deliberately knows nothing about Codex, prompts, providers, or
outside effects.  It materializes the exact files a native agent may inspect,
checks compact artifact references, and lets only a host-supplied deterministic
gate receipt move the durable lifecycle forward.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import tempfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from types import MappingProxyType
from typing import Any, Callable, Iterable, Mapping, Optional, Sequence

from workshop.artifacts import assert_packable_content
from workshop.artifacts.core import MAX_CAD_FILE_BYTES
from workshop.contributors.extensions import (
    fingerprint_extension_skill,
    load_inventor_extension_bundles,
)
from workshop.contributors.manifest import load_manifest
from workshop.errors import (
    ArtifactError,
    ContractError,
    ManifestError,
    StateConflict,
    TransitionError,
)
from workshop.make.revision import MAKE_INVENT_REVISION_CAPABILITY_PATH
from workshop.make.role_agents import (
    COMPONENT_WORKER,
    MAKE_ROLE_AGENT_NAMES,
    make_role_agent_path,
    parse_make_role_agent_bytes,
)
from workshop._validation import require_sha256
from workshop.make.role_guard import (
    MAKE_ROUND_GUARD_MANAGER_IDS,
    MAKE_ROUND_GUARD_MARKER,
    REVIEWER_BINDING_MANAGER_IDS,
    install_make_round_guard,
    make_round_guard_marker_bytes,
    verify_make_round_guard,
)
from workshop.runtime.agent_projection import (
    CLAUDE_AGENT_DIRECTORY,
    project_agents,
    projected_agent_path,
)
from workshop.runtime.agent_assets import (
    InventorSkillBinding,
    inventor_custom_agent_bytes,
    parse_inventor_custom_agent_bytes,
)
from workshop.runtime.managers import (
    DEFAULT_MANAGER_ID,
    MANAGER_PROJECT_PATH,
    MAX_NATIVE_TURN_SECONDS,
    manager_project_bytes,
    manager_runtime_selection,
    manager_spec,
    parse_manager_project_bytes,
)
from workshop.runtime.project_boundary import (
    PRODUCT_RUN_ROOT_MARKER,
    PRODUCT_RUN_ROOT_MARKER_BYTES,
)
from workshop.wish import Wish
from workshop.wish.design_contract import CAMERA_SCHEMA_VERSION, reference_camera
from workshop.wish.seed import MAX_SEED_FILE_BYTES, MAX_SEED_FILES, MAX_SEED_TOTAL_BYTES
from workshop.wish.contracts import (
    MAX_WISH_REFERENCE_BYTES,
    MAX_WISH_REFERENCE_TOTAL_BYTES,
    WISH_REFERENCES_DIRECTORY,
)
from workshop.workflow.effort import (
    EFFORT_ROUTE_CAPABILITY_PATH,
    workshop_effort,
)

from workshop.workflow.revision import (
    MAX_REVISION_BYTES,
    REVISION_INPUT,
    materialize_revision,
    revision_input,
)

BudgetAuthority = Callable[[Mapping[str, Any]], bool]


def _uses_token_budget(
    payload: Mapping[str, Any], authority: Optional[BudgetAuthority] = None,
) -> bool:
    inputs = payload.get("inputs", ())
    marked = isinstance(inputs, (list, tuple)) and any(
        isinstance(item, Mapping)
        and item.get("path") == ".agents/skills/autonomous-workshop/references/token-budget-v1.md"
        for item in inputs
    )
    return marked or (authority is not None and authority(payload) is True)


AGENT_RUN_STAGES = (
    "wish",
    "match",
    "invent",
    "make",
    "playtest",
    "release",
)
# ``deliver`` existed as a host-only wait checkpoint before Release became the
# terminal Workshop stage.  It remains readable solely so an installed host can
# migrate an existing run after verifying its exact public Release.
_READABLE_AGENT_RUN_STAGES = (*AGENT_RUN_STAGES, "deliver")
AGENT_OUTCOME_STATUSES = ("ready", "waiting", "failed")
MAX_AGENT_OUTCOME_BYTES = 64 * 1024
MAX_AGENT_CHECKPOINT_BYTES = 256 * 1024
# ADR 0100: a run created since then splits its installed inventory into two
# budgets. The domain skill trees (cad, wiki, make-round, ...) grow with every
# resync and get their own 8 MiB; everything else the host materializes (the
# constitution, the autonomous-workshop skill, the Inventor roster, agents and
# host corrections) gets 2 MiB. Wish references, a revision and a seed keep
# their own budgets as before. The run records its domain skill names in the
# checkpoint (``domain_skills``), so verification classifies exactly the
# trees create counted.
MAX_DOMAIN_SKILL_BYTES = 8 * 1024 * 1024
MAX_RUN_OWN_INPUT_BYTES = 2 * 1024 * 1024
# A run created before ADR 0100 keeps the one combined budget it was created
# under; it is also the largest single input file any run may hold.
MAX_AGENT_INPUT_BYTES = 6 * 1024 * 1024
MAX_AGENT_INPUT_FILES = 768
# ADR 0101: files a domain skill vendors that no run reads (the upstream
# cadgen package's own test suite). A new run never receives them; a run that
# already carries some keeps refreshing them, so no older run changes.
RUN_EXCLUDED_DOMAIN_SKILL_PREFIXES: Mapping[str, tuple[str, ...]] = MappingProxyType({
    "cad": ("scripts/packages/cadgen/tests/",),
})


def _run_excluded_domain_path(name: str, relative: str) -> bool:
    return relative.startswith(RUN_EXCLUDED_DOMAIN_SKILL_PREFIXES.get(name, ()))
# ADR 0096: an Approved Proof sealed under seed/ has its own byte budget, so
# its STEP files cannot crowd out the constitution and skills.
SEED_DIRECTORY = "seed"
SEED_APPROVAL_PATH = SEED_DIRECTORY + "/APPROVAL.json"
# The seed's limits (MAX_SEED_FILE_BYTES, MAX_SEED_TOTAL_BYTES,
# MAX_SEED_FILES) are workshop.wish.seed's, which the seal checks too.
# An agent's own artifact is read whole into the host; it keeps the 95 MiB the
# Pack member limit was before that became Factory's 256 MiB (2026-11-30).
MAX_AGENT_ARTIFACT_BYTES = 95 * 1024 * 1024
# A four-round physical-product run may retain several immutable CAD, mesh,
# slicer, and Playtest revisions. Keep a cumulative host budget while allowing
# those bounded revisions to coexist; individual artifacts keep the 95 MiB
# limit above and each gate remains capped at 512 sealed files.
MAX_AGENT_REFERENCED_BYTES = 128 * 1024 * 1024
MAX_AGENT_ARTIFACTS_PER_OUTCOME = 16
MAX_HOST_SEALED_ARTIFACTS_PER_GATE = 512
MAX_AGENT_NEEDS = 16
MAX_AGENT_NEED_CHARS = 1_024
# A turn shorter than this finalizes nothing, so it is refused rather than
# started. The upper bound is the shared launcher ceiling.
MIN_AGENT_TURN_SECONDS = 60
_UNSET_TURN_BOUNDARY = object()
AGENT_RUN_CHECKPOINT_KIND = "autonomous-workshop-agent-run"

_FORWARD_TRANSITIONS = {
    "wish": "match",
    "match": "invent",
    "invent": "make",
    "make": "playtest",
    "playtest": "release",
    "release": "complete",
}
_UPSTREAM_STAGE = {
    "match": "wish",
    "invent": "match",
    "make": "invent",
    "playtest": "make",
    "release": "playtest",
    # Read-only compatibility for checkpoints written by the former
    # Release -> Deliver lifecycle.
    "deliver": "release",
}
_DOWNSTREAM_OF_INVENT = ("make", "playtest", "release")
_DOWNSTREAM_OF_MAKE = ("playtest", "release")
_TERMINAL_RELEASE_MARKER = (
    ".agents/skills/autonomous-workshop/references/release-terminal-v1.md"
)
_DIRECT_RELEASE_MARKER = (
    ".agents/skills/autonomous-workshop/references/direct-release-v1.md"
)
_IDENTIFIER = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,255}$")
HOST_CORRECTIONS_FILE = "host-corrections.jsonl"
_AGENT_SKILL_NAME = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
_KEYED_SECRET = re.compile(
    rb"(?i)(?:password|passwd|api[_-]?key|access[_-]?token|refresh[_-]?token|"
    rb"authorization)\s*[\"']?\s*[:=]\s*[\"']?[^\s,}\"']{4,}"
)
_BEARER_SECRET = re.compile(rb"(?i)\bbearer\s+[A-Za-z0-9._~+/-]{12,}")
_EFFECT_RECEIPT_PATH = re.compile(
    r"(?i)(?:factory|carrier|shipment|manufactur|publication|payment|effect)"
    r"[^/]{0,32}receipt|receipt[^/]{0,32}"
    r"(?:factory|carrier|shipment|manufactur|publication|payment|effect)"
)


def _uses_direct_release(payload: Mapping[str, Any]) -> bool:
    return _DIRECT_RELEASE_MARKER in {
        item["path"] for item in payload["inputs"]
    }


def _uses_effort_routes(payload: Mapping[str, Any]) -> bool:
    return (
        payload.get("schema_version") == 4
        and EFFORT_ROUTE_CAPABILITY_PATH
        in {item["path"] for item in payload["inputs"]}
    )


def _allows_make_invent_revision(payload: Mapping[str, Any]) -> bool:
    """Return whether this exact frozen run includes the repair capability."""

    effort = _run_effort(payload)
    return bool(
        effort is not None
        and effort.includes("invent")
        and MAKE_INVENT_REVISION_CAPABILITY_PATH
        in {item["path"] for item in payload["inputs"]}
    )


def _run_effort(payload: Mapping[str, Any]):
    if not _uses_effort_routes(payload):
        return None
    return workshop_effort(payload.get("effort"))


def _forward_transition(payload: Mapping[str, Any], stage: str) -> str:
    effort = _run_effort(payload)
    if effort is not None:
        return effort.next_stage(stage)
    if stage == "make" and _uses_direct_release(payload):
        return "release"
    return _FORWARD_TRANSITIONS[stage]


def _upstream_stage(payload: Mapping[str, Any], stage: str) -> str:
    effort = _run_effort(payload)
    if effort is not None:
        return effort.previous_stage(stage)
    if stage == "release" and _uses_direct_release(payload):
        return "make"
    return _UPSTREAM_STAGE[stage]


def _canonical_json(value: Any) -> bytes:
    try:
        return json.dumps(
            value,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError, UnicodeError) as exc:
        raise ContractError("agent-run values must be finite JSON") from exc


def _sha256(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


#: The frozen run-root Make options. Schema 1 carries ``check_motion`` alone
#: and means a run may carry nothing forward; schema 2 adds the correction
#: carry policy, written as ``carry_unchanged`` and, by the runs created while
#: the policy was opt-in, as ``quick_fix``. The CAD and make-round tools read
#: all three shapes, so a run started before the policy existed keeps working
#: unchanged and is never silently upgraded.
MAKE_OPTIONS_NAME = "MAKE-OPTIONS.json"
# The references the Make reference sends a run to when they apply. A review
# tool refresh that rewrites references/make.md writes these with it.
MAKE_COMPANION_REFERENCES = (
    "references/make-forge-quest.md",
    "references/make-older-runs.md",
    "references/make-seeded.md",
)
# Host-owned camera-only amendments of a schema 3 Design Contract (ADR 0083).
AMENDMENTS_NAME = "CONTRACT-AMENDMENTS.json"


def _plain_angle(value: Any) -> Any:
    number = float(value)
    return int(number) if number.is_integer() else number


def _make_options_bytes(*, check_motion: bool, carry_unchanged: bool,
                        seed: Optional[Mapping[str, str]] = None) -> bytes:
    """Canonical bytes of the immutable run-root Make options.

    `carry_unchanged` is the correction carry policy: a part whose freshly
    exported STEP is byte-identical to the source archive's may keep that
    archive's component round history and per-part gate reports instead of
    regenerating them.  It is the default for a correction and unavailable to
    a run with no source, so only a `fix` writes schema 2.

    Schema 1 is the pre-policy document and means "carry nothing".  A run that
    cannot carry keeps those exact bytes, so no existing checkpoint hash moves,
    and a run created before the policy existed keeps its original behaviour
    even if its tools are later refreshed -- the skills condition the policy on
    schema 2, which such a run does not have.
    """
    if type(check_motion) is not bool or type(carry_unchanged) is not bool:
        raise ContractError("Make options must be boolean")
    if seed is not None:
        # Schema 3 (ADR 0096): the Approved Proof this run was seeded from.
        # Schema 4 (ADR 0098): with the seeded batch tool the host runs its
        # checks with. A resume rewrites the seed as it froze, so no resume
        # adds or drops the batch.
        # Schema 5 (ADR 0102): with ``review: "approved-proof"``, a visible
        # seed deviation is reviewed against the Approved Proof's render.
        checked = _checked_seed(seed)
        version = 5 if "review" in checked else 4 if "batch" in checked else 3
        payload = {"schema_version": version, "check_motion": check_motion, "seed": checked}
        if carry_unchanged:
            payload["carry_unchanged"] = True
        return json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    if not carry_unchanged:
        payload = {"schema_version": 1, "check_motion": check_motion}
    else:
        payload = {"schema_version": 2, "check_motion": check_motion,
                   "carry_unchanged": True}
    return json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")


#: ADR 0102: a seeded run that froze this reviews a visible seed deviation
#: against the Approved Proof's render, never against a Reference Image.
SEED_REVIEW_APPROVED_PROOF = "approved-proof"


def _checked_seed(seed: Any) -> dict[str, Any]:
    if (not isinstance(seed, Mapping)
            or set(seed) - {"batch", "review"} != {"approval_sha256", "manifest_sha256"}):
        raise ContractError("a seed freezes exactly approval_sha256 and manifest_sha256, and optionally "
                            "batch and review")
    for key in ("approval_sha256", "manifest_sha256"):
        require_sha256(seed[key], "seed sha256")
    checked: dict[str, Any] = {key: seed[key] for key in ("approval_sha256", "manifest_sha256")}
    if "batch" in seed:
        batch = seed["batch"]
        if not isinstance(batch, Mapping) or set(batch) != {"tool_sha256"}:
            raise ContractError("a seed's batch freezes exactly tool_sha256")
        require_sha256(batch["tool_sha256"], "seed batch tool sha256")
        checked["batch"] = {"tool_sha256": batch["tool_sha256"]}
    if "review" in seed:
        # ADR 0102: only with the batch (ADR 0098), and only this value.
        if seed["review"] != SEED_REVIEW_APPROVED_PROOF or "batch" not in seed:
            raise ContractError("a seed's review is %r and needs its batch" % SEED_REVIEW_APPROVED_PROOF)
        checked["review"] = SEED_REVIEW_APPROVED_PROOF
    return {key: checked[key] for key in sorted(checked)}


def frozen_seed_review(run_root: Path) -> Optional[str]:
    """What a seeded run reviews a visible seed deviation against (ADR
    0102): ``"approved-proof"`` for a run that froze it, else None (an
    unseeded run, or one seeded before ADR 0102, which keeps its review
    against the Reference Images)."""

    seed = _frozen_seed(Path(run_root))
    return seed.get("review") if seed is not None else None


def frozen_seed_batch(run_root: Path) -> Optional[dict[str, str]]:
    """The seeded batch a run froze (ADR 0098), or None: an unseeded run, a
    run seeded before ADR 0098, or one whose options cannot be read."""

    seed = _frozen_seed(Path(run_root))
    return dict(seed["batch"]) if seed is not None and "batch" in seed else None


def _frozen_seed(run_root: Path) -> Optional[dict[str, str]]:
    """The Approved Proof frozen into a run's Make options (ADR 0096), or
    None. A resume rewrites the options file with it, so no resume can add
    or drop a seed."""

    path = run_root / MAKE_OPTIONS_NAME
    if path.is_symlink() or not path.is_file():
        return None
    if path.stat().st_size > 1024:
        raise StateConflict("invalid frozen Make options")
    payload = json.loads(path.read_bytes())
    if not isinstance(payload, dict):
        raise StateConflict("invalid frozen Make options")
    if "seed" not in payload:
        return None
    try:
        return _checked_seed(payload["seed"])
    except ContractError as exc:
        raise StateConflict("invalid frozen Make options") from exc


def _seed_inputs(
    seed: Optional[Mapping[str, str]], files: Optional[Mapping[str, bytes]]
) -> list[tuple[PurePosixPath, bytes, int]]:
    """The Approved Proof's files under seed/, checked against the frozen
    approval hash, or no input for an unseeded run."""

    if seed is None and files is None:
        return []
    if seed is None or not isinstance(files, Mapping) or not files:
        raise ContractError("a seeded run needs both its frozen seed and its files")
    frozen = _checked_seed(seed)
    approval = files.get("APPROVAL.json")
    if not isinstance(approval, bytes) or _sha256(approval) != frozen["approval_sha256"]:
        raise ContractError("the seed's APPROVAL.json is not the frozen approval")
    if len(files) > MAX_SEED_FILES:
        raise ContractError("the seed has too many files")
    inputs = []
    total = 0
    for name, content in sorted(files.items()):
        relative = _safe_relative(name, "seed file path")
        if not isinstance(content, bytes) or len(content) > MAX_SEED_FILE_BYTES:
            raise ContractError("seed file is too large or not bytes: %s" % name)
        total += len(content)
        _reject_private_agent_bytes(relative.as_posix(), content)
        inputs.append((PurePosixPath(SEED_DIRECTORY) / relative, content, 0o400))
    if total > MAX_SEED_TOTAL_BYTES:
        raise ContractError("the seed exceeds its byte limit")
    return inputs


def _is_seed_path(path: str) -> bool:
    return path.startswith(SEED_DIRECTORY + "/")


def _frozen_check_motion(run_root: Path) -> bool:
    """The check_motion a run's Make options froze; a rewrite that is not a
    motion reselection keeps it (issue #244)."""

    path = run_root / MAKE_OPTIONS_NAME
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 1024:
        raise StateConflict("invalid frozen Make options")
    payload = json.loads(path.read_bytes())
    if not isinstance(payload, dict) or type(payload.get("check_motion")) is not bool:
        raise StateConflict("invalid frozen Make options")
    return payload["check_motion"]


def _frozen_carry_unchanged(run_root: Path) -> bool:
    """Read the carry policy already frozen into a run, if any.

    A motion-policy rebind on resume rewrites the options file, and it must not
    drop a policy the run was created under: a correction that has already
    carried parts forward cannot have that permission revoked under it.

    `quick_fix` is the original name of this field, written by runs created
    while the policy was opt-in, and it is read as the same choice.
    """
    path = run_root / MAKE_OPTIONS_NAME
    if path.is_symlink() or not path.is_file():
        return False
    if path.stat().st_size > 1024:
        raise StateConflict("invalid frozen Make options")
    payload = json.loads(path.read_bytes())
    if not isinstance(payload, dict):
        raise StateConflict("invalid frozen Make options")
    for key in ("carry_unchanged", "quick_fix"):
        if key in payload:
            value = payload[key]
            if type(value) is not bool:
                raise StateConflict("invalid frozen Make options")
            return value
    return False


def _host_correction_line(record: Mapping[str, Any]) -> bytes:
    if (
        not isinstance(record, Mapping)
        or record.get("kind") != "autonomous-workshop.host-correction"
        or not isinstance(record.get("correction"), str)
    ):
        raise ContractError("host correction record is invalid")
    line = (
        json.dumps(dict(record), sort_keys=True, separators=(",", ":")) + "\n"
    ).encode("utf-8")
    if len(line) > 64 * 1024:
        raise ContractError("host correction record is too large")
    return line


def _identifier(value: Any, label: str) -> str:
    if not isinstance(value, str) or _IDENTIFIER.fullmatch(value) is None:
        raise ContractError("%s must be a bounded identifier" % label)
    return value


def _positive_int(value: Any, label: str, maximum: int) -> int:
    if type(value) is not int or not 1 <= value <= maximum:
        raise ContractError("%s must be an integer from 1 through %d" % (label, maximum))
    return value


def _safe_relative(value: Any, label: str) -> PurePosixPath:
    candidate = PurePosixPath(value) if isinstance(value, str) else PurePosixPath(".")
    if (
        not isinstance(value, str)
        or not value
        or value in (".", "..")
        or "\\" in value
        or candidate.is_absolute()
        or ".." in candidate.parts
        or candidate.as_posix() != value
        or any(ord(character) < 32 or ord(character) == 127 for character in value)
    ):
        raise ContractError("%s must be a safe relative POSIX path" % label)
    return candidate


def _strict_object(pairs: Sequence[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate key")
        result[key] = value
    return result


def _canonical_wish_bytes(value: bytes, product_id: str) -> bytes:
    if not isinstance(value, bytes) or not 1 <= len(value) <= MAX_AGENT_INPUT_BYTES:
        raise ContractError("canonical Wish bytes must be non-empty and bounded")
    try:
        document = json.loads(value.decode("utf-8"), object_pairs_hook=_strict_object)
    except (UnicodeError, ValueError, json.JSONDecodeError) as exc:
        raise ContractError("canonical Wish bytes must contain strict JSON") from exc
    if not isinstance(document, dict) or set(document) - {"references"} != {
        "schema_version",
        "product_id",
        "objective",
        "constraints",
        "context",
    }:
        raise ContractError("canonical Wish fields are invalid")
    try:
        wish = Wish(**document)
    except (ContractError, TypeError, ValueError, UnicodeError) as exc:
        raise ContractError("canonical Wish contract is invalid") from exc
    if wish.product_id != product_id:
        raise ContractError("canonical Wish product_id does not match the agent run")
    canonical = _canonical_json(wish.to_dict())
    if value != canonical:
        raise ContractError("Wish JSON bytes must use the canonical encoding")
    _reject_private_agent_bytes("WISH.json", value)
    return value


def _is_wish_reference_path(path: str) -> bool:
    return path.startswith(WISH_REFERENCES_DIRECTORY + "/")


def _input_budget_refusal(
    entries: Iterable[tuple[str, int]],
    domain_skills: Optional[Sequence[str]],
) -> Optional[str]:
    """Why these input sizes break the run's frozen byte budget, or None.

    Wish references, a revision and a seed have their own budgets and are not
    counted here. ``domain_skills`` is None for a run created before ADR 0100,
    which keeps its one combined budget.
    """

    prefixes = tuple(".agents/skills/%s/" % name for name in domain_skills or ())
    domain_total = 0
    own_total = 0
    for path, size in entries:
        if _is_wish_reference_path(path) or path == REVISION_INPUT or _is_seed_path(path):
            continue
        if prefixes and path.startswith(prefixes):
            domain_total += size
        else:
            own_total += size
    if domain_skills is None:
        if own_total > MAX_AGENT_INPUT_BYTES:
            return "agent run inputs exceed their total byte limit (%d > %d bytes)" % (
                own_total, MAX_AGENT_INPUT_BYTES)
        return None
    if domain_total > MAX_DOMAIN_SKILL_BYTES:
        return ("agent run domain skills exceed their %d MiB byte budget "
                "(%d > %d bytes; ADR 0100)" % (
                    MAX_DOMAIN_SKILL_BYTES // (1024 * 1024), domain_total, MAX_DOMAIN_SKILL_BYTES))
    if own_total > MAX_RUN_OWN_INPUT_BYTES:
        return ("agent run inputs other than domain skills exceed their %d MiB byte budget "
                "(%d > %d bytes; ADR 0100)" % (
                    MAX_RUN_OWN_INPUT_BYTES // (1024 * 1024), own_total, MAX_RUN_OWN_INPUT_BYTES))
    return None


def _checkpoint_domain_skills(payload: Mapping[str, Any]) -> Optional[tuple[str, ...]]:
    """The domain skill names a run froze at creation, or None before ADR 0100."""

    if "domain_skills" not in payload:
        return None
    names = payload["domain_skills"]
    if (
        not isinstance(names, list)
        or names != sorted(set(names))
        or not all(
            isinstance(name, str)
            and _AGENT_SKILL_NAME.fullmatch(name) is not None
            and name != "autonomous-workshop"
            for name in names
        )
    ):
        raise StateConflict("agent run domain skills are invalid")
    return tuple(names)


def _wish_reference_inputs(
    wish_bytes: bytes, files: Optional[Mapping[str, bytes]]
) -> list[tuple[PurePosixPath, bytes, int]]:
    """Pair every reference the Wish declares with its exact bytes, or fail."""

    wish = Wish(**json.loads(wish_bytes.decode("utf-8"), object_pairs_hook=_strict_object))
    provided = {} if files is None else files
    if not isinstance(provided, Mapping):
        raise ContractError("Wish reference files must map reference names to bytes")
    declared = {reference.name: reference for reference in wish.references}
    if set(provided) != set(declared):
        raise ContractError(
            "Wish reference files must match the references the Wish declares"
        )
    inputs: list[tuple[PurePosixPath, bytes, int]] = []
    for reference in wish.references:
        content = provided[reference.name]
        if (
            not isinstance(content, bytes)
            or len(content) != reference.size
            or _sha256(content) != reference.sha256
        ):
            raise ContractError(
                "Wish reference bytes differ from the Wish: %s" % reference.name
            )
        relative = PurePosixPath(reference.path)
        _reject_private_agent_bytes(relative.as_posix(), content)
        inputs.append((relative, content, 0o400))
    return inputs


def _verify_wish_reference_inputs(
    input_content: Mapping[str, bytes], observed_paths: Sequence[str]
) -> None:
    """Every declared reference is present and nothing undeclared rides along."""

    try:
        wish = Wish(
            **json.loads(
                input_content["WISH.json"].decode("utf-8"),
                object_pairs_hook=_strict_object,
            )
        )
    except (KeyError, UnicodeError, ValueError, TypeError, ContractError) as exc:
        raise StateConflict("agent run Wish input is invalid") from exc
    declared = {reference.path: reference for reference in wish.references}
    observed = {path for path in observed_paths if _is_wish_reference_path(path)}
    if observed != set(declared):
        raise StateConflict("agent run Wish references differ from the Wish")
    for path, reference in declared.items():
        content = input_content[path]
        if len(content) != reference.size or _sha256(content) != reference.sha256:
            raise StateConflict("agent run Wish reference bytes changed: %s" % reference.name)


def _reject_private_agent_bytes(path: str, content: bytes) -> None:
    try:
        assert_packable_content(path, content)
    except ArtifactError:
        raise
    if _KEYED_SECRET.search(content) or _BEARER_SECRET.search(content):
        raise ArtifactError("agent artifact contains credential-shaped content")
    if _EFFECT_RECEIPT_PATH.search(PurePosixPath(path).name):
        raise ArtifactError("outside-effect receipts must not be agent artifacts")


def _read_regular(path: Path, label: str, maximum: Optional[int]) -> bytes:
    try:
        expected = path.lstat()
    except OSError as exc:
        raise ArtifactError("%s is unavailable" % label) from exc
    if path.is_symlink() or not stat.S_ISREG(expected.st_mode):
        raise ArtifactError("%s must be a regular file" % label)
    if expected.st_size < 0 or (maximum is not None and expected.st_size > maximum):
        raise ArtifactError("%s exceeds its byte limit" % label)
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        descriptor = os.open(str(path), flags)
    except OSError as exc:
        raise ArtifactError("%s cannot be opened safely" % label) from exc
    try:
        opened = os.fstat(descriptor)
        if (
            not stat.S_ISREG(opened.st_mode)
            or (opened.st_dev, opened.st_ino) != (expected.st_dev, expected.st_ino)
        ):
            raise ArtifactError("%s changed while opening" % label)
        chunks = []
        read_limit = opened.st_size if maximum is None else maximum
        remaining = read_limit + 1
        while remaining:
            chunk = os.read(descriptor, min(1024 * 1024, remaining))
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
        content = b"".join(chunks)
        if len(content) > read_limit or os.read(descriptor, 1):
            raise ArtifactError("%s exceeds its byte limit" % label)
        after = os.fstat(descriptor)
        if (
            after.st_size != opened.st_size
            or after.st_mtime_ns != opened.st_mtime_ns
            or (after.st_dev, after.st_ino) != (opened.st_dev, opened.st_ino)
        ):
            raise ArtifactError("%s changed while reading" % label)
        return content
    finally:
        os.close(descriptor)


def _source_tree_files(
    root: Path,
    *,
    label: str,
) -> tuple[tuple[PurePosixPath, bytes, int], ...]:
    """Snapshot one exact, real input tree without following links.

    Product-run skills may contain executable deterministic tools.  Their
    executable bit is normalized to ``0500`` and bound into the immutable
    input manifest; every other file is materialized ``0400``.
    """

    try:
        requested = Path(root)
    except TypeError as exc:
        raise ContractError("%s must be path-like" % label) from exc
    if not requested.is_absolute() or requested.is_symlink():
        raise ContractError("%s must be an absolute real directory" % label)
    try:
        resolved = requested.resolve(strict=True)
    except OSError as exc:
        raise ArtifactError("%s is unavailable" % label) from exc
    if requested != resolved or not requested.is_dir():
        raise ArtifactError("%s must be an absolute real directory" % label)

    files: list[tuple[PurePosixPath, bytes, int]] = []
    for directory, dirnames, filenames in os.walk(str(requested), followlinks=False):
        base = Path(directory)
        dirnames[:] = [
            dirname
            for dirname in dirnames
            if dirname not in ("__pycache__", ".git")
        ]
        for dirname in tuple(dirnames):
            if (base / dirname).is_symlink():
                raise ArtifactError("%s contains a symlink" % label)
        for filename in sorted(filenames):
            if filename == ".DS_Store" or filename.endswith((".pyc", ".pyo")):
                continue
            source = base / filename
            if source.is_symlink():
                raise ArtifactError("%s contains a symlink" % label)
            relative = PurePosixPath(source.relative_to(requested).as_posix())
            _safe_relative(relative.as_posix(), "%s path" % label)
            try:
                source_mode = stat.S_IMODE(source.lstat().st_mode)
            except OSError as exc:
                raise ArtifactError("%s entry is unavailable" % label) from exc
            mode = 0o500 if source_mode & 0o111 else 0o400
            files.append(
                (
                    relative,
                    _read_regular(source, "%s file" % label, MAX_AGENT_INPUT_BYTES),
                    mode,
                )
            )
    files.sort(key=lambda item: item[0].as_posix())
    return tuple(files)


def _read_relative_regular(
    root: Path, relative: PurePosixPath, maximum: Optional[int] = None
) -> tuple[bytes, int]:
    """A regular file under ``root``, up to ``maximum`` bytes (by default
    the agent artifact limit as it is when called)."""
    if maximum is None:
        maximum = MAX_AGENT_ARTIFACT_BYTES
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    directory_flags = flags | getattr(os, "O_DIRECTORY", 0)
    descriptor: Optional[int] = None
    directory: Optional[int] = None
    try:
        directory = os.open(str(root), directory_flags)
        for part in relative.parts[:-1]:
            child = os.open(part, directory_flags, dir_fd=directory)
            os.close(directory)
            directory = child
        descriptor = os.open(relative.parts[-1], flags, dir_fd=directory)
        opened = os.fstat(descriptor)
        if not stat.S_ISREG(opened.st_mode):
            raise ArtifactError("agent artifact must be a regular file")
        if not 0 <= opened.st_size <= maximum:
            raise ArtifactError("agent artifact exceeds its byte limit")
        chunks: list[bytes] = []
        length = 0
        while length <= maximum:
            chunk = os.read(
                descriptor,
                min(1024 * 1024, maximum + 1 - length),
            )
            if not chunk:
                break
            chunks.append(chunk)
            length += len(chunk)
        content = b"".join(chunks)
        if len(content) > maximum or os.read(descriptor, 1):
            raise ArtifactError("agent artifact exceeds its byte limit")
        after = os.fstat(descriptor)
        if (
            after.st_size != opened.st_size
            or after.st_mtime_ns != opened.st_mtime_ns
            or (after.st_dev, after.st_ino) != (opened.st_dev, opened.st_ino)
        ):
            raise ArtifactError("agent artifact changed while reading")
        return content, opened.st_size
    except OSError as exc:
        raise ArtifactError(
            "agent artifact cannot be opened without following links: %s"
            % relative.as_posix()
        ) from exc
    finally:
        if descriptor is not None:
            os.close(descriptor)
        if directory is not None:
            os.close(directory)


def _atomic_private_write(path: Path, content: bytes) -> None:
    descriptor, temporary_name = tempfile.mkstemp(prefix=".%s." % path.name, dir=path.parent)
    temporary = Path(temporary_name)
    try:
        os.fchmod(descriptor, 0o600)
        written = 0
        while written < len(content):
            written += os.write(descriptor, content[written:])
        os.fsync(descriptor)
        os.close(descriptor)
        descriptor = -1
        os.replace(temporary, path)
        parent = os.open(str(path.parent), os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
        try:
            os.fsync(parent)
        finally:
            os.close(parent)
    finally:
        if descriptor >= 0:
            os.close(descriptor)
        try:
            temporary.unlink()
        except FileNotFoundError:
            pass


@dataclass(frozen=True)
class AgentArtifact:
    """One bounded, exact file left by the native agent."""

    path: str
    sha256: str

    def __post_init__(self) -> None:
        _safe_relative(self.path, "agent artifact path")
        require_sha256(self.sha256, "agent artifact sha256")

    def to_dict(self) -> dict[str, str]:
        return {"path": self.path, "sha256": self.sha256}

    @classmethod
    def from_mapping(cls, value: Any) -> "AgentArtifact":
        if not isinstance(value, Mapping) or set(value) != {"path", "sha256"}:
            raise ContractError("agent artifact fields are invalid")
        return cls(path=value["path"], sha256=value["sha256"])


@dataclass(frozen=True)
class AgentOutcome:
    """Compact, untrusted stage result proposed by the native agent."""

    stage: str
    status: str
    artifacts: tuple[AgentArtifact, ...] = ()
    needs: tuple[str, ...] = ()
    proposed_transition: Optional[str] = None
    schema_version: int = 1

    def __post_init__(self) -> None:
        object.__setattr__(self, "artifacts", tuple(self.artifacts))
        object.__setattr__(self, "needs", tuple(self.needs))
        if type(self.schema_version) is not int or self.schema_version != 1:
            raise ContractError("agent outcome schema_version must be 1")
        if self.stage not in AGENT_RUN_STAGES:
            raise ContractError("agent outcome stage is invalid")
        if self.status not in AGENT_OUTCOME_STATUSES:
            raise ContractError("agent outcome status is invalid")
        if not 0 <= len(self.artifacts) <= MAX_AGENT_ARTIFACTS_PER_OUTCOME:
            raise ContractError("agent outcome has too many artifact references")
        if not all(isinstance(item, AgentArtifact) for item in self.artifacts):
            raise ContractError("agent outcome artifacts must be AgentArtifact values")
        if len({item.path for item in self.artifacts}) != len(self.artifacts):
            raise ContractError("agent outcome artifact paths must be unique")
        for artifact in self.artifacts:
            parts = _safe_relative(artifact.path, "agent artifact path").parts
            if len(parts) < 3 or parts[:2] != ("artifacts", self.stage):
                raise ContractError(
                    "agent artifact paths must live under artifacts/%s" % self.stage
                )
        if not 0 <= len(self.needs) <= MAX_AGENT_NEEDS:
            raise ContractError("agent outcome has too many needs")
        for need in self.needs:
            if (
                not isinstance(need, str)
                or not need.strip()
                or len(need) > MAX_AGENT_NEED_CHARS
                or any(ord(character) < 32 or ord(character) == 127 for character in need)
            ):
                raise ContractError("agent outcome needs must be bounded text")
        if len(set(self.needs)) != len(self.needs):
            raise ContractError("agent outcome needs must be unique")
        if self.proposed_transition is not None and self.proposed_transition not in (
            *AGENT_RUN_STAGES,
            "complete",
            # A frozen pre-terminal-Release finalizer proposes this value.  It
            # is accepted only for a Release outcome and immediately migrated
            # by the native host; no new Deliver work is created.
            "deliver",
        ):
            raise ContractError("agent proposed transition is invalid")
        if self.status == "ready":
            if not self.artifacts or self.needs or self.proposed_transition is None:
                raise ContractError(
                    "a ready agent outcome needs artifacts and one transition, not needs"
                )
        elif self.proposed_transition is not None or not self.needs:
            raise ContractError(
                "waiting and failed agent outcomes need a reason and cannot transition"
            )
        encoded = _canonical_json(self.to_dict())
        if len(encoded) > MAX_AGENT_OUTCOME_BYTES:
            raise ContractError("agent outcome exceeds its byte limit")
        _reject_private_agent_bytes("agent-outcome.json", encoded)

    @property
    def sha256(self) -> str:
        return _sha256(_canonical_json(self.to_dict()))

    @property
    def primary_artifact(self) -> Optional[AgentArtifact]:
        return self.artifacts[0] if self.artifacts else None

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "stage": self.stage,
            "status": self.status,
            "artifacts": [item.to_dict() for item in self.artifacts],
            "needs": list(self.needs),
            "proposed_transition": self.proposed_transition,
        }

    @classmethod
    def from_mapping(cls, value: Any) -> "AgentOutcome":
        expected = {
            "schema_version",
            "stage",
            "status",
            "artifacts",
            "needs",
            "proposed_transition",
        }
        if not isinstance(value, Mapping) or set(value) != expected:
            raise ContractError("agent outcome fields are invalid")
        artifacts = value["artifacts"]
        needs = value["needs"]
        if isinstance(artifacts, (str, bytes)) or not isinstance(artifacts, Sequence):
            raise ContractError("agent outcome artifacts must be an array")
        if isinstance(needs, (str, bytes)) or not isinstance(needs, Sequence):
            raise ContractError("agent outcome needs must be an array")
        return cls(
            schema_version=value["schema_version"],
            stage=value["stage"],
            status=value["status"],
            artifacts=tuple(AgentArtifact.from_mapping(item) for item in artifacts),
            needs=tuple(needs),
            proposed_transition=value["proposed_transition"],
        )


@dataclass(frozen=True)
class DeterministicGateReceipt:
    """Host-created gate result bound to one exact agent outcome and input."""

    stage: str
    gate_id: str
    passed: bool
    subject_sha256: str
    outcome_sha256: str
    evidence_sha256: str
    schema_version: int = 1

    def __post_init__(self) -> None:
        if type(self.schema_version) is not int or self.schema_version != 1:
            raise ContractError("deterministic gate schema_version must be 1")
        if self.stage not in AGENT_RUN_STAGES:
            raise ContractError("deterministic gate stage is invalid")
        _identifier(self.gate_id, "deterministic gate id")
        if type(self.passed) is not bool:
            raise ContractError("deterministic gate passed must be boolean")
        require_sha256(self.subject_sha256, "deterministic gate subject sha256")
        require_sha256(self.outcome_sha256, "deterministic gate outcome sha256")
        require_sha256(self.evidence_sha256, "deterministic gate evidence sha256")

    @property
    def sha256(self) -> str:
        return _sha256(_canonical_json(self.to_dict()))

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "stage": self.stage,
            "gate_id": self.gate_id,
            "passed": self.passed,
            "subject_sha256": self.subject_sha256,
            "outcome_sha256": self.outcome_sha256,
            "evidence_sha256": self.evidence_sha256,
        }


@dataclass(frozen=True)
class AgentRunCheckpoint:
    """Redacted view of the authoritative host checkpoint."""

    product_id: str
    stage: str
    status: str
    revision: int
    round_index: int
    max_rounds: int
    wish_sha256: str
    run_root_sha256: str
    host_state_root_sha256: str
    checkpoint_sha256: str
    input_sha256s: Mapping[str, str]
    inventor_roster: tuple[Mapping[str, Any], ...]
    stage_artifacts: Mapping[str, tuple[AgentArtifact, ...]]
    invalidated_stages: tuple[str, ...]
    effort: Optional[str] = None
    manager_id: str = DEFAULT_MANAGER_ID
    manager_model: Optional[str] = None
    manager_reasoning_effort: Optional[str] = None
    needs: tuple[str, ...] = ()
    token_budgeted: bool = False  # Derived host authority, not an immutable input.
    # An operator-selected native turn boundary, frozen for the whole run.
    # ``turn_untimed`` removes the host wall clock; ``turn_seconds`` replaces it
    # with an exact number. Neither set means the run keeps its frozen policy.
    turn_seconds: Optional[int] = None
    turn_untimed: bool = False
    # The sha256 of the make_round guard hook sealed in host state (ADR 0080);
    # None for a run created without one.
    make_round_guard_sha256: Optional[str] = None
    # Whether Make acceptance binds each Component Review to one proven
    # Component Reviewer (issue #77); frozen at creation, False for older runs.
    component_reviewer_binding: bool = False

    @property
    def complete(self) -> bool:
        return self.status == "complete"


class AgentRun:
    """Trusted host state machine for one native-agent-led Workshop run."""

    def __init__(
        self,
        run_root: Path,
        host_state_root: Path,
        checkpoint_sha256: str,
        *, budget_authority: Optional[BudgetAuthority] = None,
    ) -> None:
        self.run_root = run_root
        self.host_state_root = host_state_root
        self._checkpoint_path = host_state_root / "agent-run.json"
        self._expected_checkpoint_sha256 = checkpoint_sha256
        self._budget_authority = budget_authority

    @classmethod
    def create(
        cls,
        run_root: Path,
        host_state_root: Path,
        *,
        product_id: str,
        wish_bytes: bytes,
        product_run_constitution_source: Path,
        skill_root: Path,
        domain_skill_roots: Optional[Mapping[str, Path]] = None,
        inventor_source_root: Optional[Path] = None,
        required_inventor_id: Optional[str] = None,
        max_rounds: int = 4,
        effort: Optional[str] = None,
        manager_id: str = DEFAULT_MANAGER_ID,
        manager_model: Optional[str] = None,
        manager_reasoning_effort: Optional[str] = None,
        turn_seconds: Optional[int] = None,
        turn_untimed: bool = False,
        check_motion: bool = False,
        carry_unchanged: bool = False,
        wish_reference_files: Optional[Mapping[str, bytes]] = None,
        revision_snapshot: Optional[bytes] = None,
        make_role_agents: Optional[Mapping[str, bytes]] = None,
        make_round_guard: bool = False,
        seed: Optional[Mapping[str, str]] = None,
        seed_files: Optional[Mapping[str, bytes]] = None,
    ) -> "AgentRun":
        if type(check_motion) is not bool:
            raise ContractError("agent run check_motion must be boolean")
        if type(make_round_guard) is not bool:
            raise ContractError("agent run make_round_guard must be boolean")
        # The fixed Make roles (ADR 0077) sit beside the Inventor roster in
        # ``.codex/agents``. A run created without them keeps the roster-only
        # directory it always had.
        if make_role_agents is None:
            make_role_agents = {}
        if not isinstance(make_role_agents, Mapping):
            raise ContractError("Make role agents must be a mapping")
        role_agent_files: list[tuple[PurePosixPath, bytes, int]] = []
        for role_name, role_bytes in sorted(make_role_agents.items()):
            parse_make_role_agent_bytes(role_name, role_bytes)
            role_agent_files.append(
                (PurePosixPath(make_role_agent_path(role_name)), role_bytes, 0o400)
            )
        # The guard (ADR 0080) admits Component rounds only from the Component
        # Worker, so it needs that role and a runtime whose hooks name it.
        if make_round_guard and COMPONENT_WORKER not in make_role_agents:
            raise ContractError(
                "the make_round guard needs the Component Worker role agent"
            )
        if type(carry_unchanged) is not bool:
            raise ContractError("agent run carry_unchanged must be boolean")
        if carry_unchanged and revision_snapshot is None:
            # The policy's whole soundness argument is that a sealed source
            # archive already carries per-part hashes and gate reports to
            # carry forward. A run with nothing to diff against has none.
            raise ContractError("carry_unchanged requires a revision source")
        _identifier(product_id, "agent run product_id")
        _positive_int(max_rounds, "agent run max_rounds", 100)
        if type(turn_untimed) is not bool:
            raise ContractError("agent run turn_untimed must be boolean")
        if turn_untimed and turn_seconds is not None:
            raise ContractError(
                "agent run turn boundary is either untimed or an exact number"
            )
        if turn_seconds is not None and (
            type(turn_seconds) is not int
            or not MIN_AGENT_TURN_SECONDS <= turn_seconds <= MAX_NATIVE_TURN_SECONDS
        ):
            raise ContractError(
                "agent run turn_seconds must be from %d to %d"
                % (MIN_AGENT_TURN_SECONDS, MAX_NATIVE_TURN_SECONDS)
            )
        selected_effort = workshop_effort(effort) if effort is not None else None
        selected_runtime = manager_runtime_selection(
            manager_id,
            model=manager_model,
            reasoning_effort=manager_reasoning_effort,
        )
        selected_manager = selected_runtime.spec
        if make_round_guard and selected_manager.manager_id not in MAKE_ROUND_GUARD_MANAGER_IDS:
            raise ContractError(
                "the make_round guard needs a Codex or Claude Code Workshop Manager"
            )
        if required_inventor_id is not None and (
            not isinstance(required_inventor_id, str)
            or _AGENT_SKILL_NAME.fullmatch(required_inventor_id) is None
        ):
            raise ContractError(
                "required Inventor id must be a lowercase hyphenated id"
            )
        if required_inventor_id is not None and inventor_source_root is None:
            raise ContractError(
                "required Inventor id needs an Inventor source root"
            )
        wish_bytes = _canonical_wish_bytes(wish_bytes, product_id)
        wish_reference_inputs = _wish_reference_inputs(wish_bytes, wish_reference_files)
        revision_inputs = revision_input(wish_bytes, revision_snapshot)
        try:
            requested = Path(run_root)
        except TypeError as exc:
            raise ContractError("agent run root must be path-like") from exc
        if not requested.is_absolute():
            raise ContractError("agent run root must be absolute")
        try:
            parent = requested.parent.resolve(strict=True)
        except OSError as exc:
            raise ContractError("agent run parent must already exist") from exc
        selected = parent / requested.name
        if requested != selected:
            raise ContractError("agent run root must be an absolute canonical path")
        try:
            requested_host = Path(host_state_root)
        except TypeError as exc:
            raise ContractError("agent host-state root must be path-like") from exc
        if not requested_host.is_absolute():
            raise ContractError("agent host-state root must be absolute")
        try:
            host_parent = requested_host.parent.resolve(strict=True)
        except OSError as exc:
            raise ContractError("agent host-state parent must already exist") from exc
        selected_host = host_parent / requested_host.name
        if requested_host != selected_host:
            raise ContractError("agent host-state root must be an absolute canonical path")
        if (
            selected == selected_host
            or selected in selected_host.parents
            or selected_host in selected.parents
        ):
            raise ContractError(
                "agent run and host-state roots must not overlap"
            )
        try:
            constitution = Path(product_run_constitution_source)
        except TypeError as exc:
            raise ContractError(
                "product-run constitution source must be path-like"
            ) from exc
        if (
            not constitution.is_absolute()
            or constitution.parts[-3:] != (".agents", "product-run", "AGENTS.md")
        ):
            raise ContractError(
                "product-run constitution source must be the explicit "
                ".agents/product-run/AGENTS.md file"
            )
        try:
            resolved_constitution = constitution.resolve(strict=True)
        except OSError as exc:
            raise ArtifactError("product-run constitution source is unavailable") from exc
        if resolved_constitution != constitution:
            raise ContractError(
                "product-run constitution source must not contain symlinks"
            )
        constitution_bytes = _read_regular(
            constitution, "product-run constitution source", MAX_AGENT_INPUT_BYTES
        )
        _reject_private_agent_bytes("AGENTS.md", constitution_bytes)
        skill_files = _source_tree_files(
            skill_root, label="source autonomous-workshop skill"
        )
        if not any(relative.as_posix() == "SKILL.md" for relative, _, _ in skill_files):
            raise ArtifactError("source autonomous-workshop skill lacks SKILL.md")
        for relative, content, _ in skill_files:
            _reject_private_agent_bytes(
                ".agents/skills/autonomous-workshop/%s" % relative.as_posix(),
                content,
            )
        effort_capable = any(
            (
                PurePosixPath(".agents/skills/autonomous-workshop") / relative
            ).as_posix()
            == EFFORT_ROUTE_CAPABILITY_PATH
            for relative, _, _ in skill_files
        )
        if not effort_capable and selected_effort is not None:
            raise ContractError(
                "selected Workshop effort requires the materialized effort-route capability"
            )

        domain_files: list[tuple[PurePosixPath, bytes, int]] = []
        selected_domain_skills = domain_skill_roots or {}
        if not isinstance(selected_domain_skills, Mapping):
            raise ContractError("domain skill roots must be a mapping")
        for name, source_root in sorted(selected_domain_skills.items()):
            if (
                not isinstance(name, str)
                or _AGENT_SKILL_NAME.fullmatch(name) is None
                or name == "autonomous-workshop"
            ):
                raise ContractError("domain skill name is invalid")
            files = _source_tree_files(
                source_root, label="source %s skill" % name
            )
            if not any(relative.as_posix() == "SKILL.md" for relative, _, _ in files):
                raise ArtifactError("source %s skill lacks SKILL.md" % name)
            target = PurePosixPath(".agents/skills") / name
            for relative, content, mode in files:
                if _run_excluded_domain_path(name, relative.as_posix()):
                    continue
                destination = target / relative
                _reject_private_agent_bytes(destination.as_posix(), content)
                domain_files.append((destination, content, mode))

        inventor_skill_files: list[tuple[PurePosixPath, bytes, int]] = []
        inventor_agent_files: list[tuple[PurePosixPath, bytes, int]] = []
        inventor_roster: list[dict[str, Any]] = []
        if inventor_source_root is not None:
            try:
                requested_inventors = Path(inventor_source_root)
            except TypeError as exc:
                raise ContractError("Inventor source root must be path-like") from exc
            if not requested_inventors.is_absolute() or requested_inventors.is_symlink():
                raise ContractError(
                    "Inventor source root must be an absolute real directory"
                )
            try:
                resolved_inventors = requested_inventors.resolve(strict=True)
            except OSError as exc:
                raise ArtifactError("Inventor source root is unavailable") from exc
            if (
                resolved_inventors != requested_inventors
                or not requested_inventors.is_dir()
            ):
                raise ArtifactError("Inventor source root must be a real directory")
            try:
                entries = sorted(
                    requested_inventors.iterdir(), key=lambda item: item.name
                )
            except OSError as exc:
                raise ArtifactError("Inventor source root cannot be listed") from exc
            for entry in entries:
                if entry.is_symlink():
                    raise ArtifactError("Inventor source root contains a symlink")
                if not entry.is_dir():
                    continue
                if _AGENT_SKILL_NAME.fullmatch(entry.name) is None:
                    raise ArtifactError("Inventor id is not a safe path name")
                if (
                    required_inventor_id is not None
                    and entry.name != required_inventor_id
                ):
                    continue
                manifest_path = entry / "inventor.json"
                taste_path = entry / "TASTE.md"
                if not manifest_path.is_file() or not taste_path.is_file():
                    raise ArtifactError(
                        "Inventor source must contain inventor.json and TASTE.md"
                    )
                manifest = _read_regular(
                    manifest_path, "inventor manifest", MAX_AGENT_INPUT_BYTES
                )
                taste = _read_regular(taste_path, "inventor Taste", MAX_AGENT_INPUT_BYTES)
                try:
                    manifest_value = json.loads(
                        manifest.decode("utf-8"), object_pairs_hook=_strict_object
                    )
                except (UnicodeError, ValueError, json.JSONDecodeError) as exc:
                    raise ArtifactError("inventor manifest must be strict JSON") from exc
                if (
                    not isinstance(manifest_value, Mapping)
                    or manifest_value.get("id") != entry.name
                ):
                    raise ArtifactError("inventor manifest id differs from its folder")
                try:
                    inventor_manifest = load_manifest(manifest_path)
                    if inventor_manifest.schema_version != 8:
                        raise ArtifactError(
                            "Inventor source requires schema_version 8"
                        )
                    bundles = load_inventor_extension_bundles(inventor_manifest)
                except ManifestError as exc:
                    raise ArtifactError(
                        "Inventor schema_version 8 skill inventory is invalid"
                    ) from exc
                if not bundles:
                    raise ArtifactError(
                        "Inventor source declares no Codex skill"
                    )
                skills = tuple(
                    InventorSkillBinding(
                        name=bundle.extension.name,
                        path=bundle.extension.path,
                        artifact_sha256=bundle.extension.artifact_sha256,
                    )
                    for bundle in bundles
                )
                agent_definition = inventor_custom_agent_bytes(
                    entry.name,
                    manifest,
                    taste,
                    skills=skills,
                )
                agent_destination = (
                    PurePosixPath(".codex/agents") / (entry.name + ".toml")
                )
                _reject_private_agent_bytes(
                    agent_destination.as_posix(), agent_definition
                )
                inventor_agent_files.append(
                    (agent_destination, agent_definition, 0o400)
                )
                binding = parse_inventor_custom_agent_bytes(agent_definition)
                inventor_roster.append(binding.to_host_dict())
                for bundle in bundles:
                    files = _source_tree_files(
                        bundle.root,
                        label="source %s Inventor skill" % bundle.extension.name,
                    )
                    skill_target = (
                        PurePosixPath(".agents/skills") / bundle.extension.name
                    )
                    for relative, content, mode in files:
                        destination = skill_target / relative
                        _reject_private_agent_bytes(destination.as_posix(), content)
                        inventor_skill_files.append((destination, content, mode))
            if not inventor_roster:
                if required_inventor_id is not None:
                    raise ArtifactError(
                        "required Inventor is unavailable: %s"
                        % required_inventor_id
                    )
                raise ArtifactError("Inventor source root contains no Inventors")

        all_input_files: list[tuple[PurePosixPath, bytes, int]] = [
            (
                PurePosixPath(PRODUCT_RUN_ROOT_MARKER),
                PRODUCT_RUN_ROOT_MARKER_BYTES,
                0o400,
            ),
            (PurePosixPath("WISH.json"), wish_bytes, 0o400),
            (PurePosixPath("MAKE-OPTIONS.json"),
             _make_options_bytes(check_motion=check_motion,
                                 carry_unchanged=carry_unchanged, seed=seed), 0o400),
            (PurePosixPath("AGENTS.md"), constitution_bytes, 0o400),
            (
                PurePosixPath(MANAGER_PROJECT_PATH),
                manager_project_bytes(selected_runtime),
                0o400,
            ),
        ]
        skill_target = PurePosixPath(".agents/skills/autonomous-workshop")
        all_input_files.extend(
            (skill_target / relative, content, mode)
            for relative, content, mode in skill_files
        )
        all_input_files.extend(domain_files)
        all_input_files.extend(inventor_skill_files)
        all_input_files.extend(inventor_agent_files)
        all_input_files.extend(role_agent_files)
        # A Manager with its own agent directory receives the same agents
        # there, rendered from these exact bytes; ``.codex/agents`` stays the
        # identity binding.
        all_input_files.extend(
            (PurePosixPath(path), content, 0o400)
            for path, content in project_agents(
                selected_manager.agent_directory,
                {
                    relative.as_posix(): content
                    for relative, content, _ in (
                        *inventor_agent_files,
                        *role_agent_files,
                    )
                },
            ).items()
        )
        all_input_files.extend(wish_reference_inputs)
        all_input_files.extend(revision_inputs)
        seed_inputs = _seed_inputs(seed, seed_files)
        all_input_files.extend(seed_inputs)
        if make_round_guard:
            # Issue #113: make_round refuses a component round without a
            # worker nonce in a run holding this sealed marker.
            all_input_files.append(
                (PurePosixPath(MAKE_ROUND_GUARD_MARKER), make_round_guard_marker_bytes(), 0o400)
            )
        all_input_files.sort(key=lambda item: item[0].as_posix())
        input_paths = [relative.as_posix() for relative, _, _ in all_input_files]
        if len(input_paths) != len(set(input_paths)):
            raise ArtifactError("agent run input paths collide")
        if len(all_input_files) - len(seed_inputs) > MAX_AGENT_INPUT_FILES:
            raise ArtifactError("agent run has too many input files")
        # Reference images carry their own byte budget so a few photographs
        # cannot crowd out the constitution and skills, and vice versa; the
        # domain skills and the rest have one each (ADR 0100).
        reference_input_bytes = sum(
            len(content) for _, content, _ in wish_reference_inputs
        )
        domain_skill_names = sorted(selected_domain_skills)
        refusal = _input_budget_refusal(
            ((relative.as_posix(), len(content)) for relative, content, _ in all_input_files),
            domain_skill_names,
        )
        if refusal is not None:
            raise ArtifactError(refusal)
        if reference_input_bytes > MAX_WISH_REFERENCE_TOTAL_BYTES:
            raise ArtifactError("agent run Wish references exceed their byte limit")

        if selected.exists() or selected.is_symlink():
            raise StateConflict("agent run root already exists")
        if selected_host.exists() or selected_host.is_symlink():
            raise StateConflict("agent host-state root already exists")
        try:
            selected.mkdir(mode=0o700)
        except OSError as exc:
            raise StateConflict("agent run root could not be created exclusively") from exc
        if stat.S_IMODE(selected.stat().st_mode) != 0o700:
            os.chmod(selected, 0o700)
        try:
            selected_host.mkdir(mode=0o700)
        except OSError as exc:
            try:
                selected.rmdir()
            except OSError:
                pass
            raise StateConflict(
                "agent host-state root could not be created exclusively"
            ) from exc
        if stat.S_IMODE(selected_host.stat().st_mode) != 0o700:
            os.chmod(selected_host, 0o700)

        artifacts = selected / "artifacts"
        artifacts.mkdir(mode=0o700)

        inputs: list[dict[str, Any]] = []

        def materialize(relative: PurePosixPath, content: bytes, mode: int) -> None:
            destination = selected.joinpath(*relative.parts)
            destination.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            try:
                descriptor = os.open(
                    str(destination),
                    os.O_WRONLY | os.O_CREAT | os.O_EXCL,
                    mode,
                )
            except OSError as exc:
                raise ArtifactError("agent input could not be materialized") from exc
            try:
                written = 0
                while written < len(content):
                    written += os.write(descriptor, content[written:])
                os.fsync(descriptor)
            finally:
                os.close(descriptor)
            os.chmod(destination, mode)
            inputs.append(
                {
                    "path": relative.as_posix(),
                    "sha256": _sha256(content),
                    "size": len(content),
                    "mode": mode,
                }
            )

        for relative, content, mode in all_input_files:
            materialize(relative, content, mode)
        for directory in sorted(
            (
                path
                for path in (selected / ".agents").rglob("*")
                if path.is_dir()
            ),
            key=lambda path: len(path.parts),
            reverse=True,
        ):
            os.chmod(directory, 0o500)
        os.chmod(selected / ".agents", 0o500)
        codex_input_root = selected / ".codex"
        if codex_input_root.exists():
            for directory in sorted(
                (
                    path
                    for path in codex_input_root.rglob("*")
                    if path.is_dir()
                ),
                key=lambda path: len(path.parts),
                reverse=True,
            ):
                os.chmod(directory, 0o500)
            os.chmod(codex_input_root, 0o500)
        projected_agent_root = selected.joinpath(*CLAUDE_AGENT_DIRECTORY.split("/"))
        if projected_agent_root.exists():
            # Only the agents directory is sealed; Claude Code may keep its own
            # project state beside it.
            os.chmod(projected_agent_root, 0o500)
        references_root = selected / WISH_REFERENCES_DIRECTORY
        if references_root.exists():
            os.chmod(references_root, 0o500)
        seed_root = selected / SEED_DIRECTORY
        if seed_root.exists():
            for directory in sorted((path for path in seed_root.rglob("*") if path.is_dir()),
                                    key=lambda path: len(path.parts), reverse=True):
                os.chmod(directory, 0o500)
            os.chmod(seed_root, 0o500)
        if revision_snapshot is not None:
            materialize_revision(selected, revision_snapshot)
        core: dict[str, Any] = {
            "schema_version": 4 if selected_effort is not None else 3,
            "kind": AGENT_RUN_CHECKPOINT_KIND,
            "product_id": product_id,
            "run_root_sha256": _sha256(str(selected).encode("utf-8")),
            "host_state_root_sha256": _sha256(
                str(selected_host).encode("utf-8")
            ),
            "revision": 0,
            "stage": "wish",
            "status": "active",
            "round_index": 0,
            "max_rounds": max_rounds,
            "inputs": sorted(inputs, key=lambda item: item["path"]),
            "inventor_roster": sorted(
                inventor_roster, key=lambda item: item["inventor_id"]
            ),
            "sealed_artifacts": [],
            "stage_artifacts": {},
            "invalidated_stages": [],
            "history": [],
            "last_outcome_sha256": None,
            "needs": [],
            "previous_checkpoint_sha256": None,
            "manager_id": selected_manager.manager_id,
            "domain_skills": domain_skill_names,
        }
        if selected_effort is not None:
            core["effort"] = selected_effort.name
        if turn_untimed or turn_seconds is not None:
            # Absent means the frozen policy decides; ``null`` means no wall clock.
            core["turn_seconds"] = None if turn_untimed else turn_seconds
        if make_round_guard:
            # Host state, never the workspace, holds the hook and its nonces.
            core["make_round_guard_sha256"] = install_make_round_guard(selected_host)
            if selected_manager.manager_id in REVIEWER_BINDING_MANAGER_IDS:
                # Only a runtime whose hooks record subagent starts and reads.
                core["component_reviewer_binding"] = True
        checkpoint_sha256 = cls._write_checkpoint_file(
            selected_host / "agent-run.json", core
        )
        run = cls(selected, selected_host, checkpoint_sha256)
        run.snapshot()
        return run

    @classmethod
    def open(
        cls,
        run_root: Path,
        *,
        host_state_root: Path,
        expected_checkpoint_sha256: Optional[str] = None,
        budget_authority: Optional[BudgetAuthority] = None,
    ) -> "AgentRun":
        try:
            requested = Path(run_root)
            requested_host = Path(host_state_root)
        except TypeError as exc:
            raise ContractError("agent run roots must be path-like") from exc
        if (
            not requested.is_absolute()
            or not requested_host.is_absolute()
            or requested.is_symlink()
            or requested_host.is_symlink()
        ):
            raise ContractError(
                "agent run and host-state roots must be absolute real directories"
            )
        try:
            selected = requested.resolve(strict=True)
            selected_host = requested_host.resolve(strict=True)
        except OSError as exc:
            raise ContractError("agent run or host-state root is unavailable") from exc
        if requested != selected or requested_host != selected_host:
            raise ContractError("agent run roots must use canonical paths")
        if (
            selected == selected_host
            or selected in selected_host.parents
            or selected_host in selected.parents
        ):
            raise ContractError("agent run and host-state roots must not overlap")
        checkpoint_path = selected_host / "agent-run.json"
        payload = cls._read_checkpoint_file(checkpoint_path, budget_authority=budget_authority)
        observed = payload["checkpoint_sha256"]
        if expected_checkpoint_sha256 is not None:
            require_sha256(expected_checkpoint_sha256, "expected agent checkpoint sha256")
            if observed != expected_checkpoint_sha256:
                raise StateConflict("agent run checkpoint differs from trusted state")
        run = cls(selected, selected_host, observed, budget_authority=budget_authority)
        run.snapshot()
        return run

    @staticmethod
    def _write_checkpoint_file(
        path: Path, core: Mapping[str, Any], *, budget_authority: Optional[BudgetAuthority] = None,
    ) -> str:
        encoded_core = _canonical_json(dict(core))
        digest = _sha256(encoded_core)
        encoded = _canonical_json({**dict(core), "checkpoint_sha256": digest}) + b"\n"
        if not _uses_token_budget(core, budget_authority) and len(encoded) > MAX_AGENT_CHECKPOINT_BYTES:
            raise StateConflict("agent run checkpoint exceeds its byte limit")
        _atomic_private_write(path, encoded)
        return digest

    @staticmethod
    def _read_checkpoint_file(
        path: Path, *, budget_authority: Optional[BudgetAuthority] = None,
    ) -> dict[str, Any]:
        try:
            checkpoint_mode = stat.S_IMODE(path.lstat().st_mode)
        except OSError as exc:
            raise StateConflict("agent run checkpoint is unavailable") from exc
        if checkpoint_mode != 0o600:
            raise StateConflict("agent run checkpoint mode must be 0600")
        # The host-owned checkpoint grows with accepted revisions and exact
        # artifact identities. Read one stable snapshot before choosing the
        # frozen policy; a token run has no aggregate checkpoint-size budget.
        content = _read_regular(path, "agent run checkpoint", None)
        try:
            value = json.loads(content.decode("utf-8"), object_pairs_hook=_strict_object)
        except (UnicodeError, ValueError, json.JSONDecodeError) as exc:
            raise StateConflict("agent run checkpoint is not strict JSON") from exc
        if not isinstance(value, dict) or "checkpoint_sha256" not in value:
            raise StateConflict("agent run checkpoint fields are invalid")
        digest = value.pop("checkpoint_sha256")
        try:
            require_sha256(digest, "agent run checkpoint sha256")
        except ContractError as exc:
            raise StateConflict("agent run checkpoint digest is invalid") from exc
        if digest != _sha256(_canonical_json(value)):
            raise StateConflict("agent run checkpoint digest does not match its bytes")
        value["checkpoint_sha256"] = digest
        if not _uses_token_budget(value, budget_authority) and len(content) > MAX_AGENT_CHECKPOINT_BYTES:
            raise StateConflict("agent run checkpoint exceeds its byte limit")
        return value

    def _load(self) -> dict[str, Any]:
        if (
            not self.run_root.is_absolute()
            or not self.host_state_root.is_absolute()
            or self.run_root == self.host_state_root
            or self.run_root in self.host_state_root.parents
            or self.host_state_root in self.run_root.parents
        ):
            raise StateConflict("agent run and host-state roots are not safely separated")
        for path, expected_mode in (
            (self.run_root, 0o700),
            (self.run_root / "artifacts", 0o700),
            (self.host_state_root, 0o700),
        ):
            try:
                identity = path.lstat()
            except OSError as exc:
                raise StateConflict("agent run private directory is unavailable") from exc
            if (
                path.is_symlink()
                or not stat.S_ISDIR(identity.st_mode)
                or stat.S_IMODE(identity.st_mode) != expected_mode
            ):
                raise StateConflict("agent run private directory mode changed")
        payload = self._read_checkpoint_file(self._checkpoint_path, budget_authority=self._budget_authority)
        if payload["checkpoint_sha256"] != self._expected_checkpoint_sha256:
            raise StateConflict("agent run checkpoint changed since this host read it")
        expected_fields = {
            "schema_version",
            "kind",
            "product_id",
            "run_root_sha256",
            "host_state_root_sha256",
            "revision",
            "stage",
            "status",
            "round_index",
            "max_rounds",
            "inputs",
            "inventor_roster",
            "sealed_artifacts",
            "stage_artifacts",
            "invalidated_stages",
            "history",
            "last_outcome_sha256",
            "previous_checkpoint_sha256",
            "checkpoint_sha256",
        }
        schema_version = payload.get("schema_version")
        if schema_version == 4:
            expected_fields.add("effort")
        if "manager_id" in payload:
            expected_fields.add("manager_id")
        if "needs" in payload:
            expected_fields.add("needs")
        if "turn_seconds" in payload:
            expected_fields.add("turn_seconds")
        if "make_round_guard_sha256" in payload:
            expected_fields.add("make_round_guard_sha256")
        if "component_reviewer_binding" in payload:
            expected_fields.add("component_reviewer_binding")
        if "domain_skills" in payload:
            expected_fields.add("domain_skills")
        if set(payload) != expected_fields:
            raise StateConflict("agent run checkpoint fields are invalid")
        if (
            type(schema_version) is not int
            or schema_version not in (3, 4)
            or payload["kind"] != AGENT_RUN_CHECKPOINT_KIND
            or payload["stage"] not in _READABLE_AGENT_RUN_STAGES
            or payload["status"] not in ("active", "waiting", "failed", "complete")
            or type(payload["revision"]) is not int
            or payload["revision"] < 0
            or type(payload["round_index"]) is not int
            or type(payload["max_rounds"]) is not int
            or not 1 <= payload["max_rounds"] <= 100
            or payload["round_index"] < 0
            or (not _uses_token_budget(payload, self._budget_authority)
                and payload["round_index"] > payload["max_rounds"])
            or not isinstance(payload["history"], list)
            or (not _uses_token_budget(payload, self._budget_authority)
                and len(payload["history"]) > payload["max_rounds"] * 3 + 16)
        ):
            raise StateConflict("agent run checkpoint values are invalid")
        if schema_version == 4:
            try:
                selected_effort = workshop_effort(payload["effort"])
            except ContractError as exc:
                raise StateConflict("agent run effort is invalid") from exc
            if payload["stage"] not in selected_effort.lifecycle:
                raise StateConflict("agent run stage is disabled by its frozen effort")
            if EFFORT_ROUTE_CAPABILITY_PATH not in {
                item.get("path") for item in payload.get("inputs", ())
                if isinstance(item, Mapping)
            }:
                raise StateConflict("agent run effort capability is missing")
        if "manager_id" in payload:
            try:
                manager_spec(payload["manager_id"])
            except ContractError as exc:
                raise StateConflict("agent run Manager is invalid") from exc
        if "needs" in payload:
            needs = payload["needs"]
            if (
                not isinstance(needs, list)
                or len(needs) > MAX_AGENT_NEEDS
                or len(needs) != len(set(needs))
                or any(
                    not isinstance(need, str)
                    or not need.strip()
                    or len(need) > MAX_AGENT_NEED_CHARS
                    or any(
                        ord(character) < 32 or ord(character) == 127
                        for character in need
                    )
                    for need in needs
                )
                or (payload["status"] in ("waiting", "failed")) != bool(needs)
            ):
                raise StateConflict("agent run current needs are invalid")
        if "turn_seconds" in payload:
            boundary = payload["turn_seconds"]
            if boundary is not None and (
                type(boundary) is not int
                or not MIN_AGENT_TURN_SECONDS <= boundary <= MAX_NATIVE_TURN_SECONDS
            ):
                raise StateConflict("agent run native turn boundary is invalid")
        if "make_round_guard_sha256" in payload:
            try:
                require_sha256(
                    payload["make_round_guard_sha256"], "make_round guard sha256"
                )
            except ContractError as exc:
                raise StateConflict("agent run make_round guard binding is invalid") from exc
            verify_make_round_guard(
                self.host_state_root, payload["make_round_guard_sha256"]
            )
        if "component_reviewer_binding" in payload and (
            payload["component_reviewer_binding"] is not True
            or "make_round_guard_sha256" not in payload
        ):
            raise StateConflict("agent run reviewer binding is invalid")
        _identifier(payload["product_id"], "agent run product_id")
        _positive_int(payload["max_rounds"], "agent run max_rounds", 100)
        expected_root = _sha256(str(self.run_root).encode("utf-8"))
        if payload["run_root_sha256"] != expected_root:
            raise StateConflict("agent run checkpoint belongs to another root")
        expected_host_root = _sha256(str(self.host_state_root).encode("utf-8"))
        if payload["host_state_root_sha256"] != expected_host_root:
            raise StateConflict("agent run checkpoint belongs to another host-state root")
        self._verify_inputs(payload)
        self._verify_sealed_artifacts(payload)
        return payload

    def _verify_inputs(self, payload: Mapping[str, Any]) -> None:
        inputs = payload.get("inputs")
        if not isinstance(inputs, list) or not 3 <= len(inputs) <= MAX_AGENT_INPUT_FILES + MAX_SEED_FILES:
            raise StateConflict("agent run input manifest is invalid")
        observed_paths = []
        input_content: dict[str, bytes] = {}
        reference_total = 0
        seed_total = 0
        for item in inputs:
            if not isinstance(item, Mapping) or set(item) != {
                "path",
                "sha256",
                "size",
                "mode",
            }:
                raise StateConflict("agent run input manifest is invalid")
            relative = _safe_relative(item["path"], "agent input path")
            size_limit = (
                MAX_WISH_REFERENCE_BYTES
                if _is_wish_reference_path(item["path"])
                else MAX_REVISION_BYTES if item["path"] == REVISION_INPUT
                else MAX_SEED_FILE_BYTES if _is_seed_path(item["path"])
                else MAX_AGENT_INPUT_BYTES
            )
            if type(item["size"]) is not int or not 0 <= item["size"] <= size_limit:
                raise StateConflict("agent run input size is invalid")
            if type(item["mode"]) is not int or item["mode"] not in (0o400, 0o500):
                raise StateConflict("agent run input mode is invalid")
            require_sha256(item["sha256"], "agent input sha256")
            # An input is read up to its own limit: a seed STEP may be larger
            # than an agent artifact.
            content, size = _read_relative_regular(
                self.run_root, relative, max(size_limit, MAX_AGENT_ARTIFACT_BYTES)
            )
            path = self.run_root.joinpath(*relative.parts)
            if stat.S_IMODE(path.stat().st_mode) != item["mode"]:
                raise StateConflict("agent run immutable input mode changed")
            if size != item["size"] or _sha256(content) != item["sha256"]:
                raise StateConflict("agent run immutable input bytes changed")
            observed_paths.append(relative.as_posix())
            input_content[relative.as_posix()] = content
            if _is_wish_reference_path(relative.as_posix()):
                reference_total += size
            elif _is_seed_path(relative.as_posix()):
                seed_total += size
        domain_skills = _checkpoint_domain_skills(payload)
        if domain_skills is not None and not all(
            ".agents/skills/%s/SKILL.md" % name in input_content for name in domain_skills
        ):
            raise StateConflict("agent run domain skills are invalid")
        refusal = _input_budget_refusal(
            ((path, len(content)) for path, content in input_content.items()), domain_skills
        )
        if refusal is not None:
            raise StateConflict(refusal)
        if (
            len(observed_paths) != len(set(observed_paths))
            or reference_total > MAX_WISH_REFERENCE_TOTAL_BYTES
            or seed_total > MAX_SEED_TOTAL_BYTES
        ):
            raise StateConflict("agent run input manifest is invalid")
        # ADR 0096: a frozen seed and the sealed APPROVAL.json agree, and no
        # seed file exists without one.
        frozen_seed = None
        if MAKE_OPTIONS_NAME in input_content:
            try:
                options = json.loads(input_content[MAKE_OPTIONS_NAME])
                if isinstance(options, dict) and "seed" in options:
                    frozen_seed = _checked_seed(options["seed"])
            except (ValueError, ContractError) as exc:
                raise StateConflict("invalid frozen Make options") from exc
        seeded_paths = [path for path in observed_paths if _is_seed_path(path)]
        if frozen_seed is None and seeded_paths:
            raise StateConflict("seed files without a frozen seed")
        if frozen_seed is not None and (
            SEED_APPROVAL_PATH not in input_content
            or _sha256(input_content[SEED_APPROVAL_PATH]) != frozen_seed["approval_sha256"]
        ):
            raise StateConflict("the sealed seed approval is not the frozen one")
        required = {
            PRODUCT_RUN_ROOT_MARKER,
            "WISH.json",
            "AGENTS.md",
            ".agents/skills/autonomous-workshop/SKILL.md",
        }
        if not required <= set(observed_paths):
            raise StateConflict("agent run required inputs are missing")
        _verify_wish_reference_inputs(input_content, observed_paths)
        revision_input(input_content["WISH.json"], input_content.get(REVISION_INPUT))
        if any(path == "catalog" or path.startswith("catalog/") for path in observed_paths):
            raise StateConflict("product projects must not contain an Inventor catalog")
        legacy_catalog = self.run_root / "catalog"
        if legacy_catalog.exists() or legacy_catalog.is_symlink():
            raise StateConflict("product projects must not contain an Inventor catalog")
        roster = payload.get("inventor_roster")
        if not isinstance(roster, list) or len(roster) > 256:
            raise StateConflict("agent run Inventor roster is invalid")
        roster_ids: list[str] = []
        expected_agent_paths: set[str] = set()
        for item in roster:
            if not isinstance(item, Mapping):
                raise StateConflict("agent run Inventor roster is invalid")
            agent_path = item.get("agent_path")
            if not isinstance(agent_path, str) or agent_path not in input_content:
                raise StateConflict("Inventor roster agent is absent from run inputs")
            try:
                binding = parse_inventor_custom_agent_bytes(input_content[agent_path])
            except ContractError as exc:
                raise StateConflict("materialized Inventor custom agent is invalid") from exc
            if binding.to_host_dict() != dict(item):
                raise StateConflict("materialized Inventor differs from its host binding")
            roster_ids.append(binding.inventor_id)
            expected_agent_paths.add(binding.agent_path)
            for skill in binding.skills:
                skill_root = self.run_root / ".agents" / "skills" / skill.name
                try:
                    fingerprint = fingerprint_extension_skill(
                        skill_root, expected_name=skill.name
                    )
                except ManifestError as exc:
                    raise StateConflict(
                        "materialized Inventor skill is invalid: %s" % skill.name
                    ) from exc
                if fingerprint.artifact_sha256 != skill.artifact_sha256:
                    raise StateConflict(
                        "materialized Inventor skill differs from its host binding"
                    )
        if roster_ids != sorted(roster_ids) or len(roster_ids) != len(set(roster_ids)):
            raise StateConflict("agent run Inventor roster is not canonical")
        observed_agent_paths = {
            path for path in observed_paths if path.startswith(".codex/agents/")
        }
        for role_name in MAKE_ROLE_AGENT_NAMES:
            role_path = make_role_agent_path(role_name)
            if role_path not in observed_agent_paths or role_path in expected_agent_paths:
                continue
            try:
                parse_make_role_agent_bytes(role_name, input_content[role_path])
            except ContractError as exc:
                raise StateConflict("materialized Make role agent is invalid") from exc
            expected_agent_paths.add(role_path)
        if expected_agent_paths != observed_agent_paths:
            raise StateConflict(
                "project-scoped Codex agents differ from the Inventor roster "
                "and sealed Make roles"
            )
        projected_prefix = CLAUDE_AGENT_DIRECTORY + "/"
        observed_projections = {
            path for path in observed_paths if path.startswith(projected_prefix)
        }
        if observed_projections and observed_projections != {
            projected_agent_path(CLAUDE_AGENT_DIRECTORY, path)
            for path in observed_agent_paths
        }:
            # A run created before projections has none and keeps that shape.
            # Each projection's bytes are bound by the input manifest, so a
            # later renderer never re-judges a sealed run.
            raise StateConflict(
                "projected Claude agents differ from the sealed Codex agents"
            )
        immutable_trees = (
            (self.run_root / ".agents", ".agents/", "skill"),
            (self.run_root / ".codex", ".codex/", "Codex agent"),
            (
                self.run_root.joinpath(*CLAUDE_AGENT_DIRECTORY.split("/")),
                projected_prefix,
                "Claude agent",
            ),
        )
        for tree_root, prefix, label in immutable_trees:
            expected_files = {path for path in observed_paths if path.startswith(prefix)}
            if not expected_files:
                if tree_root.exists() or tree_root.is_symlink():
                    raise StateConflict(
                        "agent run immutable %s tree is unexpected" % label
                    )
                continue
            directories = [tree_root]
            actual_files = set()
            try:
                entries = tuple(tree_root.rglob("*"))
            except OSError as exc:
                raise StateConflict(
                    "agent run immutable %s tree is unavailable" % label
                ) from exc
            for entry in entries:
                try:
                    identity = entry.lstat()
                except OSError as exc:
                    raise StateConflict(
                        "agent run immutable %s entry is unavailable" % label
                    ) from exc
                if entry.is_symlink():
                    raise StateConflict(
                        "agent run immutable %s tree contains a symlink" % label
                    )
                if stat.S_ISDIR(identity.st_mode):
                    directories.append(entry)
                elif stat.S_ISREG(identity.st_mode):
                    actual_files.add(entry.relative_to(self.run_root).as_posix())
                else:
                    raise StateConflict(
                        "agent run immutable %s tree has a special file" % label
                    )
            for directory in directories:
                try:
                    identity = directory.lstat()
                except OSError as exc:
                    raise StateConflict(
                        "agent run immutable %s directory is unavailable" % label
                    ) from exc
                if (
                    directory.is_symlink()
                    or not stat.S_ISDIR(identity.st_mode)
                    or stat.S_IMODE(identity.st_mode) != 0o500
                ):
                    raise StateConflict(
                        "agent run immutable %s directory mode changed" % label
                    )
            if actual_files != expected_files:
                raise StateConflict(
                    "agent run immutable %s tree differs from its input manifest" % label
                )

    def _verify_sealed_artifacts(self, payload: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
        sealed = payload.get("sealed_artifacts")
        if not isinstance(sealed, list):
            raise StateConflict("agent run sealed artifact inventory is invalid")
        by_path: dict[str, dict[str, Any]] = {}
        total = 0
        for item in sealed:
            if not isinstance(item, Mapping) or set(item) != {"path", "sha256", "size"}:
                raise StateConflict("agent run sealed artifact inventory is invalid")
            artifact = AgentArtifact(item["path"], item["sha256"])
            if artifact.path in by_path or type(item["size"]) is not int:
                raise StateConflict("agent run sealed artifact inventory is invalid")
            # Its size was admitted when it was sealed (a host-sealed Make
            # product file up to the CAD limit); here only its bytes count.
            content, size = _read_relative_regular(
                self.run_root,
                _safe_relative(artifact.path, "agent artifact path"),
                max(MAX_AGENT_ARTIFACT_BYTES, MAX_CAD_FILE_BYTES),
            )
            _reject_private_agent_bytes(artifact.path, content)
            if size != item["size"] or _sha256(content) != artifact.sha256:
                raise StateConflict("a sealed agent artifact changed")
            total += size
            by_path[artifact.path] = dict(item)
        if not _uses_token_budget(payload, self._budget_authority) and total > MAX_AGENT_REFERENCED_BYTES:
            raise StateConflict("agent run referenced artifacts exceed their total limit")
        stage_artifacts = payload.get("stage_artifacts")
        if not isinstance(stage_artifacts, Mapping):
            raise StateConflict("agent run stage artifact bindings are invalid")
        for stage, paths in stage_artifacts.items():
            if (
                stage not in _READABLE_AGENT_RUN_STAGES
                or not isinstance(paths, list)
                or not paths
            ):
                raise StateConflict("agent run stage artifact bindings are invalid")
            if any(path not in by_path for path in paths) or len(paths) != len(set(paths)):
                raise StateConflict("agent run stage artifact binding is unsealed")
        return by_path

    def _write_next(self, current: Mapping[str, Any], updated: dict[str, Any]) -> None:
        history = updated.get("history")
        maximum_history = current["max_rounds"] * 3 + 16
        if not isinstance(history, list) or (
            not _uses_token_budget(current, self._budget_authority) and len(history) > maximum_history
        ):
            raise TransitionError("agent run checkpoint history budget is exhausted")
        updated["revision"] = current["revision"] + 1
        updated["previous_checkpoint_sha256"] = current["checkpoint_sha256"]
        updated.pop("checkpoint_sha256", None)
        digest = self._write_checkpoint_file(self._checkpoint_path, updated, budget_authority=self._budget_authority)
        self._expected_checkpoint_sha256 = digest

    @staticmethod
    def _wish_sha256(payload: Mapping[str, Any]) -> str:
        for item in payload["inputs"]:
            if item["path"] == "WISH.json":
                return item["sha256"]
        raise StateConflict("agent run Wish input is missing")

    @staticmethod
    def _stage_artifacts(
        payload: Mapping[str, Any], by_path: Mapping[str, Mapping[str, Any]]
    ) -> dict[str, tuple[AgentArtifact, ...]]:
        return {
            stage: tuple(
                AgentArtifact(path, by_path[path]["sha256"])
                for path in paths
            )
            for stage, paths in payload["stage_artifacts"].items()
        }

    def refresh_domain_skill_tools(
        self,
        domain_skill_roots: Mapping[str, Path],
        *,
        reason: str,
        token_budget_skill_root: Optional[Path] = None,
        motion_skill_root: Optional[Path] = None,
        finalizer_skill_root: Optional[Path] = None,
        check_motion: Optional[bool] = None,
        seed_batch_tool_sha256: Optional[str] = None,
        dry_run: bool = False,
    ) -> tuple[dict[str, Any], ...]:
        """Bring the run's host-owned domain skills up to the installed source.

        With ``dry_run`` the same changes are computed and returned and
        nothing is written: no file, manifest, checkpoint or ledger line
        (issue #107).

        Domain skills are immutable to the native agent, not to the host that
        owns them.  When a deterministic tool a gate depends on is corrected,
        the host rewrites the run's copy byte-for-byte from the installed skill,
        rebinds the tamper-checked input manifest, and writes a new checkpoint
        revision, so every byte the agent can reach stays accounted for.  Only
        skills the run already carries are touched; a skill absent from the run
        is never introduced.  Every refresh appends one owner-only record under
        host state and returns the manifest changes it made.

        A motion migration may refresh only the carried Make finalizer, even
        for a pre-token-budget run. check_motion rebinds the root option through
        this same verified input writer; it does not alter skills by itself.

        ``seed_batch_tool_sha256`` is the installed seeded batch tool (ADR
        0098). A run that froze a batch rebinds it to that tool, as the
        operator's refresh rebinds every other host tool (issue #244); a run
        that froze none never gains one, and the run's check_motion is kept.
        """

        if not isinstance(reason, str) or not 1 <= len(reason.strip()) <= 512:
            raise ContractError("domain skill refresh reason must be a short string")
        if not isinstance(domain_skill_roots, Mapping):
            raise ContractError("domain skill roots must be a mapping")
        if check_motion is not None and type(check_motion) is not bool:
            raise ContractError("agent run check_motion must be boolean")
        payload = self._load()
        if check_motion is not None and payload["status"] == "complete":
            raise TransitionError("a completed agent run has no motion policy to rebind")
        if seed_batch_tool_sha256 is not None:
            require_sha256(seed_batch_tool_sha256, "seed batch tool sha256")
        by_path: dict[str, dict[str, Any]] = {
            item["path"]: dict(item) for item in payload["inputs"]
        }
        changes: list[dict[str, Any]] = []
        writes: list[tuple[PurePosixPath, bytes, int]] = []
        removals: list[PurePosixPath] = []
        if finalizer_skill_root is not None:
            if motion_skill_root is not None:
                raise ContractError("choose one finalizer refresh source")
            motion_skill_root = finalizer_skill_root
        roots = dict(domain_skill_roots)
        review_paths = {
            "scripts/stage_proposal.py", "references/make.md",
            "references/make-playtest.md", "references/motion-review-v1.md",
            "references/token-budget-v1.md", *MAKE_COMPANION_REFERENCES,
        }
        if token_budget_skill_root is not None:
            if not _uses_token_budget(payload):
                raise ContractError("review-tool refresh requires a token-budget run")
            roots["autonomous-workshop"] = token_budget_skill_root
        elif motion_skill_root is not None:
            roots["autonomous-workshop"] = motion_skill_root
            review_paths = {"scripts/stage_proposal.py"}
        for name, source_root in sorted(roots.items()):
            if (
                not isinstance(name, str)
                or _AGENT_SKILL_NAME.fullmatch(name) is None
                or (name == "autonomous-workshop"
                    and token_budget_skill_root is None and motion_skill_root is None)
            ):
                raise ContractError("domain skill name is invalid")
            prefix = ".agents/skills/%s/" % name
            carried = {path for path in by_path if path.startswith(prefix)}
            if name == "autonomous-workshop":
                carried &= {prefix + path for path in review_paths}
                # A refreshed make.md sends the run to its companion
                # references, so they come with it even into a run
                # materialized before they existed.
                if prefix + "references/make.md" in carried:
                    carried |= {prefix + path for path in MAKE_COMPANION_REFERENCES}
            if not carried:
                continue
            files = _source_tree_files(source_root, label="source %s skill" % name)
            if not any(relative.as_posix() == "SKILL.md" for relative, _, _ in files):
                raise ArtifactError("source %s skill lacks SKILL.md" % name)
            wanted: dict[str, tuple[bytes, int]] = {}
            # A run created before ADR 0101 carries the excluded files and
            # keeps refreshing them; a newer run never gains them.
            keeps_excluded = any(
                _run_excluded_domain_path(name, path[len(prefix):]) for path in carried
            )
            for relative, content, mode in files:
                if name == "autonomous-workshop" and prefix + relative.as_posix() not in carried:
                    continue
                if not keeps_excluded and _run_excluded_domain_path(name, relative.as_posix()):
                    continue
                destination = (PurePosixPath(".agents/skills") / name / relative).as_posix()
                _reject_private_agent_bytes(destination, content)
                wanted[destination] = (content, mode)
            for path in sorted(carried - set(wanted)):
                if path not in by_path:
                    continue  # a companion neither the run nor the source has
                previous = by_path.pop(path)
                removals.append(_safe_relative(path, "agent input path"))
                changes.append(
                    {
                        "path": path,
                        "previous_sha256": previous["sha256"],
                        "previous_mode": previous["mode"],
                        "sha256": None,
                        "mode": None,
                    }
                )
            for path, (content, mode) in sorted(wanted.items()):
                digest = _sha256(content)
                previous = by_path.get(path)
                if (
                    previous is not None
                    and previous["sha256"] == digest
                    and previous["mode"] == mode
                ):
                    continue
                writes.append((_safe_relative(path, "agent input path"), content, mode))
                by_path[path] = {
                    "path": path,
                    "sha256": digest,
                    "size": len(content),
                    "mode": mode,
                }
                changes.append(
                    {
                        "path": path,
                        "previous_sha256": None if previous is None else previous["sha256"],
                        "previous_mode": None if previous is None else previous["mode"],
                        "sha256": digest,
                        "mode": mode,
                    }
                )
        seed = _frozen_seed(self.run_root)
        rebatch = (seed_batch_tool_sha256 is not None and payload["status"] != "complete"
                   and seed is not None and "batch" in seed
                   and seed["batch"]["tool_sha256"] != seed_batch_tool_sha256)
        if rebatch:
            seed = {**seed, "batch": {"tool_sha256": seed_batch_tool_sha256}}
        if check_motion is not None or rebatch:
            path = MAKE_OPTIONS_NAME
            content = _make_options_bytes(
                check_motion=(check_motion if check_motion is not None
                              else _frozen_check_motion(self.run_root)),
                carry_unchanged=_frozen_carry_unchanged(self.run_root),
                seed=seed,
            )
            digest = _sha256(content)
            previous = by_path.get(path)
            if previous is None or previous["sha256"] != digest:
                # This is a host-owned input rebind, never an agent edit.
                # Refuse an untracked file instead of adopting or replacing it.
                target = self.run_root / path
                if previous is None and (target.exists() or target.is_symlink()):
                    raise StateConflict("untracked MAKE-OPTIONS.json blocks motion policy adoption")
                writes.append((PurePosixPath(path), content, 0o400))
                by_path[path] = {"path": path, "sha256": digest,
                                 "size": len(content), "mode": 0o400}
                changes.append({"path": path,
                                "previous_sha256": None if previous is None else previous["sha256"],
                                "previous_mode": None if previous is None else previous["mode"],
                                "sha256": digest, "mode": 0o400})
        if not changes:
            return ()
        if dry_run:
            return tuple(changes)
        self._rebind_inputs(
            payload, by_path, writes, removals,
            {"correction": "domain-skill-refresh", "reason": reason.strip(), "changes": changes},
            label="domain skill refresh",
        )
        return tuple(changes)

    def amend_reference_camera(
        self, file_name: str, camera: Sequence[float], *, reason: str
    ) -> Optional[dict[str, Any]]:
        """Amend one sealed reference's Reference Camera (ADR 0083).

        A Component Reviewer's camera mismatch stops the run with a need; the
        build-a-toy agent answers it with a corrected camera for that one
        reference. WISH.json, the contract's requirements and every image
        stay byte for byte as sealed: the host writes the run-root
        ``CONTRACT-AMENDMENTS.json`` that make_round reads beside them,
        rebinds it in the tamper-checked input manifest, and appends one
        owner-only host-correction record naming the file and both cameras.
        Returns that record, or None when the reference already shows from
        ``camera``.
        """

        if not isinstance(reason, str) or not 1 <= len(reason.strip()) <= 512:
            raise ContractError("reference camera amendment reason must be a short string")
        payload = self._load()
        if payload["status"] == "complete":
            raise TransitionError("a completed agent run has no Reference Camera to amend")
        if payload["stage"] != "make":
            raise TransitionError("a Reference Camera is amended only while Make is open")
        by_path: dict[str, dict[str, Any]] = {
            item["path"]: dict(item) for item in payload["inputs"]
        }
        wish_bytes = (self.run_root / "WISH.json").read_bytes()
        bound = by_path.get("WISH.json")
        if bound is None or _sha256(wish_bytes) != bound["sha256"]:
            raise StateConflict("WISH.json differs from its frozen input")
        context = json.loads(wish_bytes).get("context") or {}
        contract = context.get("design_contract") if isinstance(context, Mapping) else None
        schema = contract.get("schema_version") if isinstance(contract, Mapping) else None
        if type(schema) is not int or schema < CAMERA_SCHEMA_VERSION:
            raise ContractError(
                "only a run sealed with a schema 3 Design Contract or later has Reference Cameras to amend"
            )
        sealed = {
            item["file"]: item for item in contract.get("references") or ()
            if isinstance(item, Mapping) and isinstance(item.get("file"), str)
        }
        if file_name not in sealed:
            raise ContractError(
                "the sealed Design Contract has no reference %r; it lists %s"
                % (file_name, ", ".join(sorted(sealed)))
            )
        if reference_camera(list(camera)) is None:
            raise ContractError(
                "a Reference Camera is AZ,EL in degrees, AZ in -180..180 and EL in -90..90"
            )
        new = [_plain_angle(value) for value in camera]
        path = AMENDMENTS_NAME
        previous_input = by_path.get(path)
        target = self.run_root / path
        if previous_input is None:
            if target.exists() or target.is_symlink():
                raise StateConflict("untracked %s blocks a Reference Camera amendment" % path)
            document: dict[str, Any] = {
                "schema_version": 1, "reference_cameras": {}, "amendments": [],
            }
        else:
            content = target.read_bytes()
            if _sha256(content) != previous_input["sha256"]:
                raise StateConflict("%s differs from its frozen input" % path)
            document = json.loads(content)
        cameras = dict(document["reference_cameras"])
        old = cameras.get(file_name, sealed[file_name].get("camera"))
        if old == new:
            return None
        cameras[file_name] = new
        amendment = {
            "file": file_name, "shows": sealed[file_name].get("shows"),
            "from": old, "to": new, "sealed": sealed[file_name].get("camera"),
        }
        document = {
            # Issue #100: an owner amendment recorded earlier keeps its keys.
            **document,
            "schema_version": 1,
            "reference_cameras": cameras,
            "amendments": [*document["amendments"], amendment],
        }
        content = (
            json.dumps(document, sort_keys=True, separators=(",", ":")) + "\n"
        ).encode("utf-8")
        digest = _sha256(content)
        by_path[path] = {"path": path, "sha256": digest, "size": len(content), "mode": 0o400}
        change = {
            "path": path,
            "previous_sha256": None if previous_input is None else previous_input["sha256"],
            "previous_mode": None if previous_input is None else previous_input["mode"],
            "sha256": digest, "mode": 0o400,
        }
        return self._rebind_inputs(
            payload, by_path, [(PurePosixPath(path), content, 0o400)], [],
            {
                "correction": "reference-camera-amendment", "reason": reason.strip(),
                "changes": [change], "wish_sha256": bound["sha256"], **amendment,
            },
            label="Reference Camera amendment",
        )

    def amendments_document(self) -> Optional[dict[str, Any]]:
        """The run root's host-written ``CONTRACT-AMENDMENTS.json``, verified
        against its input binding, or None when the host has written none."""

        payload = self._load()
        bound = {item["path"]: item for item in payload["inputs"]}.get(AMENDMENTS_NAME)
        target = self.run_root / AMENDMENTS_NAME
        if bound is None:
            if target.exists() or target.is_symlink():
                raise StateConflict("untracked %s blocks a contract amendment" % AMENDMENTS_NAME)
            return None
        content = target.read_bytes()
        if target.is_symlink() or _sha256(content) != bound["sha256"]:
            raise StateConflict("%s differs from its frozen input" % AMENDMENTS_NAME)
        return json.loads(content)

    def record_owner_contract_amendment(
        self,
        amendment: Mapping[str, Any],
        *,
        objective: Optional[str],
        reason: str,
    ) -> dict[str, Any]:
        """Record one Owner Contract Amendment (issue #100) the caller built
        and checked against the contract this run reads now.

        WISH.json and every image keep their bytes: the host appends the
        amendment to the run root's ``CONTRACT-AMENDMENTS.json`` (and, for a
        run whose objective is its contract, the amended objective with the
        run's sealed name line), rebinds that file in the tamper-checked
        input manifest, and appends one owner-only host-correction record
        holding the same amendment. Returns that record.
        """

        if not isinstance(reason, str) or not 1 <= len(reason.strip()) <= 512:
            raise ContractError("owner contract amendment reason must be a short string")
        if not isinstance(amendment, Mapping) or amendment.get("kind") != "owner-contract-amendment":
            raise ContractError("owner contract amendment is invalid")
        if objective is not None and not isinstance(objective, str):
            raise ContractError("amended objective must be text")
        payload = self._load()
        if payload["status"] == "complete":
            raise TransitionError("a completed agent run has no contract to amend")
        if payload["stage"] != "make":
            raise TransitionError("a Design Contract is amended only while Make is open")
        by_path: dict[str, dict[str, Any]] = {
            item["path"]: dict(item) for item in payload["inputs"]
        }
        wish_bytes = (self.run_root / "WISH.json").read_bytes()
        bound = by_path.get("WISH.json")
        if bound is None or _sha256(wish_bytes) != bound["sha256"]:
            raise StateConflict("WISH.json differs from its frozen input")
        path = AMENDMENTS_NAME
        previous_input = by_path.get(path)
        document = self.amendments_document() or {
            "schema_version": 1, "reference_cameras": {}, "amendments": [],
        }
        owners = list(document.get("owner_amendments") or ())
        if amendment.get("owner_amendment") != len(owners) + 1:
            raise StateConflict("owner contract amendment is out of order")
        document = {
            **document,
            "owner_amendments": [*owners, dict(amendment)],
            **({"objective": objective} if objective is not None else {}),
        }
        content = (
            json.dumps(document, sort_keys=True, separators=(",", ":")) + "\n"
        ).encode("utf-8")
        digest = _sha256(content)
        by_path[path] = {"path": path, "sha256": digest, "size": len(content), "mode": 0o400}
        change = {
            "path": path,
            "previous_sha256": None if previous_input is None else previous_input["sha256"],
            "previous_mode": None if previous_input is None else previous_input["mode"],
            "sha256": digest, "mode": 0o400,
        }
        return self._rebind_inputs(
            payload, by_path, [(PurePosixPath(path), content, 0o400)], [],
            {
                "correction": "owner-contract-amendment", "reason": reason.strip(),
                "changes": [change], "wish_sha256": bound["sha256"],
                "amendment": dict(amendment),
            },
            label="owner contract amendment",
        )

    def _rebind_inputs(
        self,
        payload: Mapping[str, Any],
        by_path: Mapping[str, Mapping[str, Any]],
        writes: Sequence[tuple[PurePosixPath, bytes, int]],
        removals: Sequence[PurePosixPath],
        correction: Mapping[str, Any],
        *,
        label: str,
    ) -> dict[str, Any]:
        """Write host-owned input bytes, rebind the input manifest in a new
        checkpoint revision, and append the host-correction record."""

        inputs = sorted(by_path.values(), key=lambda item: item["path"])
        if len([item for item in inputs if not _is_seed_path(item["path"])]) > MAX_AGENT_INPUT_FILES:
            raise ContractError("%s exceeds the agent input file limit" % label)
        refusal = _input_budget_refusal(
            ((item["path"], item["size"]) for item in inputs), _checkpoint_domain_skills(payload)
        )
        if refusal is not None:
            raise ContractError("%s exceeds the agent input byte budget: %s" % (label, refusal))

        record = {
            "kind": "autonomous-workshop.host-correction",
            "schema_version": 1,
            **correction,
            "previous_checkpoint_sha256": payload["checkpoint_sha256"],
            # The successor hash is not known until checkpoint writing, but
            # every hash has the same encoded length. Refuse an oversized
            # correction before modifying the immutable tools or checkpoint.
            "checkpoint_sha256": payload["checkpoint_sha256"],
        }
        _host_correction_line(record)

        opened: list[Path] = []

        def writable(directory: Path) -> None:
            for ancestor in (directory, *directory.parents):
                if ancestor == self.run_root or self.run_root not in ancestor.parents:
                    break
                if stat.S_IMODE(ancestor.stat().st_mode) != 0o700:
                    os.chmod(ancestor, 0o700)
                    opened.append(ancestor)

        try:
            for relative in removals:
                target = self.run_root.joinpath(*relative.parts)
                writable(target.parent)
                os.unlink(target)
            for relative, content, mode in writes:
                target = self.run_root.joinpath(*relative.parts)
                existing = target.parent
                while not existing.exists():
                    existing = existing.parent
                writable(existing)
                target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                for created in (target.parent, *target.parent.parents):
                    if created == existing or self.run_root not in created.parents:
                        break
                    opened.append(created)
                if target.exists() or target.is_symlink():
                    os.unlink(target)
                descriptor = os.open(
                    str(target), os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode
                )
                try:
                    written = 0
                    while written < len(content):
                        written += os.write(descriptor, content[written:])
                    os.fsync(descriptor)
                finally:
                    os.close(descriptor)
                os.chmod(target, mode)
        finally:
            for directory in sorted(set(opened), key=lambda path: len(path.parts), reverse=True):
                os.chmod(directory, 0o500)

        updated = dict(payload)
        updated["inputs"] = inputs
        self._write_next(payload, updated)
        record["checkpoint_sha256"] = self._expected_checkpoint_sha256
        self.record_host_correction(record)
        return record

    def record_host_correction(self, record: Mapping[str, Any]) -> None:
        """Append one owner-only ledger line describing a host correction."""

        ledger = self.host_state_root / HOST_CORRECTIONS_FILE
        line = _host_correction_line(record)
        descriptor = os.open(
            str(ledger), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600
        )
        try:
            os.write(descriptor, line)
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
        os.chmod(ledger, 0o600)

    def rebind_turn_boundary(
        self, *, turn_seconds: Optional[int] = None, turn_untimed: bool = False
    ) -> AgentRunCheckpoint:
        """Re-select this run's native turn boundary without touching lifecycle.

        An operator may need a longer turn than the run froze, most often when
        a stage keeps timing out on a busy host. This rebinds only the boundary:
        the stage, status, sealed artifacts, and history are carried forward
        exactly, and a finished run is refused.
        """

        if type(turn_untimed) is not bool:
            raise ContractError("agent run turn_untimed must be boolean")
        if turn_untimed and turn_seconds is not None:
            raise ContractError(
                "agent run turn boundary is either untimed or an exact number"
            )
        if turn_seconds is not None and (
            type(turn_seconds) is not int
            or not MIN_AGENT_TURN_SECONDS <= turn_seconds <= MAX_NATIVE_TURN_SECONDS
        ):
            raise ContractError(
                "agent run turn_seconds must be from %d to %d"
                % (MIN_AGENT_TURN_SECONDS, MAX_NATIVE_TURN_SECONDS)
            )
        payload = self._load()
        if payload["status"] == "complete":
            raise TransitionError(
                "a completed agent run has no native turn boundary to rebind"
            )
        updated = dict(payload)
        if turn_untimed or turn_seconds is not None:
            updated["turn_seconds"] = None if turn_untimed else turn_seconds
        else:
            updated.pop("turn_seconds", None)
        if updated.get("turn_seconds", _UNSET_TURN_BOUNDARY) == payload.get(
            "turn_seconds", _UNSET_TURN_BOUNDARY
        ) and ("turn_seconds" in updated) == ("turn_seconds" in payload):
            return self.snapshot()
        self._write_next(payload, updated)
        return self.snapshot()

    def snapshot(self) -> AgentRunCheckpoint:
        payload = self._load()
        by_path = {item["path"]: item for item in payload["sealed_artifacts"]}
        try:
            manager_source = _read_regular(
                self.run_root / MANAGER_PROJECT_PATH,
                "materialized Workshop Manager project",
                MAX_AGENT_INPUT_BYTES,
            )
            manager, manager_model, manager_reasoning_effort = (
                parse_manager_project_bytes(manager_source)
            )
        except (ArtifactError, ContractError) as exc:
            raise StateConflict("agent run Manager project is invalid") from exc
        if manager.manager_id != payload.get("manager_id", DEFAULT_MANAGER_ID):
            raise StateConflict("agent run Manager project differs from checkpoint")
        return AgentRunCheckpoint(
            product_id=payload["product_id"],
            stage=payload["stage"],
            status=payload["status"],
            revision=payload["revision"],
            round_index=payload["round_index"],
            max_rounds=payload["max_rounds"],
            wish_sha256=self._wish_sha256(payload),
            run_root_sha256=payload["run_root_sha256"],
            host_state_root_sha256=payload["host_state_root_sha256"],
            checkpoint_sha256=payload["checkpoint_sha256"],
            input_sha256s=MappingProxyType(
                {item["path"]: item["sha256"] for item in payload["inputs"]}
            ),
            inventor_roster=tuple(
                MappingProxyType(dict(item)) for item in payload["inventor_roster"]
            ),
            stage_artifacts=MappingProxyType(self._stage_artifacts(payload, by_path)),
            invalidated_stages=tuple(payload["invalidated_stages"]),
            effort=payload.get("effort"),
            manager_id=payload.get("manager_id", DEFAULT_MANAGER_ID),
            manager_model=manager_model,
            manager_reasoning_effort=manager_reasoning_effort,
            needs=tuple(payload.get("needs", ())),
            token_budgeted=_uses_token_budget(payload, self._budget_authority),
            turn_seconds=payload.get("turn_seconds"),
            turn_untimed="turn_seconds" in payload and payload["turn_seconds"] is None,
            make_round_guard_sha256=payload.get("make_round_guard_sha256"),
            component_reviewer_binding=payload.get("component_reviewer_binding", False),
        )

    def expected_gate_subject_sha256(self) -> str:
        payload = self._load()
        stage = payload["stage"]
        if stage == "wish":
            return self._wish_sha256(payload)
        upstream = _upstream_stage(payload, stage)
        paths = payload["stage_artifacts"].get(upstream)
        if not paths:
            raise TransitionError("agent run lacks the sealed upstream stage artifact")
        by_path = {item["path"]: item for item in payload["sealed_artifacts"]}
        return by_path[paths[0]]["sha256"]

    def assert_predecessor_gate_accepted(
        self,
        receipt: DeterministicGateReceipt,
        *,
        gate_checkpoint_sha256: str,
    ) -> None:
        """Prove that ``receipt`` is the gate which produced current state.

        Persisted gate evidence is useful only when the authoritative
        checkpoint history accepted that exact receipt.  This deliberately
        checks the immediate predecessor: a stale gate from an older Make
        revision cannot authorize compatibility behavior for today's sealed
        artifact.
        """

        if not isinstance(receipt, DeterministicGateReceipt):
            raise ContractError("predecessor gate requires a deterministic receipt")
        require_sha256(
            gate_checkpoint_sha256, "predecessor gate checkpoint sha256"
        )
        payload = self._load()
        forward = _forward_transition(payload, receipt.stage)
        expected_stages = (
            ("release", "deliver")
            if receipt.stage == "release"
            else (forward,)
        )
        history = payload["history"]
        if payload["stage"] not in expected_stages or not history:
            raise StateConflict("gate is not the accepted predecessor of current state")
        expected_transition = (
            "complete"
            if receipt.stage == "release" and payload["stage"] == "release"
            else (
                "deliver"
                if receipt.stage == "release"
                else forward
            )
        )
        record = history[-1]
        expected_fields = {
            "stage",
            "status",
            "outcome_sha256",
            "artifact_paths",
            "gate_sha256",
            "gate_id",
            "gate_passed",
            "gate_evidence_sha256",
            "transition",
        }
        artifact_paths = payload["stage_artifacts"].get(receipt.stage)
        if (
            not isinstance(record, Mapping)
            or set(record) != expected_fields
            or record["stage"] != receipt.stage
            or record["status"] != "ready"
            or record["transition"] != expected_transition
            or record["outcome_sha256"] != receipt.outcome_sha256
            or record["gate_sha256"] != receipt.sha256
            or record["gate_id"] != receipt.gate_id
            or record["gate_passed"] is not True
            or not receipt.passed
            or record["gate_evidence_sha256"] != receipt.evidence_sha256
            or record["artifact_paths"] != artifact_paths
            or payload["last_outcome_sha256"] != receipt.outcome_sha256
            or payload["previous_checkpoint_sha256"] != gate_checkpoint_sha256
        ):
            raise StateConflict("gate is not the accepted predecessor of current state")

    def validate_outcome(self, value: AgentOutcome | Mapping[str, Any]) -> AgentOutcome:
        outcome = value if isinstance(value, AgentOutcome) else AgentOutcome.from_mapping(value)
        payload = self._load()
        self._validate_current_outcome(payload, outcome)
        self._verify_outcome_artifacts(payload, outcome)
        return outcome

    def _validate_current_outcome(
        self, payload: Mapping[str, Any], outcome: AgentOutcome
    ) -> None:
        if payload["status"] != "active":
            raise TransitionError("agent run is not active at its current stage")
        if outcome.stage != payload["stage"]:
            raise TransitionError("agent outcome is for a different stage")
        if outcome.status == "ready":
            allowed = _forward_transition(payload, outcome.stage)
            if outcome.stage == "playtest":
                if outcome.proposed_transition not in (allowed, "make", "invent"):
                    raise TransitionError(
                        "Playtest may advance or return explicit feedback to Make or Invent"
                    )
            elif outcome.stage == "make" and outcome.proposed_transition == "invent":
                if not _allows_make_invent_revision(payload):
                    raise TransitionError(
                        "Make may return to Invent only for a frozen capable Forge or Quest run"
                    )
            elif outcome.stage == "release":
                frozen_inputs = {
                    item["path"] for item in payload["inputs"]
                }
                legacy_allowed = _TERMINAL_RELEASE_MARKER not in frozen_inputs
                if outcome.proposed_transition != allowed and not (
                    legacy_allowed and outcome.proposed_transition == "deliver"
                ):
                    raise TransitionError("Release may complete the Workshop run")
            elif outcome.proposed_transition != allowed:
                raise TransitionError("agent proposed an illegal lifecycle transition")

    def _verify_outcome_artifacts(
        self,
        payload: Mapping[str, Any],
        outcome: AgentOutcome,
        additional_artifacts: Sequence[AgentArtifact] = (),
    ) -> list[dict[str, Any]]:
        existing = {item["path"]: item for item in payload["sealed_artifacts"]}
        additions: list[dict[str, Any]] = []
        total = sum(item["size"] for item in payload["sealed_artifacts"])
        # An agent's own artifact keeps the agent artifact limit; a host-derived
        # one (each file of a verified Make product tree) the sealed CAD limit.
        limits = [MAX_AGENT_ARTIFACT_BYTES] * len(outcome.artifacts) + [
            max(MAX_AGENT_ARTIFACT_BYTES, MAX_CAD_FILE_BYTES)
        ] * len(additional_artifacts)
        for artifact, limit in zip(tuple(outcome.artifacts) + tuple(additional_artifacts), limits):
            relative = _safe_relative(artifact.path, "agent artifact path")
            content, size = _read_relative_regular(self.run_root, relative, limit)
            _reject_private_agent_bytes(artifact.path, content)
            if _sha256(content) != artifact.sha256:
                raise ArtifactError("agent artifact hash does not match its bytes")
            previous = existing.get(artifact.path)
            if previous is not None and previous["sha256"] != artifact.sha256:
                raise ArtifactError("a sealed artifact path cannot be reused for changed bytes")
            if previous is None:
                additions.append(
                    {"path": artifact.path, "sha256": artifact.sha256, "size": size}
                )
                total += size
        if not _uses_token_budget(payload, self._budget_authority) and total > MAX_AGENT_REFERENCED_BYTES:
            raise ArtifactError("agent run referenced artifacts exceed their total limit")
        return additions

    def apply_outcome(
        self,
        value: AgentOutcome | Mapping[str, Any],
        *,
        gate: Optional[DeterministicGateReceipt] = None,
        gate_subject_sha256: Optional[str] = None,
        additional_artifacts: Sequence[AgentArtifact] = (),
    ) -> AgentRunCheckpoint:
        outcome = value if isinstance(value, AgentOutcome) else AgentOutcome.from_mapping(value)
        payload = self._load()
        self._validate_current_outcome(payload, outcome)
        host_artifacts = tuple(additional_artifacts)
        if not _uses_token_budget(payload, self._budget_authority) and len(host_artifacts) > MAX_HOST_SEALED_ARTIFACTS_PER_GATE:
            raise ArtifactError("host gate selected too many artifacts to seal")
        if not all(isinstance(item, AgentArtifact) for item in host_artifacts):
            raise ContractError("additional artifacts must use AgentArtifact values")
        if outcome.status != "ready" and host_artifacts:
            raise TransitionError("only a ready gated outcome may seal additional artifacts")
        outcome_paths = {item.path for item in outcome.artifacts}
        host_paths = [item.path for item in host_artifacts]
        if len(host_paths) != len(set(host_paths)) or outcome_paths & set(host_paths):
            raise ArtifactError("gate artifact paths must be unique")
        for artifact in host_artifacts:
            parts = _safe_relative(artifact.path, "host gate artifact path").parts
            if len(parts) < 3 or parts[:2] != ("artifacts", outcome.stage):
                raise ArtifactError(
                    "host gate artifacts must live under artifacts/%s" % outcome.stage
                )
        all_artifacts = tuple(outcome.artifacts) + host_artifacts
        additions = self._verify_outcome_artifacts(
            payload, outcome, additional_artifacts=host_artifacts
        )
        if outcome.status != "ready":
            if gate is not None:
                raise TransitionError("waiting or failed outcomes cannot consume a gate")
            updated = dict(payload)
            updated["sealed_artifacts"] = payload["sealed_artifacts"] + additions
            updated["status"] = outcome.status
            updated["needs"] = list(outcome.needs)
            updated["last_outcome_sha256"] = outcome.sha256
            updated["history"] = payload["history"] + [
                {
                    "stage": outcome.stage,
                    "status": outcome.status,
                    "outcome_sha256": outcome.sha256,
                    "artifact_paths": [item.path for item in outcome.artifacts],
                    "gate_sha256": None,
                    "transition": None,
                }
            ]
            self._write_next(payload, updated)
            return self.snapshot()

        if not isinstance(gate, DeterministicGateReceipt):
            raise TransitionError("a host deterministic gate receipt is required")
        if gate_subject_sha256 is None:
            subject = self.expected_gate_subject_sha256()
        else:
            subject = require_sha256(
                gate_subject_sha256, "expected deterministic gate subject sha256"
            )
        if (
            gate.stage != outcome.stage
            or gate.outcome_sha256 != outcome.sha256
            or gate.subject_sha256 != subject
        ):
            raise TransitionError("deterministic gate is not bound to this exact outcome")
        backward_revision = (
            outcome.stage == "playtest"
            and outcome.proposed_transition in ("make", "invent")
        ) or (
            outcome.stage == "make"
            and outcome.proposed_transition == "invent"
            and _allows_make_invent_revision(payload)
        )
        if backward_revision:
            if gate.passed:
                if outcome.stage == "playtest":
                    raise TransitionError("passing Playtest must advance to Release")
                raise TransitionError("passing Make must advance to its next stage")
            if (not _uses_token_budget(payload, self._budget_authority)
                    and payload["round_index"] >= payload["max_rounds"]):
                raise TransitionError("Invent-Make-Playtest round budget is exhausted")
        elif not gate.passed:
            raise TransitionError("a failed deterministic gate cannot advance")

        updated = dict(payload)
        updated["sealed_artifacts"] = payload["sealed_artifacts"] + additions
        stage_artifacts = {
            stage: list(paths) for stage, paths in payload["stage_artifacts"].items()
        }
        invalidated = set(payload["invalidated_stages"])
        if outcome.stage in ("invent", "make"):
            old_paths = stage_artifacts.get(outcome.stage)
            old_binding: tuple[tuple[str, str], ...] = ()
            if old_paths:
                by_path = {item["path"]: item for item in payload["sealed_artifacts"]}
                old_binding = tuple(
                    (path, by_path[path]["sha256"]) for path in old_paths
                )
            new_binding = tuple(
                (artifact.path, artifact.sha256) for artifact in all_artifacts
            )
            if old_binding and old_binding != new_binding:
                downstream = (
                    _DOWNSTREAM_OF_INVENT
                    if outcome.stage == "invent"
                    else _DOWNSTREAM_OF_MAKE
                )
                for stage in downstream:
                    stage_artifacts.pop(stage, None)
                    invalidated.add(stage)
        stage_artifacts[outcome.stage] = [item.path for item in all_artifacts]
        invalidated.discard(outcome.stage)

        transition = outcome.proposed_transition
        round_index = payload["round_index"]
        status = "active"
        next_stage = transition
        if (
            outcome.stage in ("wish", "invent")
            and transition == "make"
            and round_index == 0
        ):
            round_index = 1
        elif (
            outcome.stage == "playtest" and transition in ("make", "invent")
        ) or (outcome.stage == "make" and transition == "invent"):
            round_index += 1
            invalidation = (
                ("invent", *_DOWNSTREAM_OF_INVENT)
                if transition == "invent"
                else _DOWNSTREAM_OF_MAKE
            )
            for stage in invalidation:
                invalidated.add(stage)
            next_stage = transition
        elif transition == "complete":
            next_stage = outcome.stage
            status = "complete"

        updated["stage"] = next_stage
        updated["status"] = status
        updated["needs"] = []
        updated["round_index"] = round_index
        updated["stage_artifacts"] = stage_artifacts
        updated["invalidated_stages"] = [
            stage for stage in AGENT_RUN_STAGES if stage in invalidated
        ]
        updated["last_outcome_sha256"] = outcome.sha256
        updated["history"] = payload["history"] + [
            {
                "stage": outcome.stage,
                "status": outcome.status,
                "outcome_sha256": outcome.sha256,
                "artifact_paths": [item.path for item in all_artifacts],
                "gate_sha256": gate.sha256,
                "gate_id": gate.gate_id,
                "gate_passed": gate.passed,
                "gate_evidence_sha256": gate.evidence_sha256,
                "transition": transition,
            }
        ]
        self._write_next(payload, updated)
        return self.snapshot()

    def complete_legacy_release(self) -> AgentRunCheckpoint:
        """Migrate one historical Deliver checkpoint to terminal Release.

        The native host calls this only after revalidating the sealed Release
        and obtaining an exact, authenticated public Factory receipt.  No
        physical Deliver effect is inferred or performed.
        """

        payload = self._load()
        if (
            payload["stage"] != "deliver"
            or payload["status"] not in ("active", "waiting", "complete")
            or not payload["stage_artifacts"].get("release")
            or "release" in payload["invalidated_stages"]
            or _TERMINAL_RELEASE_MARKER
            in {item["path"] for item in payload["inputs"]}
        ):
            raise TransitionError(
                "legacy Deliver migration requires one current sealed Release"
            )
        updated = dict(payload)
        updated["stage"] = "release"
        updated["status"] = "complete"
        updated["needs"] = []
        updated["invalidated_stages"] = [
            stage
            for stage in AGENT_RUN_STAGES
            if stage in payload["invalidated_stages"]
        ]
        updated["history"] = payload["history"] + [
            {
                "stage": "release",
                "status": "legacy-terminal-migration",
                "outcome_sha256": payload["last_outcome_sha256"],
                "artifact_paths": list(payload["stage_artifacts"]["release"]),
                "gate_sha256": None,
                "transition": "complete",
            }
        ]
        self._write_next(payload, updated)
        return self.snapshot()

    def resume(self) -> AgentRunCheckpoint:
        payload = self._load()
        if payload["status"] != "waiting":
            raise TransitionError("only a waiting agent run can be resumed")
        updated = dict(payload)
        updated["status"] = "active"
        updated["needs"] = []
        updated["history"] = payload["history"] + [
            {
                "stage": payload["stage"],
                "status": "resumed",
                "outcome_sha256": payload["last_outcome_sha256"],
                "artifact_paths": [],
                "gate_sha256": None,
                "transition": None,
            }
        ]
        self._write_next(payload, updated)
        return self.snapshot()


__all__ = [
    "AGENT_OUTCOME_STATUSES",
    "AGENT_RUN_STAGES",
    "AgentArtifact",
    "AgentOutcome",
    "AgentRun",
    "AgentRunCheckpoint",
    "DeterministicGateReceipt",
]
