"""Trusted host for one native coding-agent session per Wish.

This module deliberately contains no Match, Invent, Make, or Playtest
reasoning.  It creates the private filesystem protocol, binds a native Codex
session to those exact bytes, and exposes a redacted status view.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import tempfile
import time
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, Callable, Mapping, Optional, Sequence

from workshop._validation import require_sha256, utc_now

try:
    import fcntl
except ImportError:  # pragma: no cover - Codex CLI hosts are currently POSIX
    fcntl = None  # type: ignore[assignment]

from workshop.errors import (
    AmbiguousEffectError,
    ArtifactError,
    ContractError,
    StateConflict,
    TransitionError,
    WorkshopError,
)
from workshop.artifacts import build_artifact_manifest
from workshop.contributors import (
    parse_taste_bytes,
)
from workshop.integrations.factory import (
    FACTORY_CONTENT_MAPPING,
    build_release_handoff,
    release_extra_materials,
    FactoryReleaseWriter,
    FactoryAgentSession,
    FactoryAuthenticationError,
    FactoryCredentialRejected,
    FactoryPublicationPending,
    FactoryPublicTransition,
    factory_credentials_from_environment,
    urllib_project_file_transport,
    urllib_transport,
)
from workshop.integrations.factory_listing import (
    FactoryListingUpdate,
    ListingUpdateBindings,
    ListingUpdatePlan,
    append_publication_version,
    listing_update_version,
    read_only_transport,
)
from workshop.integrations.git import (
    GitPushError,
    push_toy_directory,
)
from workshop.invent.native import NativeInvented
from workshop.invent.gamevault import (
    GameVaultClient,
    GameVaultError,
    GameVaultUnavailable,
    default_client as default_gamevault_client,
)
from workshop.invent.vault import (
    MAX_PACKED_BYTES,
    RUN_VAULT_PATH,
    RUN_VAULT_TOOL_PATH,
    Vault,
    VaultError,
)
from workshop.make.assembly_package import (
    ASSEMBLY_PACKAGE_PATH,
    is_assembly_package,
    missing_production_parts,
    occurrences_missing_colour_names,
    read_assembly_package,
)
from workshop.make.cad.filament_names import BAMBU_COLOUR_NAMES, CATALOGUE_COLOUR_NAMES
from workshop.make.cad.step_color import read_step_part_colors
from workshop.release.renders import (
    host_renders_stage_input,
    load_host_renders,
    render_made_product,
    verified_render_bytes,
    verified_render_sources,
)
from workshop.make.native import NativeMade, validate_build_groups
from workshop.make.role_agents import make_role_agent_files
from workshop.make.print_sheets import verify_made_print_sheets
from workshop.make.kit_tree import verify_made_tree
from workshop.make.kit_print import verify_made_print_layout
from workshop.make.kit_manual import verify_made_manual
from workshop.make.power import verify_made_power
from workshop.make.bought_model import verify_made_bought
from workshop.make.seed_check import verify_made_seed
from workshop.make.blocked_reports import (
    run_blocked_reports,
    verify_no_open_blocked_reports,
)
from workshop.make.make_round_guard import LEDGER_READ_LOG_NAME
from workshop.runtime.make_round_hook import MAKE_ROUND_GUARD_DIRECTORY
from workshop.make.seeded_batch import module_sha256 as seeded_batch_module_sha256
from workshop.workflow import seeded_batch_host
from workshop.make.contract_amendments import (
    AMENDMENT_LEDGER_NAME,
    OWNER_AMENDMENT_KIND,
    OWNER_AMENDMENTS_MARKER,
    apply_owner_amendments,
    contract_digest,
    contract_in_effect,
    owner_affects,
    owner_closure_refusal,
    owner_contract_changes,
    owner_objective,
    read_amendment_ledger,
    replay_contract_amendments,
    run_contract_amendments,
    verify_contract_amendments,
)
from workshop.make.role_guard import (
    boundary_refusals,
    contract_reviewer_check,
    MAKE_ROUND_GUARD_MANAGER_IDS,
    verify_component_round_nonces,
    verify_make_round_guard,
)
from workshop.make.revision import (
    MAKE_INVENT_REVISION_CAPABILITY_PATH,
    NativeMakeInventRevision,
)
from workshop.make.native_gate import (
    NATIVE_CAD_VERIFIER_PATH,
    NativeCadGateError,
    NativeMadeTreeGateError,
    verify_native_made_cad,
)
from workshop.match.native import (
    NativeMatchAssignment,
    InventorRoster,
    InventorRosterEntry,
)
from workshop.workflow.inventor_selection import (
    INVENTOR_SELECTION_MARKER_NAME,
    INVENTOR_SELECTION_RECEIPT_NAME,
    MAX_SELECTION_BYTES,
    assignment_from_receipt,
    pinned_selection_receipt,
    selection_enabled,
    selection_packet,
    selection_prompt,
    selection_receipt,
)
from workshop.playtest.native import NativePlaytested
from workshop.playtest.vault_evidence import (
    build_rows,
    gamevault_design,
    gamevault_dismissals,
    gamevault_rows,
)
from workshop.make.vault_lessons import (
    build_make_rows,
    gamevault_make_design,
    gamevault_make_rows,
    make_lessons,
)
from workshop.product import ToyBlueprint
from workshop.product.blueprints import SCORE_AMBIGUOUS_SPREAD
from workshop.release.contracts import ProductRelease, ReleaseContext
from workshop.release.direct_publish import (
    load_published_record,
    published_design,
    record_archive_publication,
)
from workshop.release.manual_design import (
    MANUAL_DESIGN_EVIDENCE_PATH,
    validate_bound_manual_design_evidence,
)
from workshop.release.native import (
    DIRECT_RELEASE_PLAYTEST_STATUS,
    DIRECT_RELEASE_PRODUCT_SCHEMA_VERSION,
    MAKE_OUTPUT_RELEASE_PACKAGE_ROOT,
    MAX_NATIVE_RELEASE_CONTRACT_BYTES,
    NATIVE_RELEASE_LEGACY_MANUAL_PATH,
    NATIVE_RELEASE_MANUAL_PATH,
    NATIVE_RELEASE_PLAYTEST_OMISSION_PATH,
    NativeRelease,
    NativeReleasePackage,
    prepare_make_output_release,
    read_native_release,
)
from workshop.release.verification import try_materialize_digital_verification
from workshop.release.public_archive import (
    UNRELEASED_PUBLICATION_STATUS,
    unreleased_public_slug,
)
from workshop.release.public_example import (
    contract_assembly_text,
    contract_infill_percent,
    contract_print_settings,
    materialize_public_example_if_source_checkout,
)
from workshop.runtime import (
    CodexInvocationError,
    CodexRecoverableInvocationError,
    CodexNativeSessionLauncher,
    CodexNativeSessionOutcome,
    CODEX_FAILURE_DIAGNOSTIC_FILENAME,
    CODEX_FAILURE_DIAGNOSTIC_KIND,
    DEFAULT_MANAGER_ID,
    EffectLedger,
    MAX_CODEX_FAILURE_DIAGNOSTIC_BYTES,
    NativeManagerInvocationError,
    NativeManagerRecoverableError,
    Receipt,
    factory_credential_environment,
    factory_service_credential_environment,
    manager_launcher,
    manager_runtime_selection,
    manager_spec,
)
from workshop.runtime.managers import (
    MAX_NATIVE_TURN_SECONDS,
    NATIVE_TOKEN_USAGE_FIELDS,
    NativeManagerUsageLimitError,
    NativeSessionLauncher,
)
from workshop.runtime.agent_assets import (
    parse_inventor_custom_agent_bytes,
    product_run_agent_assets,
)
from workshop.runtime.package_data import (
    default_workshop_home,
    packaged_inventors_root,
    product_run_domain_skill_roots,
)
from workshop.runtime.progress import (
    NATIVE_PROGRESS_FILENAME,
    SAFE_NATIVE_ACTIVITY_CLASSES,
    WISH_RUN_TIMING_RECORD_FILENAME,
    NativeRunProgress,
    WishRunTimingEvent,
    WishRunTimingObserver,
    WishRunTimingPending,
    begin_native_progress,
    native_progress_turn_floor,
    read_wish_run_timing_record,
    record_wish_run_timing_event,
    trusted_native_progress,
    wish_run_timing_span,
    write_native_progress,
)
from workshop.wish import Wish
from workshop.wish.contracts import MAX_OBJECTIVE_CHARS
from workshop.wish.design_contract import parse_design_contract
from workshop.workflow.agent_run import (
    AgentArtifact,
    AgentOutcome,
    AgentRun,
    AgentRunCheckpoint,
    DeterministicGateReceipt,
    MIN_AGENT_TURN_SECONDS,
    SEED_REVIEW_APPROVED_PROOF,
    frozen_seed_batch,
    frozen_seed_review,
)
from workshop.workflow.budgets import (
    BUDGETS_CAPABILITY_PATH,
    LIFETIME_BUDGETS_CAPABILITY_PATH,
    LifetimeBudget,
    LifetimeTurnBudget,
    TURN_BUDGETS_CAPABILITY_PATH,
    MAX_BUDGETED_TURNS,
    MAX_TURN_SECONDS,
    SPARK_BUDGETED_TURN_SECONDS,
    CommandBudget,
    uses_command_budget,
)
from workshop.workflow.token_budget import (
    ProductTokenBudget, TOKEN_BUDGET_CAPABILITY_PATH, DEFAULT_PRODUCT_TOKENS, validate_limit,
)
from workshop.workflow.reasoning_override import (
    REASONING_OVERRIDE_NAME, append_reasoning_override, reasoning_override_binding,
    validate_reasoning_override, validate_reasoning_selection,
)
from workshop.runtime.codex_usage import (
    UsageNotReady,
    UsageUnavailable,
    read_product_usage,
    supports_rollout_usage_version,
)
from workshop.workflow.effort import (
    DEEP_AUTO_COMPACT_TOKEN_LIMIT,
    DEEP_ECONOMICS_CAPABILITY_PATH,
    DEEP_ECONOMICS_V1_CAPABILITY_PATH,
    DEEP_ECONOMICS_V2_CAPABILITY_PATH,
    DEEP_ECONOMICS_V3_CAPABILITY_PATH,
    DEEP_ECONOMICS_V4_CAPABILITY_PATH,
    DEEP_ECONOMICS_V5_CAPABILITY_PATH,
    DEEP_ECONOMICS_V6_CAPABILITY_PATH,
    DEEP_ECONOMICS_V7_CAPABILITY_PATH,
    DEEP_ECONOMICS_V8_CAPABILITY_PATH,
    DEEP_ECONOMICS_V9_CAPABILITY_PATH,
    DEEP_ECONOMICS_V10_CAPABILITY_PATH,
    DEEP_ECONOMICS_V11_CAPABILITY_PATH,
    DEEP_ECONOMICS_V12_CAPABILITY_PATH,
    DEEP_ECONOMICS_V13_CAPABILITY_PATH,
    DEEP_ECONOMICS_V14_CAPABILITY_PATH,
    DEEP_INITIAL_MAKE_PROOF_TIMEOUT_SECONDS,
    DEEP_LEGACY_AUTO_COMPACT_TOKEN_LIMIT,
    DEEP_MAKE_AUTO_COMPACT_TOKEN_LIMIT,
    DEEP_NATIVE_TURN_LIMIT,
    DEEP_NATIVE_TURN_TIMEOUT_SECONDS,
    DEEP_V1_AUTO_COMPACT_TOKEN_LIMIT,
    DEEP_V1_NATIVE_TURN_LIMIT,
    DEEP_V5_INITIAL_INVENT_TIMEOUT_SECONDS,
    DEEP_V5_INITIAL_MAKE_PROOF_TIMEOUT_SECONDS,
    DEEP_V8_INITIAL_MAKE_PROOF_TIMEOUT_SECONDS,
    DEEP_V10_INITIAL_FINAL_MAKE_TIMEOUT_SECONDS,
    DEEP_V11_INITIAL_FINAL_MAKE_TIMEOUT_SECONDS,
    DEEP_V12_INITIAL_FINAL_MAKE_TIMEOUT_SECONDS,
    DEEP_V13_INITIAL_FINAL_MAKE_TIMEOUT_SECONDS,
    DEEP_V5_INVENT_RECOVERY_TIMEOUT_SECONDS,
    EFFORT_ROUTE_CAPABILITY_PATH,
    SPARK_AUTO_COMPACT_TOKEN_LIMIT,
    SPARK_ECONOMICS_CAPABILITY_PATH,
    SPARK_ECONOMICS_V1_CAPABILITY_PATH,
    SPARK_ECONOMICS_V2_CAPABILITY_PATH,
    SPARK_ECONOMICS_V3_CAPABILITY_PATH,
    SPARK_NATIVE_TURN_TIMEOUT_SECONDS,
    SPARK_V4_AUTO_COMPACT_TOKEN_LIMIT,
    CONTEXT_COMPACTION_CAPABILITY_PATH,
    WIDE_AUTO_COMPACT_TOKEN_LIMIT,
    workshop_effort,
)
from workshop.workflow.proposals import (
    AgentOutcomeProposal,
    read_agent_outcome_proposal,
    read_bounded_json_artifact,
)
from workshop.workflow.stage_gates import (
    StageGateDecision,
    StageGateEvidence,
    evaluate_invent_stage,
    evaluate_match_stage,
    evaluate_routed_invent_stage,
    invent_gate_subject_sha256,
    match_gate_subject_sha256,
)


_RUN_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,255}$")
_INSTRUCTION_HASH_DOMAIN = b"autonomous-workshop/product-run-instructions/v1\0"
_STAGE_INPUT_NAME = "STAGE.json"
_AGENT_OUTCOME_NAME = "agent-outcome.json"
_AUTHORIZATION_NAME = "authorization.json"
_RELEASE_EFFECT_WAIT_NAME = "release-effect-wait.json"
_PUBLIC_EXAMPLE_STATUS_NAME = "public-example.json"
_NATIVE_TOKEN_USAGE_NAME = "native-token-usage.json"
_NATIVE_TOKEN_USAGE_KIND = "autonomous-workshop.native-token-usage"
_NATIVE_TOKEN_SUMMARY_KIND = "autonomous-workshop.native-token-summary"
_NATIVE_TOKEN_STAGES = ("match", "invent", "make", "playtest", "release")
_CAD_GATE_REJECTIONS_DIRECTORY = "cad-gate-rejections"
_CAD_GATE_REJECTION_KIND = "autonomous-workshop.cad-gate-rejection"
_MAKE_PROPOSAL_REJECTIONS_DIRECTORY = "make-proposal-rejections"
_MAKE_PROPOSAL_REJECTION_KIND = "autonomous-workshop.make-proposal-rejection"
_MAKE_PROPOSAL_REJECTION_HEAD_KIND = (
    "autonomous-workshop.make-proposal-rejection-head"
)
_PLAYTEST_PROPOSAL_REJECTIONS_DIRECTORY = "playtest-proposal-rejections"
_PLAYTEST_PROPOSAL_REJECTION_KIND = (
    "autonomous-workshop.playtest-proposal-rejection"
)
_PLAYTEST_PROPOSAL_REJECTION_HEAD_KIND = (
    "autonomous-workshop.playtest-proposal-rejection-head"
)
_STAGE_INPUT_KIND = "autonomous-workshop.stage-input"
_MAKE_PROOF_READY_NAME = ".make-proof-ready.json"
_MAKE_PROOF_ACCEPTANCES_DIRECTORY = "make-proof-acceptances"
_MAKE_PROOF_ACCEPTANCE_KIND = "autonomous-workshop.make-proof-acceptance"
_MAKE_PROOF_ARTIFACT_NAMES = (
    "proof.py",
    "state-0.step.py",
    "state-1.step.py",
    "state-2.step.py",
    "state-0.step",
    "state-1.step",
    "state-2.step",
    "held.png",
    "signature.png",
    "finding.json",
)
_AUTHORIZATION_KIND = "autonomous-workshop.run-authorization"
_SUBJECT_KIND = "autonomous-workshop.stage-gate-subject"
_MAX_STAGE_INPUT_BYTES = 512 * 1024
_MAX_CAD_GATE_REJECTION_BYTES = 64 * 1024
# Legacy non-token runs retain the bounded rejection counter. Token-budget
# runs record the counter for diagnostics without using it as a spending cap.
_MAX_CAD_GATE_REJECTIONS = 8
_MAX_CAD_GATE_DIAGNOSTIC_JSON_BYTES = 8 * 1024
_MAX_MAKE_PROPOSAL_REJECTION_BYTES = 256 * 1024
_MAX_MAKE_PROPOSAL_REJECTION_FEEDBACK_CHARS = 2_000
# Issue #231: a rejection names the host check that refused the proposal,
# its own message (which names the field and file) and the exception that
# caused it, each bounded host text, never model or provider prose.
_MAKE_REJECTION_DIAGNOSTIC_KEYS = frozenset({"check", "message", "cause"})
_MAX_MAKE_REJECTION_CHECK_CHARS = 160
_MAX_MAKE_REJECTION_DETAIL_CHARS = 600
_MAX_MAKE_PROPOSAL_REJECTIONS = 32
_MAX_PLAYTEST_PROPOSAL_REJECTION_BYTES = 256 * 1024
_MAX_PLAYTEST_PROPOSAL_REJECTIONS = 32
_MAX_LEGACY_CAD_GATE_EVIDENCE_BYTES = 3 * 1024 * 1024
_MAX_NATIVE_TURNS = 32
_MAX_CONSECUTIVE_UNFINISHED_NATIVE_TURNS = 3
_MAX_CONSECUTIVE_RECOVERABLE_NATIVE_TURNS = 2
_RECOVERABLE_BACKOFF_BASE_SECONDS = 1.0
_RECOVERABLE_BACKOFF_MAX_SECONDS = 30.0
_RECOVERABLE_BACKOFF_JITTER_MIN = 0.75
_RECOVERABLE_BACKOFF_JITTER_SPAN = 0.5
_FACTORY_CREDENTIALS_NEED = (
    "Factory credentials for Workshop publication are missing or malformed; run "
    "`workshop login <inventor-id>` in an interactive terminal, then resume this run."
)
_FACTORY_PUBLICATION_NEED = (
    "Factory publication could not be verified; restore server connectivity, "
    "then resume this run. Workshop will perform authenticated reconciliation "
    "of the existing effect before any retry."
)
_FACTORY_PUBLICATION_PENDING_REASON = (
    "Factory publication is pending: it may already be live, and no "
    "authenticated readback proves it yet. Nothing failed and it will not be "
    "resent. A later run of the same command settles it by authenticated "
    "reconciliation."
)
_LEGACY_RELEASE_UPGRADE_NEED = (
    "This historical run has an obsolete Release contract. It remains readable, "
    "but it cannot complete today's Workshop until it has a validated MANUAL.pdf "
    "and current-tier, digitally verified CAD evidence."
)
_PRODUCT_RUN_FINALIZER_INPUT = (
    ".agents/skills/autonomous-workshop/scripts/stage_proposal.py"
)
_PRODUCT_RUN_MAKE_ROUND_INPUT = ".agents/skills/make-round/scripts/make_round"
_PRODUCT_RUN_PDF_VALIDATOR_INPUT = (
    ".agents/skills/autonomous-workshop/scripts/pdf_validator.py"
)
_PRODUCT_RUN_MANUAL_DESIGN_EVIDENCE_INPUT = (
    ".agents/skills/autonomous-workshop/references/manual-design-evidence-v1.md"
)
_PRODUCT_RUN_TERMINAL_RELEASE_INPUT = (
    ".agents/skills/autonomous-workshop/references/release-terminal-v1.md"
)
_PRODUCT_RUN_DIRECT_RELEASE_INPUT = (
    ".agents/skills/autonomous-workshop/references/direct-release-v1.md"
)
_PRODUCT_RUN_EFFORT_ROUTES_INPUT = EFFORT_ROUTE_CAPABILITY_PATH
_MAKE_PROPOSAL_REJECTION_FEEDBACK = {
    "make-inventor-selection-mismatch": (
        "Make's selection fields differ from Workshop's accepted assignment. "
        "Copy selected_inventor_id and ranking exactly from "
        "STAGE.json inputs.workshop_selection.assignment into the existing "
        "creative source and rerun the Make finalizer. This is a selection "
        "handoff repair; do not regenerate CAD, images, or product geometry."
    ),
    "make-product-metadata-invalid": (
        "The host rejected product.json metadata. Add both title and summary "
        "as non-empty text values of at most 2000 characters, then rerun "
        "the Make finalizer so made.json, its manifest, and agent-outcome.json "
        "are regenerated from the repaired bytes."
    ),
    "make-artifact-invalid": (
        "The host could not safely identify the exact Make artifact tree. "
        "Repair the product files and rerun the Make finalizer so every "
        "artifact binding and hash is regenerated from the current bytes."
    ),
    "make-contract-invalid": (
        "The host rejected the agent-authored Make contract. Repair the Make "
        "product and rerun the Make finalizer so made.json and agent-outcome.json "
        "are regenerated from one internally consistent artifact tree."
    ),
    "make-production-parts-missing": (
        "The sealed assembled.step.json lists two or more occurrences, so the "
        "shop needs one production solid per occurrence. Write each occurrence "
        "as parts/<occurrence-name>.step (one solid each, named exactly as in "
        "the package) inside the product root, then rerun the Make finalizer."
    ),
    "make-part-colours-missing": (
        "The sealed assembled.step.json lists two or more occurrences, so every "
        "printed part must carry a sealed surface colour: set part.color = "
        "Color(r, g, b) on each leaf part with channels 0..1 taken directly "
        "from the sRGB hex you want the shop to show, regenerate the STEP and "
        "the assembly-package, then rerun the Make finalizer."
    ),
    "make-part-colour-names-invalid": (
        "The sealed assembled.step.json lists two or more occurrences, so every "
        "occurrence name must end in the filament colour that part prints in: "
        "<part>_<colour>, as in arm_black, leg_dark_brown, canopy_misty_blue. "
        "The colour has to be one the shop stocks: the owner's catalogue colour "
        "the Design Contract names (%s), or a Bambu stock colour (%s); the part "
        "half before it must not be empty. Rename the assembly labels in the CAD source so the "
        "regenerated assembled.step and assembly-package carry the new names, "
        "rename each parts/<occurrence-name>.step to match, then rerun the Make "
        "finalizer."
    )
    % (", ".join(CATALOGUE_COLOUR_NAMES), ", ".join(BAMBU_COLOUR_NAMES)),
}
_PLAYTEST_PROPOSAL_REJECTION_FEEDBACK = {
    "playtest-artifact-invalid": (
        "The host could not safely reopen the exact Playtest evidence sealed by "
        "the finalizer. Replace missing, linked, special, or subsequently changed "
        "evidence with stable regular files, then rerun the Playtest finalizer. "
        "After it succeeds, return control immediately without changing evidence."
    ),
    "playtest-contract-invalid": (
        "The host rejected the agent-authored Playtest contract or its binding to "
        "the current Made revision. Repair the configs, evidence, or authored "
        "source, rerun the Playtest finalizer, and return control immediately."
    ),
}

# These are the only deterministic-test seams in the required publication
# path.  Tests may replace outbound HTTP while retaining the production
# Factory session, handoff writer, effect ledger, reconciliation, publication,
# public readback, and receipt validation code.
_FACTORY_TRANSPORT = urllib_transport
_FACTORY_PROJECT_FILE_TRANSPORT = urllib_project_file_transport


def _factory_transport_overrides() -> dict[str, Any]:
    """Return only explicitly replaced outbound Factory transports."""

    overrides: dict[str, Any] = {}
    if _FACTORY_TRANSPORT is not urllib_transport:
        overrides["transport"] = _FACTORY_TRANSPORT
    if _FACTORY_PROJECT_FILE_TRANSPORT is not urllib_project_file_transport:
        overrides["project_file_transport"] = _FACTORY_PROJECT_FILE_TRANSPORT
    return overrides


class _FactoryCredentialsUnavailable(Exception):
    """Signal that required publication cannot begin without host credentials."""

    def __init__(self, inventor_id: str) -> None:
        self.inventor_id = inventor_id
        super().__init__(_FACTORY_CREDENTIALS_NEED)


class _RequiredPublicationUnavailable(Exception):
    """Required publication is unverified and must remain resumable at Release."""


class _PublicationOutcomePending(_RequiredPublicationUnavailable, WishRunTimingPending):
    """A sent publication is unproven, and a later run reconciles it."""


class _LegacyReleaseUpgradeRequired(Exception):
    """A frozen historical proposal cannot satisfy today's terminal Release."""


@dataclass(frozen=True)
class _VerifiedRelease:
    """Exact local Release bytes plus the context needed by its public effect."""

    release: NativeRelease
    package: NativeReleasePackage
    product_release: ProductRelease
    made: NativeMade
    inventor_id: str
    assignment: NativeMatchAssignment
    blueprint: ToyBlueprint
    inventor_binding: Any


class _RecoverableNativeTurn(WorkshopError):
    """Internal typed signal for a checkpoint-bound turn continuation."""


class _NativeUsageLimitStop(WorkshopError):
    """Internal typed signal: the provider's account usage limit refused a turn."""


class _MakeProposalRejected(Exception):
    """A valid Make envelope whose agent-authored candidate failed its contract."""

    def __init__(
        self,
        failure_code: str,
        feedback: str,
        diagnostic: Optional[Mapping[str, Any]] = None,
    ) -> None:
        self.failure_code = failure_code
        self.feedback = feedback
        self.diagnostic = diagnostic
        super().__init__(failure_code)


class _PlaytestProposalRejected(Exception):
    """A valid Playtest envelope whose untrusted candidate failed its contract."""

    def __init__(self, failure_code: str, feedback: str) -> None:
        self.failure_code = failure_code
        self.feedback = feedback
        super().__init__(failure_code)


@dataclass(frozen=True)
class NativeRunPaths:
    """Private sibling roots for agent-visible work and host-only state."""

    workspace: Path
    host_state: Path


class _NativeProgressTracker:
    """Best-effort writer for bounded host-selected progress classes."""

    def __init__(
        self,
        path: Path,
        progress: Optional[NativeRunProgress],
    ) -> None:
        self.path = path
        self.progress = progress
        self._last_write = time.monotonic()

    @classmethod
    def begin(
        cls,
        paths: NativeRunPaths,
        checkpoint: AgentRunCheckpoint,
    ) -> "_NativeProgressTracker":
        path = paths.host_state / NATIVE_PROGRESS_FILENAME
        previous = trusted_native_progress(
            path,
            product_id=checkpoint.product_id,
            wish_sha256=checkpoint.wish_sha256,
            checkpoint_sha256=checkpoint.checkpoint_sha256,
            checkpoint_stage=checkpoint.stage,
        )
        try:
            progress = begin_native_progress(
                previous,
                product_id=checkpoint.product_id,
                wish_sha256=checkpoint.wish_sha256,
                checkpoint_sha256=checkpoint.checkpoint_sha256,
                checkpoint_stage=checkpoint.stage,
                native_turn_floor=native_progress_turn_floor(path),
            )
            if not write_native_progress(
                path,
                progress,
                establish_generation=True,
            ):
                progress = None
        except (OSError, WorkshopError):
            progress = None
        return cls(path, progress)

    @classmethod
    def existing(
        cls,
        paths: NativeRunPaths,
        checkpoint: AgentRunCheckpoint,
    ) -> "_NativeProgressTracker":
        path = paths.host_state / NATIVE_PROGRESS_FILENAME
        return cls(
            path,
            trusted_native_progress(
                path,
                product_id=checkpoint.product_id,
                wish_sha256=checkpoint.wish_sha256,
                checkpoint_sha256=checkpoint.checkpoint_sha256,
                checkpoint_stage=checkpoint.stage,
            ),
        )

    def observe(self, activity: str) -> None:
        progress = self.progress
        if progress is None:
            return
        now = time.monotonic()
        if (
            activity not in ("finalizing", "completed", "failed")
            and now - self._last_write < 1.0
        ):
            return
        try:
            progress = progress.observe(activity)
            if not write_native_progress(self.path, progress):
                self.progress = None
                return
        except (OSError, WorkshopError):
            self.progress = None
            return
        self.progress = progress
        self._last_write = now

    def rebind(
        self,
        checkpoint: AgentRunCheckpoint,
        *,
        activity: Optional[str] = None,
    ) -> None:
        progress = self.progress
        if progress is None:
            return
        if (
            progress.product_id != checkpoint.product_id
            or progress.wish_sha256 != checkpoint.wish_sha256
        ):
            self.progress = None
            return
        try:
            progress = progress.rebind(
                checkpoint_sha256=checkpoint.checkpoint_sha256,
                checkpoint_stage=checkpoint.stage,
                activity=activity,
            )
            if not write_native_progress(self.path, progress):
                self.progress = None
                return
        except (OSError, WorkshopError):
            self.progress = None
            return
        self.progress = progress
        self._last_write = time.monotonic()


@contextmanager
def _native_run_mutation_lock(paths: NativeRunPaths):
    """Fail closed when another host process is mutating this Wish.

    The kernel releases the advisory lock if its owner exits or crashes, so a
    stale lock file never grants or blocks authority by itself.
    """

    if fcntl is None:
        raise StateConflict("native run mutation locking is unavailable")
    lock_path = paths.host_state / "mutation.lock"
    flags = os.O_RDWR | os.O_CREAT | getattr(os, "O_CLOEXEC", 0)
    flags |= getattr(os, "O_NOFOLLOW", 0)
    try:
        descriptor = os.open(str(lock_path), flags, 0o600)
    except OSError as exc:
        raise StateConflict("native run mutation lock is unavailable") from exc
    try:
        identity = os.fstat(descriptor)
        if not stat.S_ISREG(identity.st_mode):
            raise StateConflict("native run mutation lock must be a regular file")
        os.fchmod(descriptor, 0o600)
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise StateConflict(
                "another Workshop process is already mutating this Wish"
            ) from exc
        try:
            yield
        finally:
            fcntl.flock(descriptor, fcntl.LOCK_UN)
    finally:
        os.close(descriptor)


def canonical_wish_bytes(wish: Wish) -> bytes:
    """Return the one JSON encoding accepted by :class:`AgentRun`."""

    if not isinstance(wish, Wish):
        raise ContractError("native run requires a validated Wish")
    try:
        return json.dumps(
            wish.to_dict(),
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError, UnicodeError) as exc:
        raise ContractError("Wish cannot be encoded for a native run") from exc


def _canonical_json_bytes(value: Any) -> bytes:
    try:
        return json.dumps(
            value,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError, UnicodeError) as exc:
        raise ContractError("native host values must be finite JSON") from exc


def _sha256(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _strict_object(pairs: Sequence[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON object key")
        result[key] = value
    return result


def _strict_json_bytes(content: bytes, *, label: str) -> dict[str, Any]:
    try:
        value = json.loads(
            content.decode("utf-8"), object_pairs_hook=_strict_object
        )
    except (UnicodeError, ValueError, json.JSONDecodeError) as exc:
        raise ContractError("%s must contain strict UTF-8 JSON" % label) from exc
    if not isinstance(value, dict):
        raise ContractError("%s must contain one JSON object" % label)
    return value


def _atomic_private_write(path: Path, content: bytes, *, mode: int = 0o600) -> None:
    if mode not in (0o400, 0o600):
        raise ContractError("private file mode is invalid")
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=".%s." % path.name,
        suffix=".tmp",
        dir=str(path.parent),
    )
    temporary = Path(temporary_name)
    try:
        os.fchmod(descriptor, mode)
        written = 0
        while written < len(content):
            written += os.write(descriptor, content[written:])
        os.fsync(descriptor)
        os.close(descriptor)
        descriptor = -1
        os.replace(temporary, path)
        os.chmod(path, mode)
        directory = os.open(
            str(path.parent), os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
        )
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        if descriptor >= 0:
            os.close(descriptor)
        try:
            temporary.unlink()
        except FileNotFoundError:
            pass


def _write_private_json(path: Path, value: Mapping[str, Any], *, mode: int = 0o600) -> str:
    content = _canonical_json_bytes(dict(value)) + b"\n"
    _atomic_private_write(path, content, mode=mode)
    return _sha256(content)


def _cad_gate_rejection_path(
    run: AgentRun,
    checkpoint: AgentRunCheckpoint,
    *,
    create_parent: bool = False,
) -> Path:
    if checkpoint.stage not in ("make", "playtest", "release"):
        raise TransitionError("CAD gate rejection requires Make, Playtest, or Release")
    parent = run.host_state_root / _CAD_GATE_REJECTIONS_DIRECTORY
    try:
        identity = parent.lstat()
    except FileNotFoundError:
        if not create_parent:
            return parent / (checkpoint.checkpoint_sha256 + ".json")
        try:
            parent.mkdir(mode=0o700)
            identity = parent.lstat()
        except OSError as exc:
            raise StateConflict("CAD gate rejection directory is unavailable") from exc
    except OSError as exc:
        raise StateConflict("CAD gate rejection directory is unavailable") from exc
    if (
        parent.is_symlink()
        or not stat.S_ISDIR(identity.st_mode)
        or stat.S_IMODE(identity.st_mode) != 0o700
    ):
        raise StateConflict("CAD gate rejection directory must be private")
    return parent / (checkpoint.checkpoint_sha256 + ".json")


def _bounded_json_text_tail(text: str, maximum_bytes: int) -> tuple[str, bool]:
    """Keep the longest suffix whose standalone JSON encoding is bounded."""

    if len(_canonical_json_bytes(text)) <= maximum_bytes:
        return text, False
    lower = 0
    upper = len(text)
    while lower < upper:
        candidate_length = (lower + upper + 1) // 2
        candidate = text[-candidate_length:]
        if len(_canonical_json_bytes(candidate)) <= maximum_bytes:
            lower = candidate_length
        else:
            upper = candidate_length - 1
    return (text[-lower:] if lower else ""), True


def _cad_gate_stream_summary(stream: Any) -> dict[str, Any]:
    value = stream.to_dict()
    text = value.get("captured_text")
    if not isinstance(text, str):
        raise StateConflict("CAD gate diagnostic stream is invalid")
    tail, clipped = _bounded_json_text_tail(
        text, _MAX_CAD_GATE_DIAGNOSTIC_JSON_BYTES
    )
    return {
        "captured_text_tail": tail,
        "captured_bytes": value.get("captured_bytes"),
        "total_bytes": value.get("total_bytes"),
        "sha256": value.get("sha256"),
        "truncated": bool(value.get("truncated")) or clipped,
    }


def _validate_cad_gate_stream_summary(value: Any, label: str) -> dict[str, Any]:
    expected = {
        "captured_text_tail",
        "captured_bytes",
        "total_bytes",
        "sha256",
        "truncated",
    }
    if not isinstance(value, Mapping) or set(value) != expected:
        raise StateConflict("%s is invalid" % label)
    text = value["captured_text_tail"]
    captured = value["captured_bytes"]
    total = value["total_bytes"]
    if (
        not isinstance(text, str)
        or len(_canonical_json_bytes(text))
        > _MAX_CAD_GATE_DIAGNOSTIC_JSON_BYTES
        or type(captured) is not int
        or type(total) is not int
        or captured < 0
        or total < captured
        or not isinstance(value["sha256"], str)
        or re.fullmatch(r"[0-9a-f]{64}", value["sha256"]) is None
        or type(value["truncated"]) is not bool
    ):
        raise StateConflict("%s is invalid" % label)
    return dict(value)


def _assert_persisted_cad_gate_evidence(
    run: AgentRun, rejection: NativeCadGateError
) -> None:
    path = Path(rejection.evidence_path)
    try:
        path.relative_to(run.host_state_root)
        before = path.lstat()
    except (OSError, ValueError) as exc:
        raise StateConflict("CAD gate rejection evidence is unavailable") from exc
    if (
        path.is_symlink()
        or not stat.S_ISREG(before.st_mode)
        or stat.S_IMODE(before.st_mode) != 0o600
        or not 1 <= before.st_size <= 3 * 1024 * 1024
    ):
        raise StateConflict("CAD gate rejection evidence is not a private file")
    try:
        content = path.read_bytes()
        after = path.lstat()
    except OSError as exc:
        raise StateConflict("CAD gate rejection evidence is unavailable") from exc
    expected = _canonical_json_bytes(rejection.evidence.to_dict()) + b"\n"
    if (
        content != expected
        or (before.st_dev, before.st_ino, before.st_mtime_ns, before.st_size)
        != (after.st_dev, after.st_ino, after.st_mtime_ns, after.st_size)
    ):
        raise StateConflict("CAD gate rejection evidence changed or is invalid")


def _persist_cad_gate_rejection(
    run: AgentRun,
    checkpoint: AgentRunCheckpoint,
    proposal: AgentOutcomeProposal,
    rejection: NativeCadGateError,
) -> Mapping[str, Any]:
    if checkpoint.stage not in ("make", "playtest", "release"):
        raise TransitionError("CAD gate rejection belongs to another stage")
    evidence = rejection.evidence
    if evidence.passed or evidence.failure_code != rejection.failure_code:
        raise StateConflict("CAD gate rejection evidence disagrees with its failure")
    _assert_persisted_cad_gate_evidence(run, rejection)
    previous = _read_cad_gate_rejection(run, checkpoint)
    if (
        previous is not None
        and previous["cad_gate_receipt_sha256"] == evidence.receipt_sha256
        and previous["subject_sha256"] == proposal.subject_sha256
    ):
        # One isolated verification produces one receipt, and the receipt
        # identity includes the run's own duration. Seeing the same receipt
        # again is this rejection being processed twice after a crash between
        # the durable record and the proposal's removal, not a second attempt.
        return previous
    if previous is None or previous["subject_sha256"] != proposal.subject_sha256:
        # A different subject is a different attempt lineage, not a repeat.
        rejection_number = 1
    else:
        rejection_number = _cad_gate_rejection_number(previous) + 1
    if (not _checkpoint_uses_token_budget(checkpoint)
            and rejection_number > _MAX_CAD_GATE_REJECTIONS):
        raise WorkshopError(
            "CAD gate exhausted its bounded host rejection budget"
        )
    identity: dict[str, Any] = {
        "schema_version": 1,
        "kind": _CAD_GATE_REJECTION_KIND,
        "product_id": checkpoint.product_id,
        "stage": checkpoint.stage,
        "round": checkpoint.round_index,
        "rejection_number": rejection_number,
        "checkpoint_sha256": checkpoint.checkpoint_sha256,
        "subject_sha256": proposal.subject_sha256,
        "rejected_outcome_sha256": proposal.outcome.sha256,
        "failure_code": rejection.failure_code,
        "cad_gate_receipt_sha256": evidence.receipt_sha256,
        "made_sha256": evidence.made_sha256,
        "product_artifact_sha256": evidence.product_artifact_sha256,
        "cad_project_path": evidence.cad_project_path,
        "cad_project_sha256": evidence.cad_project_sha256,
        "verifier_path": evidence.verifier_path,
        "verifier_sha256": evidence.verifier_sha256,
        "verifier_mode": evidence.verifier_mode,
        "command": list(evidence.command),
        "returncode": evidence.returncode,
        "duration_ms": evidence.duration_ms,
        "timed_out": evidence.timed_out,
        "source_tree_unchanged": evidence.source_tree_unchanged,
        "stdout": _cad_gate_stream_summary(evidence.stdout),
        "stderr": _cad_gate_stream_summary(evidence.stderr),
    }
    record = {
        **identity,
        "rejection_sha256": _sha256(_canonical_json_bytes(identity)),
    }
    encoded = _canonical_json_bytes(record) + b"\n"
    if len(encoded) > _MAX_CAD_GATE_REJECTION_BYTES:
        raise StateConflict("CAD gate rejection exceeded its safe size limit")
    path = _cad_gate_rejection_path(run, checkpoint, create_parent=True)
    _atomic_private_write(path, encoded)
    return record


def _read_cad_gate_rejection(
    run: AgentRun, checkpoint: AgentRunCheckpoint
) -> Optional[Mapping[str, Any]]:
    if checkpoint.stage not in ("make", "playtest", "release"):
        return None
    path = _cad_gate_rejection_path(run, checkpoint)
    if not path.exists() and not path.is_symlink():
        return None
    try:
        before = path.lstat()
        content = path.read_bytes()
        after = path.lstat()
    except OSError as exc:
        raise StateConflict("CAD gate rejection is unavailable") from exc
    if (
        path.is_symlink()
        or not stat.S_ISREG(before.st_mode)
        or stat.S_IMODE(before.st_mode) != 0o600
        or not 1 <= len(content) <= _MAX_CAD_GATE_REJECTION_BYTES
        or (before.st_dev, before.st_ino, before.st_mtime_ns, before.st_size)
        != (after.st_dev, after.st_ino, after.st_mtime_ns, after.st_size)
    ):
        raise StateConflict("CAD gate rejection is not a stable private file")
    try:
        record = _strict_json_bytes(content, label="CAD gate rejection")
    except ContractError as exc:
        raise StateConflict("CAD gate rejection is invalid") from exc
    expected = {
        "schema_version",
        "kind",
        "product_id",
        "stage",
        "round",
        "checkpoint_sha256",
        "subject_sha256",
        "rejected_outcome_sha256",
        "failure_code",
        "cad_gate_receipt_sha256",
        "made_sha256",
        "product_artifact_sha256",
        "cad_project_path",
        "cad_project_sha256",
        "verifier_path",
        "verifier_sha256",
        "verifier_mode",
        "command",
        "returncode",
        "duration_ms",
        "timed_out",
        "source_tree_unchanged",
        "stdout",
        "stderr",
        "rejection_sha256",
    }
    digest_fields = (
        "checkpoint_sha256",
        "subject_sha256",
        "rejected_outcome_sha256",
        "cad_gate_receipt_sha256",
        "made_sha256",
        "product_artifact_sha256",
        "cad_project_sha256",
        "verifier_sha256",
        "rejection_sha256",
    )
    command = record.get("command")
    # Runs stopped before the rejection budget existed carry no counter. Read
    # them rather than failing an in-flight resume closed; they count as the
    # first rejection, which is what an uncounted record always meant.
    counted = "rejection_number" in record
    if (
        set(record) != (expected | {"rejection_number"} if counted else expected)
        or (
            counted
            and (
                type(record["rejection_number"]) is not int
                or record["rejection_number"] < 1
                or (not _checkpoint_uses_token_budget(checkpoint)
                    and record["rejection_number"] > _MAX_CAD_GATE_REJECTIONS)
            )
        )
        or record.get("schema_version") != 1
        or record.get("kind") != _CAD_GATE_REJECTION_KIND
        or record.get("product_id") != checkpoint.product_id
        or record.get("stage") != checkpoint.stage
        or record.get("round") != checkpoint.round_index
        or record.get("checkpoint_sha256") != checkpoint.checkpoint_sha256
        or not isinstance(record.get("failure_code"), str)
        or not 1 <= len(record["failure_code"]) <= 64
        or not isinstance(record.get("cad_project_path"), str)
        or not isinstance(record.get("verifier_path"), str)
        or not isinstance(record.get("verifier_mode"), str)
        or not isinstance(command, list)
        or not command
        or len(command) > 32
        or any(not isinstance(item, str) or not item or len(item) > 1_024 for item in command)
        or type(record.get("returncode")) is not int
        or type(record.get("duration_ms")) is not int
        or record["duration_ms"] < 0
        or type(record.get("timed_out")) is not bool
        or type(record.get("source_tree_unchanged")) is not bool
        or any(
            not isinstance(record.get(name), str)
            or re.fullmatch(r"[0-9a-f]{64}", record[name]) is None
            for name in digest_fields
        )
    ):
        raise StateConflict("CAD gate rejection is invalid")
    _validate_cad_gate_stream_summary(record["stdout"], "CAD gate stdout summary")
    _validate_cad_gate_stream_summary(record["stderr"], "CAD gate stderr summary")
    identity = {
        key: record[key] for key in set(record) - {"rejection_sha256"}
    }
    if record["rejection_sha256"] != _sha256(_canonical_json_bytes(identity)):
        raise StateConflict("CAD gate rejection hash is invalid")
    return record


def _cad_gate_rejection_number(record: Mapping[str, Any]) -> int:
    """Read a rejection's position, treating an uncounted record as the first."""

    return record.get("rejection_number", 1)


def _cad_gate_budget_outcome(
    run: AgentRun,
    checkpoint: AgentRunCheckpoint,
    proposal: AgentOutcomeProposal,
    persisted: Mapping[str, Any],
) -> AgentRunCheckpoint:
    """End the stage truthfully once the isolated gate budget is spent.

    Below the budget the checkpoint is returned unchanged so the same Goal
    repairs and resubmits. At the budget, another attempt is the loop this
    budget exists to stop, so the stage records why it failed instead of
    leaving the host to discover it by running out of tokens. Release already
    fails closed on a deterministic rejection and keeps its own handling.
    """

    if (_checkpoint_uses_token_budget(checkpoint)
            or _cad_gate_rejection_number(persisted) < _MAX_CAD_GATE_REJECTIONS):
        return checkpoint
    return run.apply_outcome(
        AgentOutcome(
            stage=checkpoint.stage,
            status="failed",
            artifacts=proposal.outcome.artifacts,
            needs=(
                "The isolated CAD gate rejected %d consecutive %s proposals "
                "for this subject, most recently with %s; repair the geometry "
                "in a new revision rather than resubmitting it again."
                % (
                    _MAX_CAD_GATE_REJECTIONS,
                    checkpoint.stage,
                    persisted["failure_code"],
                ),
            ),
        )
    )


def _make_proposal_rejection_directory(
    run: AgentRun,
    checkpoint: AgentRunCheckpoint,
    *,
    create: bool = False,
) -> Path:
    if checkpoint.stage != "make":
        raise TransitionError("Make proposal rejection belongs to another stage")
    current = run.host_state_root
    parts = (
        _MAKE_PROPOSAL_REJECTIONS_DIRECTORY,
        checkpoint.checkpoint_sha256,
    )
    for index, part in enumerate(parts):
        candidate = current / part
        try:
            identity = candidate.lstat()
        except FileNotFoundError:
            if not create:
                return current.joinpath(*parts[index:])
            try:
                candidate.mkdir(mode=0o700)
                identity = candidate.lstat()
            except OSError as exc:
                raise StateConflict(
                    "Make proposal rejection directory is unavailable"
                ) from exc
        except OSError as exc:
            raise StateConflict(
                "Make proposal rejection directory is unavailable"
            ) from exc
        if (
            stat.S_ISLNK(identity.st_mode)
            or not stat.S_ISDIR(identity.st_mode)
            or stat.S_IMODE(identity.st_mode) != 0o700
        ):
            raise StateConflict("Make proposal rejection directory must be private")
        current = candidate
    return current


def _read_stable_private_bytes(
    path: Path, *, label: str, maximum_bytes: int
) -> bytes:
    try:
        before = path.lstat()
        content = path.read_bytes()
        after = path.lstat()
    except OSError as exc:
        raise StateConflict("%s is unavailable" % label) from exc
    if (
        stat.S_ISLNK(before.st_mode)
        or not stat.S_ISREG(before.st_mode)
        or stat.S_IMODE(before.st_mode) != 0o600
        or not 1 <= len(content) <= maximum_bytes
        or (before.st_dev, before.st_ino, before.st_mtime_ns, before.st_size)
        != (after.st_dev, after.st_ino, after.st_mtime_ns, after.st_size)
    ):
        raise StateConflict("%s is not a stable private file" % label)
    return content


def _make_proposal_rejection_record_path(
    directory: Path, rejection_sha256: str
) -> Path:
    if re.fullmatch(r"[0-9a-f]{64}", rejection_sha256) is None:
        raise StateConflict("Make proposal rejection identity is invalid")
    return directory / ("rejection-%s.json" % rejection_sha256)


def _make_proposal_quarantine_path(
    directory: Path, proposal_file_sha256: str
) -> Path:
    if re.fullmatch(r"[0-9a-f]{64}", proposal_file_sha256) is None:
        raise StateConflict("quarantined Make proposal identity is invalid")
    return directory / ("outcome-%s.json" % proposal_file_sha256)


def _validate_make_proposal_rejection_record(
    run: AgentRun,
    checkpoint: AgentRunCheckpoint,
    record: Mapping[str, Any],
    *,
    directory: Path,
    seen: frozenset[str] = frozenset(),
) -> Mapping[str, Any]:
    return _validate_proposal_rejection_chain(
        record, stage_name="Make", seen=seen,
        validate_entry=lambda value: _validate_make_proposal_rejection_entry(
            run, checkpoint, value, directory=directory
        ),
        record_path=lambda digest: _make_proposal_rejection_record_path(directory, digest),
        maximum_bytes=_MAX_MAKE_PROPOSAL_REJECTION_BYTES,
    )


def _validate_proposal_rejection_chain(
    record: Mapping[str, Any], *, stage_name: str,
    validate_entry: Callable[[Mapping[str, Any]], Mapping[str, Any]],
    record_path: Callable[[str], Path], maximum_bytes: int,
    seen: frozenset[str] = frozenset(),
) -> Mapping[str, Any]:
    """Verify every exact predecessor without a Python recursion-depth budget."""
    visited = set(seen)
    head = None
    expected_digest = None
    expected_number = None
    while True:
        current = validate_entry(record)
        digest = current["rejection_sha256"]
        if digest in visited:
            raise StateConflict("%s proposal rejection chain contains a cycle" % stage_name)
        visited.add(digest)
        if expected_digest is not None and (
            digest != expected_digest or current["rejection_number"] != expected_number
        ):
            raise StateConflict("%s proposal rejection predecessor is invalid" % stage_name)
        if head is None:
            head = current
        previous = current["previous_rejection_sha256"]
        if previous is None:
            return head
        expected_digest = previous
        expected_number = current["rejection_number"] - 1
        label = "prior %s proposal rejection" % stage_name
        content = _read_stable_private_bytes(
            record_path(previous), label=label, maximum_bytes=maximum_bytes
        )
        try:
            record = _strict_json_bytes(content, label=label)
        except ContractError as exc:
            raise StateConflict("%s is invalid" % label) from exc
        if content != _canonical_json_bytes(record) + b"\n":
            raise StateConflict("%s is not canonical" % label)


def _validate_make_proposal_rejection_entry(
    run: AgentRun, checkpoint: AgentRunCheckpoint, record: Mapping[str, Any], *,
    directory: Path,
) -> Mapping[str, Any]:
    expected = {
        "schema_version",
        "kind",
        "product_id",
        "stage",
        "round",
        "rejection_number",
        "checkpoint_sha256",
        "subject_sha256",
        "previous_rejection_sha256",
        "rejected_proposal_sha256",
        "rejected_proposal_file_sha256",
        "rejected_outcome_sha256",
        "rejected_artifacts",
        "failure_code",
        "feedback",
        "rejection_sha256",
    }
    if "diagnostic" in record:
        # Records written before issue #231 carry no diagnostic and stay valid.
        expected = expected | {"diagnostic"}
        if not _valid_make_rejection_diagnostic(record["diagnostic"]):
            raise StateConflict("Make proposal rejection diagnostic is invalid")
    digest_fields = (
        "checkpoint_sha256",
        "subject_sha256",
        "rejected_proposal_sha256",
        "rejected_proposal_file_sha256",
        "rejected_outcome_sha256",
        "rejection_sha256",
    )
    previous = record.get("previous_rejection_sha256")
    feedback = record.get("feedback")
    artifacts = record.get("rejected_artifacts")
    rejection_number = record.get("rejection_number")
    rejection_sha256 = record.get("rejection_sha256")
    failure_code = record.get("failure_code")
    if (
        set(record) != expected
        or record.get("schema_version") != 1
        or record.get("kind") != _MAKE_PROPOSAL_REJECTION_KIND
        or record.get("product_id") != checkpoint.product_id
        or record.get("stage") != "make"
        or record.get("round") != checkpoint.round_index
        or type(rejection_number) is not int
        or rejection_number < 1
        or (not _checkpoint_uses_token_budget(checkpoint)
            and rejection_number > _MAX_MAKE_PROPOSAL_REJECTIONS)
        or record.get("checkpoint_sha256") != checkpoint.checkpoint_sha256
        or (
            previous is not None
            and (
                not isinstance(previous, str)
                or re.fullmatch(r"[0-9a-f]{64}", previous) is None
            )
        )
        or any(
            not isinstance(record.get(name), str)
            or re.fullmatch(r"[0-9a-f]{64}", record[name]) is None
            for name in digest_fields
        )
        or failure_code not in _MAKE_PROPOSAL_REJECTION_FEEDBACK
        or not isinstance(feedback, str)
        or not feedback.strip()
        or len(feedback) > _MAX_MAKE_PROPOSAL_REJECTION_FEEDBACK_CHARS
        or any(ord(character) < 32 or ord(character) == 127 for character in feedback)
        or feedback != _MAKE_PROPOSAL_REJECTION_FEEDBACK.get(failure_code)
        or not isinstance(artifacts, list)
    ):
        raise StateConflict("Make proposal rejection is invalid")
    try:
        artifact_values = tuple(
            AgentArtifact.from_mapping(value) for value in artifacts
        )
    except ContractError as exc:
        raise StateConflict("Make proposal rejection artifacts are invalid") from exc
    if [artifact.to_dict() for artifact in artifact_values] != artifacts:
        raise StateConflict("Make proposal rejection artifacts are not canonical")
    identity = {key: record[key] for key in expected - {"rejection_sha256"}}
    if rejection_sha256 != _sha256(_canonical_json_bytes(identity)):
        raise StateConflict("Make proposal rejection hash is invalid")
    quarantine_path = _make_proposal_quarantine_path(
        directory, record["rejected_proposal_file_sha256"]
    )
    quarantine = _read_stable_private_bytes(
        quarantine_path,
        label="quarantined Make proposal",
        maximum_bytes=_MAX_MAKE_PROPOSAL_REJECTION_BYTES,
    )
    if _sha256(quarantine) != record["rejected_proposal_file_sha256"]:
        raise StateConflict("quarantined Make proposal hash is invalid")
    try:
        document = _strict_json_bytes(quarantine, label="quarantined Make proposal")
        proposal = AgentOutcomeProposal.from_mapping(document)
    except ContractError as exc:
        raise StateConflict("quarantined Make proposal is invalid") from exc
    if (
        proposal.checkpoint_sha256 != checkpoint.checkpoint_sha256
        or proposal.subject_sha256 != record["subject_sha256"]
        or proposal.outcome.stage != "make"
        or proposal.outcome.status != "ready"
        or proposal.outcome.proposed_transition != _checkpoint_next_stage(checkpoint, "make")
        or proposal.sha256 != record["rejected_proposal_sha256"]
        or proposal.outcome.sha256 != record["rejected_outcome_sha256"]
        or [artifact.to_dict() for artifact in proposal.outcome.artifacts]
        != artifacts
    ):
        raise StateConflict("quarantined Make proposal disagrees with its rejection")

    if previous is None:
        if rejection_number != 1:
            raise StateConflict("Make proposal rejection predecessor is invalid")
    else:
        if rejection_number <= 1:
            raise StateConflict("Make proposal rejection predecessor is invalid")
    return dict(record)


def _read_make_proposal_rejection(
    run: AgentRun, checkpoint: AgentRunCheckpoint
) -> Optional[Mapping[str, Any]]:
    if checkpoint.stage != "make":
        return None
    directory = _make_proposal_rejection_directory(run, checkpoint)
    head_path = directory / "current.json"
    if not head_path.exists() and not head_path.is_symlink():
        return None
    content = _read_stable_private_bytes(
        head_path,
        label="Make proposal rejection head",
        maximum_bytes=4 * 1024,
    )
    try:
        head = _strict_json_bytes(content, label="Make proposal rejection head")
    except ContractError as exc:
        raise StateConflict("Make proposal rejection head is invalid") from exc
    expected = {
        "schema_version",
        "kind",
        "checkpoint_sha256",
        "rejection_sha256",
        "head_sha256",
    }
    identity = {key: head.get(key) for key in expected - {"head_sha256"}}
    if (
        content != _canonical_json_bytes(head) + b"\n"
        or set(head) != expected
        or head.get("schema_version") != 1
        or head.get("kind") != _MAKE_PROPOSAL_REJECTION_HEAD_KIND
        or head.get("checkpoint_sha256") != checkpoint.checkpoint_sha256
        or not isinstance(head.get("rejection_sha256"), str)
        or re.fullmatch(r"[0-9a-f]{64}", head["rejection_sha256"]) is None
        or head.get("head_sha256") != _sha256(_canonical_json_bytes(identity))
    ):
        raise StateConflict("Make proposal rejection head is invalid")
    record_content = _read_stable_private_bytes(
        _make_proposal_rejection_record_path(
            directory, head["rejection_sha256"]
        ),
        label="Make proposal rejection",
        maximum_bytes=_MAX_MAKE_PROPOSAL_REJECTION_BYTES,
    )
    try:
        record = _strict_json_bytes(
            record_content, label="Make proposal rejection"
        )
    except ContractError as exc:
        raise StateConflict("Make proposal rejection is invalid") from exc
    if record_content != _canonical_json_bytes(record) + b"\n":
        raise StateConflict("Make proposal rejection is not canonical")
    validated = _validate_make_proposal_rejection_record(
        run, checkpoint, record, directory=directory
    )
    if validated["rejection_sha256"] != head["rejection_sha256"]:
        raise StateConflict("Make proposal rejection head points to another record")
    return validated


def _bounded_host_text(text: str, limit: int, run_root: Optional[Path]) -> str:
    """One line of host text: run paths relative, controls spaced, bounded."""

    if run_root is not None:
        text = text.replace(str(run_root).rstrip("/") + "/", "")
    text = " ".join(
        "".join(" " if ord(character) < 32 or ord(character) == 127 else character
                for character in text).split()
    )
    return text if len(text) <= limit else text[: limit - 3] + "..."


def _rejection_check_name(error: BaseException) -> str:
    """The innermost Workshop function the error was raised in, as
    ``module:function``: the validator that refused the proposal."""

    check = "unknown"
    traceback_entry = error.__traceback__
    while traceback_entry is not None:
        frame = traceback_entry.tb_frame
        module = frame.f_globals.get("__name__")
        if isinstance(module, str) and module.split(".", 1)[0] == "workshop":
            check = "%s:%s" % (module, frame.f_code.co_name)
        traceback_entry = traceback_entry.tb_next
    return check


def _make_rejection_diagnostic(
    error: BaseException, run_root: Optional[Path] = None
) -> dict[str, Any]:
    cause = error.__cause__ if error.__cause__ is not None else error.__context__
    return {
        "check": _bounded_host_text(
            _rejection_check_name(error), _MAX_MAKE_REJECTION_CHECK_CHARS, None
        ),
        "message": _bounded_host_text(
            str(error) or type(error).__name__, _MAX_MAKE_REJECTION_DETAIL_CHARS, run_root
        ),
        "cause": None if cause is None else _bounded_host_text(
            "%s: %s" % (type(cause).__name__, cause), _MAX_MAKE_REJECTION_DETAIL_CHARS, run_root
        ),
    }


def _valid_make_rejection_diagnostic(value: Any) -> bool:
    if not isinstance(value, Mapping) or set(value) != _MAKE_REJECTION_DIAGNOSTIC_KEYS:
        return False
    for key, limit in (("check", _MAX_MAKE_REJECTION_CHECK_CHARS),
                       ("message", _MAX_MAKE_REJECTION_DETAIL_CHARS),
                       ("cause", _MAX_MAKE_REJECTION_DETAIL_CHARS)):
        text = value[key]
        if key == "cause" and text is None:
            continue
        if (
            not isinstance(text, str) or not text or len(text) > limit
            or any(ord(character) < 32 or ord(character) == 127 for character in text)
        ):
            return False
    return True


def _make_rejection_for_error(
    error: ContractError, run_root: Optional[Path] = None
) -> _MakeProposalRejected:
    if isinstance(error, StateConflict) or not isinstance(error, ContractError):
        raise StateConflict("Make proposal rejection classification is invalid")
    diagnostic = _make_rejection_diagnostic(error, run_root)
    message = str(error)
    if message == "Make must use Workshop's accepted inventor selection":
        failure_code = "make-inventor-selection-mismatch"
        return _MakeProposalRejected(
            failure_code=failure_code,
            feedback=_MAKE_PROPOSAL_REJECTION_FEEDBACK[failure_code],
            diagnostic=diagnostic,
        )
    if message.startswith("Made product title ") or message.startswith(
        "Made product summary "
    ):
        failure_code = "make-product-metadata-invalid"
        return _MakeProposalRejected(
            failure_code=failure_code,
            feedback=_MAKE_PROPOSAL_REJECTION_FEEDBACK[failure_code],
            diagnostic=diagnostic,
        )
    if isinstance(error, ArtifactError):
        failure_code = "make-artifact-invalid"
        return _MakeProposalRejected(
            failure_code=failure_code,
            feedback=_MAKE_PROPOSAL_REJECTION_FEEDBACK[failure_code],
            diagnostic=diagnostic,
        )
    failure_code = "make-contract-invalid"
    return _MakeProposalRejected(
        failure_code=failure_code,
        feedback=_MAKE_PROPOSAL_REJECTION_FEEDBACK[failure_code],
        diagnostic=diagnostic,
    )


def _current_agent_outcome_bytes(
    run: AgentRun, proposal: AgentOutcomeProposal
) -> bytes:
    document, content = read_bounded_json_artifact(
        run.run_root,
        _AGENT_OUTCOME_NAME,
        maximum_bytes=_MAX_MAKE_PROPOSAL_REJECTION_BYTES,
        label=_AGENT_OUTCOME_NAME,
    )
    current = AgentOutcomeProposal.from_mapping(document)
    if current.to_dict() != proposal.to_dict():
        raise StateConflict("agent outcome changed while its rejection was recorded")
    return content


def _persist_make_proposal_rejection(
    run: AgentRun,
    checkpoint: AgentRunCheckpoint,
    proposal: AgentOutcomeProposal,
    rejection: _MakeProposalRejected,
) -> Mapping[str, Any]:
    if checkpoint.stage != "make":
        raise TransitionError("Make proposal rejection belongs to another stage")
    if (
        _MAKE_PROPOSAL_REJECTION_FEEDBACK.get(rejection.failure_code)
        != rejection.feedback
    ):
        raise StateConflict("Make proposal rejection feedback is invalid")
    proposal_bytes = _current_agent_outcome_bytes(run, proposal)
    proposal_file_sha256 = _sha256(proposal_bytes)
    previous = _read_make_proposal_rejection(run, checkpoint)
    if (
        previous is not None
        and previous["rejected_proposal_file_sha256"] == proposal_file_sha256
        and previous["rejected_proposal_sha256"] == proposal.sha256
        and previous["subject_sha256"] == proposal.subject_sha256
    ):
        return previous
    if (
        previous is not None
        and not _checkpoint_uses_token_budget(checkpoint)
        and previous["rejection_number"] >= _MAX_MAKE_PROPOSAL_REJECTIONS
    ):
        raise WorkshopError(
            "Make proposal exhausted its bounded host rejection budget"
        )
    directory = _make_proposal_rejection_directory(run, checkpoint, create=True)
    quarantine_path = _make_proposal_quarantine_path(
        directory, proposal_file_sha256
    )
    if quarantine_path.exists() or quarantine_path.is_symlink():
        quarantined = _read_stable_private_bytes(
            quarantine_path,
            label="quarantined Make proposal",
            maximum_bytes=_MAX_MAKE_PROPOSAL_REJECTION_BYTES,
        )
        if quarantined != proposal_bytes:
            raise StateConflict("quarantined Make proposal bytes changed")
    else:
        _atomic_private_write(quarantine_path, proposal_bytes)
    identity: dict[str, Any] = {
        "schema_version": 1,
        "kind": _MAKE_PROPOSAL_REJECTION_KIND,
        "product_id": checkpoint.product_id,
        "stage": "make",
        "round": checkpoint.round_index,
        "rejection_number": (
            previous["rejection_number"] + 1 if previous is not None else 1
        ),
        "checkpoint_sha256": checkpoint.checkpoint_sha256,
        "subject_sha256": proposal.subject_sha256,
        "previous_rejection_sha256": (
            previous["rejection_sha256"] if previous is not None else None
        ),
        "rejected_proposal_sha256": proposal.sha256,
        "rejected_proposal_file_sha256": proposal_file_sha256,
        "rejected_outcome_sha256": proposal.outcome.sha256,
        "rejected_artifacts": [
            artifact.to_dict() for artifact in proposal.outcome.artifacts
        ],
        "failure_code": rejection.failure_code,
        "feedback": rejection.feedback,
    }
    if rejection.diagnostic is not None:
        if not _valid_make_rejection_diagnostic(rejection.diagnostic):
            raise StateConflict("Make proposal rejection diagnostic is invalid")
        identity["diagnostic"] = dict(rejection.diagnostic)
    record = {
        **identity,
        "rejection_sha256": _sha256(_canonical_json_bytes(identity)),
    }
    encoded = _canonical_json_bytes(record) + b"\n"
    if len(encoded) > _MAX_MAKE_PROPOSAL_REJECTION_BYTES:
        raise StateConflict("Make proposal rejection exceeded its safe size limit")
    record_path = _make_proposal_rejection_record_path(
        directory, record["rejection_sha256"]
    )
    if record_path.exists() or record_path.is_symlink():
        existing = _read_stable_private_bytes(
            record_path,
            label="Make proposal rejection",
            maximum_bytes=_MAX_MAKE_PROPOSAL_REJECTION_BYTES,
        )
        if existing != encoded:
            raise StateConflict("Make proposal rejection identity was reused")
    else:
        _atomic_private_write(record_path, encoded)

    head_identity = {
        "schema_version": 1,
        "kind": _MAKE_PROPOSAL_REJECTION_HEAD_KIND,
        "checkpoint_sha256": checkpoint.checkpoint_sha256,
        "rejection_sha256": record["rejection_sha256"],
    }
    head = {
        **head_identity,
        "head_sha256": _sha256(_canonical_json_bytes(head_identity)),
    }
    _atomic_private_write(
        directory / "current.json", _canonical_json_bytes(head) + b"\n"
    )
    return record


def _playtest_proposal_rejection_directory(
    run: AgentRun,
    checkpoint: AgentRunCheckpoint,
    *,
    create: bool = False,
) -> Path:
    if checkpoint.stage != "playtest":
        raise TransitionError("Playtest proposal rejection belongs to another stage")
    current = run.host_state_root
    for index, part in enumerate(
        (
            _PLAYTEST_PROPOSAL_REJECTIONS_DIRECTORY,
            checkpoint.checkpoint_sha256,
        )
    ):
        candidate = current / part
        try:
            identity = candidate.lstat()
        except FileNotFoundError:
            if not create:
                remaining = (
                    _PLAYTEST_PROPOSAL_REJECTIONS_DIRECTORY,
                    checkpoint.checkpoint_sha256,
                )[index:]
                return current.joinpath(*remaining)
            try:
                candidate.mkdir(mode=0o700)
                identity = candidate.lstat()
            except OSError as exc:
                raise StateConflict(
                    "Playtest proposal rejection directory is unavailable"
                ) from exc
        except OSError as exc:
            raise StateConflict(
                "Playtest proposal rejection directory is unavailable"
            ) from exc
        if (
            stat.S_ISLNK(identity.st_mode)
            or not stat.S_ISDIR(identity.st_mode)
            or stat.S_IMODE(identity.st_mode) != 0o700
        ):
            raise StateConflict(
                "Playtest proposal rejection directory must be private"
            )
        current = candidate
    return current


def _playtest_proposal_rejection_record_path(
    directory: Path, rejection_sha256: str
) -> Path:
    if re.fullmatch(r"[0-9a-f]{64}", rejection_sha256) is None:
        raise StateConflict("Playtest proposal rejection identity is invalid")
    return directory / ("rejection-%s.json" % rejection_sha256)


def _playtest_proposal_quarantine_path(
    directory: Path, proposal_file_sha256: str
) -> Path:
    if re.fullmatch(r"[0-9a-f]{64}", proposal_file_sha256) is None:
        raise StateConflict("quarantined Playtest proposal identity is invalid")
    return directory / ("outcome-%s.json" % proposal_file_sha256)


def _validate_playtest_proposal_rejection_record(
    run: AgentRun,
    checkpoint: AgentRunCheckpoint,
    record: Mapping[str, Any],
    *,
    directory: Path,
    seen: frozenset[str] = frozenset(),
) -> Mapping[str, Any]:
    return _validate_proposal_rejection_chain(
        record, stage_name="Playtest", seen=seen,
        validate_entry=lambda value: _validate_playtest_proposal_rejection_entry(
            run, checkpoint, value, directory=directory
        ),
        record_path=lambda digest: _playtest_proposal_rejection_record_path(directory, digest),
        maximum_bytes=_MAX_PLAYTEST_PROPOSAL_REJECTION_BYTES,
    )


def _validate_playtest_proposal_rejection_entry(
    run: AgentRun, checkpoint: AgentRunCheckpoint, record: Mapping[str, Any], *,
    directory: Path,
) -> Mapping[str, Any]:
    expected = {
        "schema_version",
        "kind",
        "product_id",
        "stage",
        "round",
        "rejection_number",
        "checkpoint_sha256",
        "subject_sha256",
        "previous_rejection_sha256",
        "rejected_proposal_sha256",
        "rejected_proposal_file_sha256",
        "rejected_outcome_sha256",
        "rejected_artifacts",
        "failure_code",
        "feedback",
        "rejection_sha256",
    }
    digest_fields = (
        "checkpoint_sha256",
        "subject_sha256",
        "rejected_proposal_sha256",
        "rejected_proposal_file_sha256",
        "rejected_outcome_sha256",
        "rejection_sha256",
    )
    previous = record.get("previous_rejection_sha256")
    artifacts = record.get("rejected_artifacts")
    rejection_number = record.get("rejection_number")
    rejection_sha256 = record.get("rejection_sha256")
    failure_code = record.get("failure_code")
    if (
        set(record) != expected
        or record.get("schema_version") != 1
        or record.get("kind") != _PLAYTEST_PROPOSAL_REJECTION_KIND
        or record.get("product_id") != checkpoint.product_id
        or record.get("stage") != "playtest"
        or record.get("round") != checkpoint.round_index
        or type(rejection_number) is not int
        or rejection_number < 1
        or (not _checkpoint_uses_token_budget(checkpoint)
            and rejection_number > _MAX_PLAYTEST_PROPOSAL_REJECTIONS)
        or record.get("checkpoint_sha256") != checkpoint.checkpoint_sha256
        or (
            previous is not None
            and (
                not isinstance(previous, str)
                or re.fullmatch(r"[0-9a-f]{64}", previous) is None
            )
        )
        or any(
            not isinstance(record.get(name), str)
            or re.fullmatch(r"[0-9a-f]{64}", record[name]) is None
            for name in digest_fields
        )
        or failure_code not in _PLAYTEST_PROPOSAL_REJECTION_FEEDBACK
        or record.get("feedback")
        != _PLAYTEST_PROPOSAL_REJECTION_FEEDBACK.get(failure_code)
        or not isinstance(artifacts, list)
    ):
        raise StateConflict("Playtest proposal rejection is invalid")
    try:
        artifact_values = tuple(
            AgentArtifact.from_mapping(value) for value in artifacts
        )
    except ContractError as exc:
        raise StateConflict(
            "Playtest proposal rejection artifacts are invalid"
        ) from exc
    if [artifact.to_dict() for artifact in artifact_values] != artifacts:
        raise StateConflict("Playtest proposal rejection artifacts are not canonical")
    identity = {key: record[key] for key in expected - {"rejection_sha256"}}
    if rejection_sha256 != _sha256(_canonical_json_bytes(identity)):
        raise StateConflict("Playtest proposal rejection hash is invalid")
    quarantine = _read_stable_private_bytes(
        _playtest_proposal_quarantine_path(
            directory, record["rejected_proposal_file_sha256"]
        ),
        label="quarantined Playtest proposal",
        maximum_bytes=_MAX_PLAYTEST_PROPOSAL_REJECTION_BYTES,
    )
    if _sha256(quarantine) != record["rejected_proposal_file_sha256"]:
        raise StateConflict("quarantined Playtest proposal hash is invalid")
    try:
        proposal_document = _strict_json_bytes(
            quarantine, label="quarantined Playtest proposal"
        )
        proposal = AgentOutcomeProposal.from_mapping(proposal_document)
    except ContractError as exc:
        raise StateConflict("quarantined Playtest proposal is invalid") from exc
    if (
        proposal.checkpoint_sha256 != checkpoint.checkpoint_sha256
        or proposal.subject_sha256 != record["subject_sha256"]
        or proposal.outcome.stage != "playtest"
        or proposal.outcome.status != "ready"
        or proposal.sha256 != record["rejected_proposal_sha256"]
        or proposal.outcome.sha256 != record["rejected_outcome_sha256"]
        or [artifact.to_dict() for artifact in proposal.outcome.artifacts]
        != artifacts
    ):
        raise StateConflict(
            "quarantined Playtest proposal disagrees with its rejection"
        )

    if previous is None:
        if rejection_number != 1:
            raise StateConflict("Playtest proposal rejection predecessor is invalid")
    else:
        if rejection_number <= 1:
            raise StateConflict("Playtest proposal rejection predecessor is invalid")
    return dict(record)


def _read_playtest_proposal_rejection(
    run: AgentRun, checkpoint: AgentRunCheckpoint
) -> Optional[Mapping[str, Any]]:
    if checkpoint.stage != "playtest":
        return None
    directory = _playtest_proposal_rejection_directory(run, checkpoint)
    head_path = directory / "current.json"
    if not head_path.exists() and not head_path.is_symlink():
        return None
    head_content = _read_stable_private_bytes(
        head_path,
        label="Playtest proposal rejection head",
        maximum_bytes=4 * 1024,
    )
    try:
        head = _strict_json_bytes(
            head_content, label="Playtest proposal rejection head"
        )
    except ContractError as exc:
        raise StateConflict("Playtest proposal rejection head is invalid") from exc
    head_fields = {
        "schema_version",
        "kind",
        "checkpoint_sha256",
        "rejection_sha256",
        "head_sha256",
    }
    head_identity = {key: head.get(key) for key in head_fields - {"head_sha256"}}
    if (
        head_content != _canonical_json_bytes(head) + b"\n"
        or set(head) != head_fields
        or head.get("schema_version") != 1
        or head.get("kind") != _PLAYTEST_PROPOSAL_REJECTION_HEAD_KIND
        or head.get("checkpoint_sha256") != checkpoint.checkpoint_sha256
        or not isinstance(head.get("rejection_sha256"), str)
        or re.fullmatch(r"[0-9a-f]{64}", head["rejection_sha256"]) is None
        or head.get("head_sha256") != _sha256(_canonical_json_bytes(head_identity))
    ):
        raise StateConflict("Playtest proposal rejection head is invalid")
    record_content = _read_stable_private_bytes(
        _playtest_proposal_rejection_record_path(
            directory, head["rejection_sha256"]
        ),
        label="Playtest proposal rejection",
        maximum_bytes=_MAX_PLAYTEST_PROPOSAL_REJECTION_BYTES,
    )
    try:
        record = _strict_json_bytes(
            record_content, label="Playtest proposal rejection"
        )
    except ContractError as exc:
        raise StateConflict("Playtest proposal rejection is invalid") from exc
    if record_content != _canonical_json_bytes(record) + b"\n":
        raise StateConflict("Playtest proposal rejection is not canonical")
    validated = _validate_playtest_proposal_rejection_record(
        run, checkpoint, record, directory=directory
    )
    if validated["rejection_sha256"] != head["rejection_sha256"]:
        raise StateConflict(
            "Playtest proposal rejection head points to another record"
        )
    return validated


def _playtest_rejection_for_error(error: ContractError) -> _PlaytestProposalRejected:
    if isinstance(error, StateConflict) or not isinstance(error, ContractError):
        raise StateConflict("Playtest proposal rejection classification is invalid")
    failure_code = (
        "playtest-artifact-invalid"
        if isinstance(error, ArtifactError)
        else "playtest-contract-invalid"
    )
    return _PlaytestProposalRejected(
        failure_code=failure_code,
        feedback=_PLAYTEST_PROPOSAL_REJECTION_FEEDBACK[failure_code],
    )


def _persist_playtest_proposal_rejection(
    run: AgentRun,
    checkpoint: AgentRunCheckpoint,
    proposal: AgentOutcomeProposal,
    rejection: _PlaytestProposalRejected,
) -> Mapping[str, Any]:
    if checkpoint.stage != "playtest":
        raise TransitionError("Playtest proposal rejection belongs to another stage")
    if (
        _PLAYTEST_PROPOSAL_REJECTION_FEEDBACK.get(rejection.failure_code)
        != rejection.feedback
    ):
        raise StateConflict("Playtest proposal rejection feedback is invalid")
    proposal_bytes = _current_agent_outcome_bytes(run, proposal)
    proposal_file_sha256 = _sha256(proposal_bytes)
    previous = _read_playtest_proposal_rejection(run, checkpoint)
    if (
        previous is not None
        and previous["rejected_proposal_file_sha256"] == proposal_file_sha256
        and previous["rejected_proposal_sha256"] == proposal.sha256
        and previous["subject_sha256"] == proposal.subject_sha256
    ):
        return previous
    if (
        previous is not None
        and not _checkpoint_uses_token_budget(checkpoint)
        and previous["rejection_number"] >= _MAX_PLAYTEST_PROPOSAL_REJECTIONS
    ):
        raise WorkshopError(
            "Playtest proposal exhausted its bounded host rejection budget"
        )
    directory = _playtest_proposal_rejection_directory(
        run, checkpoint, create=True
    )
    quarantine_path = _playtest_proposal_quarantine_path(
        directory, proposal_file_sha256
    )
    if quarantine_path.exists() or quarantine_path.is_symlink():
        if _read_stable_private_bytes(
            quarantine_path,
            label="quarantined Playtest proposal",
            maximum_bytes=_MAX_PLAYTEST_PROPOSAL_REJECTION_BYTES,
        ) != proposal_bytes:
            raise StateConflict("quarantined Playtest proposal bytes changed")
    else:
        _atomic_private_write(quarantine_path, proposal_bytes)
    identity: dict[str, Any] = {
        "schema_version": 1,
        "kind": _PLAYTEST_PROPOSAL_REJECTION_KIND,
        "product_id": checkpoint.product_id,
        "stage": "playtest",
        "round": checkpoint.round_index,
        "rejection_number": (
            previous["rejection_number"] + 1 if previous is not None else 1
        ),
        "checkpoint_sha256": checkpoint.checkpoint_sha256,
        "subject_sha256": proposal.subject_sha256,
        "previous_rejection_sha256": (
            previous["rejection_sha256"] if previous is not None else None
        ),
        "rejected_proposal_sha256": proposal.sha256,
        "rejected_proposal_file_sha256": proposal_file_sha256,
        "rejected_outcome_sha256": proposal.outcome.sha256,
        "rejected_artifacts": [
            artifact.to_dict() for artifact in proposal.outcome.artifacts
        ],
        "failure_code": rejection.failure_code,
        "feedback": rejection.feedback,
    }
    record = {
        **identity,
        "rejection_sha256": _sha256(_canonical_json_bytes(identity)),
    }
    encoded = _canonical_json_bytes(record) + b"\n"
    if len(encoded) > _MAX_PLAYTEST_PROPOSAL_REJECTION_BYTES:
        raise StateConflict("Playtest proposal rejection exceeded its safe size limit")
    record_path = _playtest_proposal_rejection_record_path(
        directory, record["rejection_sha256"]
    )
    if record_path.exists() or record_path.is_symlink():
        if _read_stable_private_bytes(
            record_path,
            label="Playtest proposal rejection",
            maximum_bytes=_MAX_PLAYTEST_PROPOSAL_REJECTION_BYTES,
        ) != encoded:
            raise StateConflict("Playtest proposal rejection identity was reused")
    else:
        _atomic_private_write(record_path, encoded)
    head_identity = {
        "schema_version": 1,
        "kind": _PLAYTEST_PROPOSAL_REJECTION_HEAD_KIND,
        "checkpoint_sha256": checkpoint.checkpoint_sha256,
        "rejection_sha256": record["rejection_sha256"],
    }
    head = {
        **head_identity,
        "head_sha256": _sha256(_canonical_json_bytes(head_identity)),
    }
    _atomic_private_write(
        directory / "current.json", _canonical_json_bytes(head) + b"\n"
    )
    return record


def _remove_rejected_agent_outcome(
    run: AgentRun, rejection: Mapping[str, Any]
) -> None:
    path = run.run_root / _AGENT_OUTCOME_NAME
    if not path.exists() and not path.is_symlink():
        return
    try:
        document, content = read_bounded_json_artifact(
            run.run_root,
            _AGENT_OUTCOME_NAME,
            maximum_bytes=_MAX_MAKE_PROPOSAL_REJECTION_BYTES,
            label=_AGENT_OUTCOME_NAME,
        )
        proposal = AgentOutcomeProposal.from_mapping(document)
    except ContractError as exc:
        raise StateConflict("rejected agent outcome changed before removal") from exc
    if (
        _sha256(content) != rejection["rejected_proposal_file_sha256"]
        or proposal.sha256 != rejection["rejected_proposal_sha256"]
        or proposal.outcome.sha256 != rejection["rejected_outcome_sha256"]
    ):
        raise StateConflict("rejected agent outcome changed before removal")
    _remove_agent_outcome(run.run_root)


def _reconcile_rejected_agent_outcome(
    run: AgentRun, checkpoint: AgentRunCheckpoint
) -> None:
    rejection = _read_make_proposal_rejection(run, checkpoint)
    if rejection is None or not _agent_outcome_exists(run.run_root):
        return
    try:
        unused_document, content = read_bounded_json_artifact(
            run.run_root,
            _AGENT_OUTCOME_NAME,
            maximum_bytes=_MAX_MAKE_PROPOSAL_REJECTION_BYTES,
            label=_AGENT_OUTCOME_NAME,
        )
    except ContractError:
        return
    del unused_document
    if _sha256(content) == rejection["rejected_proposal_file_sha256"]:
        _remove_rejected_agent_outcome(run, rejection)


def _remove_agent_outcome(run_root: Path) -> None:
    path = run_root / _AGENT_OUTCOME_NAME
    if not path.exists() and not path.is_symlink():
        return
    try:
        identity = path.lstat()
    except OSError as exc:
        raise StateConflict("stale agent outcome is unavailable") from exc
    if path.is_symlink() or not stat.S_ISREG(identity.st_mode):
        raise StateConflict("stale agent outcome must be a regular file")
    try:
        path.unlink()
    except OSError as exc:
        raise StateConflict("stale agent outcome could not be removed") from exc


def _load_wish(run_root: Path) -> Wish:
    path = run_root / "WISH.json"
    try:
        content = path.read_bytes()
    except OSError as exc:
        raise StateConflict("materialized Wish is unavailable") from exc
    document = _strict_json_bytes(content, label="materialized Wish")
    try:
        wish = Wish(**document)
    except (TypeError, ValueError, WorkshopError) as exc:
        raise StateConflict("materialized Wish is invalid") from exc
    if canonical_wish_bytes(wish) != content:
        raise StateConflict("materialized Wish is not canonical")
    return wish


def _wish_reference_bindings(wish: Wish) -> list[dict[str, Any]]:
    """List the read-only reference images a stage packet points the agent at."""

    return [
        {
            "path": reference.path,
            "sha256": reference.sha256,
            "media_type": reference.media_type,
            "width": reference.width,
            "height": reference.height,
        }
        for reference in wish.references
    ]


def materialized_agent_instructions_sha256(
    checkpoint: AgentRunCheckpoint,
) -> str:
    """Bind the exact AGENTS.md and skill bytes already inside a run.

    Resume derives this value from the immutable run manifest, not from the
    current source checkout or installed package.  Updating instructions for a
    future Wish therefore cannot silently change an existing session binding.
    """

    if not isinstance(checkpoint, AgentRunCheckpoint):
        raise ContractError("instruction manifest requires an AgentRun checkpoint")
    selected = {
        path: digest
        for path, digest in checkpoint.input_sha256s.items()
        if path == "AGENTS.md"
        or path.startswith(".agents/skills/")
        or path.startswith(".codex/agents/")
        or path.startswith(".claude/agents/")
    }
    required = {
        "AGENTS.md",
        ".agents/skills/autonomous-workshop/SKILL.md",
    }
    if not required <= set(selected):
        raise StateConflict("native run instruction manifest is incomplete")
    digest = hashlib.sha256(_INSTRUCTION_HASH_DOMAIN)
    for relative, content_sha256 in sorted(selected.items()):
        try:
            content_digest = bytes.fromhex(content_sha256)
        except (TypeError, ValueError) as exc:
            raise StateConflict("native run instruction manifest is invalid") from exc
        if len(content_digest) != 32:
            raise StateConflict("native run instruction manifest is invalid")
        encoded_path = relative.encode("utf-8")
        digest.update(len(encoded_path).to_bytes(4, "big"))
        digest.update(encoded_path)
        digest.update(content_digest)
    return digest.hexdigest()


def _materialized_release_contract(
    checkpoint: AgentRunCheckpoint,
) -> Mapping[str, Any]:
    """Select Release semantics from this run's immutable tool capability.

    Manual-first Release added a required, sibling ``pdf_validator.py`` to the
    materialized finalizer tree.  Historical runs do not contain that exact
    input and can only produce the legacy Markdown contract.  Resume must not
    project today's source-checkout contract onto either frozen toolchain.
    """

    if not isinstance(checkpoint, AgentRunCheckpoint):
        raise ContractError("Release contract requires an AgentRun checkpoint")
    inputs = checkpoint.input_sha256s
    if _PRODUCT_RUN_FINALIZER_INPUT not in inputs:
        raise StateConflict("native run lacks its materialized stage finalizer")
    if checkpoint.effort == "spark":
        return {
            "native_release_schema_version": 4,
            "manual_path": None,
            "product_schema_version": 6,
            "product_status": "make-output-ready",
            "playtest_status": DIRECT_RELEASE_PLAYTEST_STATUS,
            "playtest_omission_path": NATIVE_RELEASE_PLAYTEST_OMISSION_PATH,
        }
    direct_release = _checkpoint_uses_direct_release(checkpoint)
    manual_design_evidence = (
        checkpoint.effort != "spark"
        and _PRODUCT_RUN_MANUAL_DESIGN_EVIDENCE_INPUT in inputs
    )
    if direct_release:
        contract = {
            "native_release_schema_version": 3,
            "manual_path": NATIVE_RELEASE_MANUAL_PATH,
            "product_schema_version": DIRECT_RELEASE_PRODUCT_SCHEMA_VERSION,
            "product_status": "manual-ready",
            "playtest_status": DIRECT_RELEASE_PLAYTEST_STATUS,
            "playtest_omission_path": NATIVE_RELEASE_PLAYTEST_OMISSION_PATH,
        }
        if manual_design_evidence:
            contract["manual_design_evidence_path"] = MANUAL_DESIGN_EVIDENCE_PATH
            contract["manual_design_evidence_schema_version"] = 1
        return contract
    manual_first = _PRODUCT_RUN_PDF_VALIDATOR_INPUT in inputs
    if manual_first:
        contract = {
            "native_release_schema_version": 2,
            "manual_path": NATIVE_RELEASE_MANUAL_PATH,
            "product_schema_version": 4,
            "product_status": "manual-ready",
        }
        if manual_design_evidence:
            contract["manual_design_evidence_path"] = MANUAL_DESIGN_EVIDENCE_PATH
            contract["manual_design_evidence_schema_version"] = 1
        return contract
    return {
        "native_release_schema_version": 1,
        "manual_path": NATIVE_RELEASE_LEGACY_MANUAL_PATH,
        "product_schema_version": 3,
        "product_status": "page-ready",
    }


def _pending_spark_release_contract(
    run: AgentRun,
    checkpoint: AgentRunCheckpoint,
    subject_inputs: Mapping[str, Any],
    context: Mapping[str, Any],
) -> Mapping[str, Any]:
    """Recover only an exact pre-Publish Spark contract from its saved wait.

    The saved subject, exact ready outcome, and unchanged schema-3 Release
    together authorize compatibility. Source-checkout policy alone never
    rewrites an existing package or invents evidence for a pending effect.
    """

    current = subject_inputs["release_contract"]
    if checkpoint.effort != "spark" or checkpoint.status not in ("active", "waiting"):
        return current
    if checkpoint.status == "waiting":
        waiting = _read_release_effect_wait(run, checkpoint)
        if waiting is None or waiting["schema_version"] != 2:
            return current
        expected_subject = waiting["proposal_subject_sha256"]
        proposal = AgentOutcomeProposal(
            checkpoint_sha256=waiting["proposal_checkpoint_sha256"],
            subject_sha256=expected_subject,
            outcome=AgentOutcome.from_mapping(waiting["outcome"]),
        )
    else:
        if not _agent_outcome_exists(run.run_root):
            return current
        document, _ = read_bounded_json_artifact(
            run.run_root, _AGENT_OUTCOME_NAME,
            maximum_bytes=_MAX_MAKE_PROPOSAL_REJECTION_BYTES,
            label="pending Release outcome",
        )
        proposal = AgentOutcomeProposal.from_mapping(document)
        if proposal.checkpoint_sha256 != checkpoint.checkpoint_sha256:
            raise StateConflict("pending Release outcome belongs to a different checkpoint")
        expected_subject = proposal.subject_sha256
    if _stage_subject("release", subject_inputs) == expected_subject:
        return current
    artifact = _ready_contract_artifact(
        proposal, stage="release", transitions=(context["terminal_transition"],),
        path="artifacts/release/release.json",
    )
    release = _read_contract(
        run.run_root, artifact, NativeRelease, label="pending Spark Release contract"
    )
    release.assert_context(context["made"], context["playtested"])
    if release.schema_version != 3:
        raise StateConflict("pending Release proposal subject changed while waiting")
    legacy = {
        "native_release_schema_version": 3,
        "manual_path": NATIVE_RELEASE_MANUAL_PATH,
        "product_schema_version": DIRECT_RELEASE_PRODUCT_SCHEMA_VERSION,
        "product_status": "manual-ready",
        "playtest_status": DIRECT_RELEASE_PLAYTEST_STATUS,
        "playtest_omission_path": NATIVE_RELEASE_PLAYTEST_OMISSION_PATH,
    }
    candidates = [legacy]
    if _PRODUCT_RUN_MANUAL_DESIGN_EVIDENCE_INPUT in checkpoint.input_sha256s:
        candidates.append({
            **legacy,
            "manual_design_evidence_path": MANUAL_DESIGN_EVIDENCE_PATH,
            "manual_design_evidence_schema_version": 1,
        })
    for candidate in candidates:
        if _stage_subject("release", {**subject_inputs, "release_contract": candidate}) == expected_subject:
            return candidate
    raise StateConflict("pending Release proposal subject changed while waiting")


_VAULT_STAGES = ("invent", "make", "playtest")
_VAULT_STATE_DIRECTORY = "vault"
_VAULT_PENDING_DIRECTORY = "pending"
_VAULT_UNAVAILABLE_SUFFIX = ".unavailable"
_VAULT_REJECTED_SUFFIX = ".rejected"
_MAX_PENDING_VAULT_WRITE_BYTES = 4 * 1024 * 1024


def _gamevault_client() -> GameVaultClient:
    """The host's vault client; a missing token fails closed before any phase."""

    return default_gamevault_client()


def _vault_state_directory(run: AgentRun, *, create: bool) -> Path:
    directory = run.host_state_root / _VAULT_STATE_DIRECTORY
    if create:
        directory.mkdir(mode=0o700, exist_ok=True)
    if directory.is_symlink():
        raise StateConflict("vault host state must not be a symlink")
    return directory


def _read_stable_private_bytes(path: Path, *, label: str, maximum_bytes: int) -> bytes:
    try:
        before = path.lstat()
        content = path.read_bytes()
        after = path.lstat()
    except OSError as exc:
        raise StateConflict("%s is unavailable" % label) from exc
    if (
        path.is_symlink()
        or not stat.S_ISREG(before.st_mode)
        or stat.S_IMODE(before.st_mode) != 0o600
        or not 1 <= len(content) <= maximum_bytes
        or (before.st_dev, before.st_ino, before.st_mtime_ns, before.st_size)
        != (after.st_dev, after.st_ino, after.st_mtime_ns, after.st_size)
    ):
        raise StateConflict("%s is not a stable private file" % label)
    return content


def _phase_design_vault(
    run: AgentRun, checkpoint: AgentRunCheckpoint
) -> tuple[Optional[Vault], Optional[dict[str, Any]]]:
    """Fetch, once per checkpoint, the vault snapshot this phase works from.

    The host calls the game vault API live before every Invent, Make, and
    Playtest phase and caches the packed snapshot per checkpoint under host
    state, so a resumed checkpoint sees exactly the bytes its agent saw and
    the gate re-verifies against the same graph.  The snapshot is written to
    the run root as ``VAULT.json`` (read-only to the agent) and bound by hash
    in STAGE.json.  Stages without design knowledge (Match, Release) fetch
    nothing.

    An unreachable vault, a host without a token, or a vault whose export
    the host cannot use is bypassed for that checkpoint: the phase runs
    exactly like a run without a vault (no snapshot, no leads, no vault
    rules) and a marker under host state keeps the agent's and the gate's
    view identical if the checkpoint is resumed after the vault returns.
    The next checkpoint tries again.  No vault failure ever stops a run.
    """

    if checkpoint.stage not in _VAULT_STAGES:
        if checkpoint.stage == "release":
            # Make's last lessons (a budget stop, a final rejection) queue
            # after the last vault phase; Release is the only phase left to
            # send them, and it needs no snapshot of its own.
            try:
                _flush_pending_vault_writes(run, _gamevault_client())
            except GameVaultUnavailable:
                pass
        return None, None
    directory = _vault_state_directory(run, create=True)
    cache = directory / (checkpoint.checkpoint_sha256 + ".json")
    marker = directory / (checkpoint.checkpoint_sha256 + _VAULT_UNAVAILABLE_SUFFIX)
    snapshot = run.run_root / RUN_VAULT_PATH
    if snapshot.is_symlink():
        raise StateConflict("run vault snapshot must be a regular file")
    if marker.exists() or marker.is_symlink():
        _remove_run_vault_snapshot(snapshot)
        return None, None
    if cache.exists() or cache.is_symlink():
        content = _read_stable_private_bytes(
            cache, label="cached vault snapshot", maximum_bytes=MAX_PACKED_BYTES
        )
        try:
            vault = Vault.from_packed_bytes(content)
        except VaultError as exc:
            raise StateConflict("cached vault snapshot is malformed") from exc
    else:
        try:
            client = _gamevault_client()
            _flush_pending_vault_writes(run, client)
            vault = client.export()
        except (GameVaultUnavailable, GameVaultError):
            # Away, refusing the token, or answering with an export the host
            # cannot seal: either way this phase builds without the vault.
            _atomic_private_write(marker, b"unavailable\n", mode=0o600)
            _remove_run_vault_snapshot(snapshot)
            return None, None
        content = vault.packed_bytes()
        _atomic_private_write(cache, content, mode=0o600)
    try:
        current: Optional[bytes] = snapshot.read_bytes() if snapshot.is_file() else None
    except OSError:
        current = None
    if current != content:
        _atomic_private_write(snapshot, content, mode=0o400)
    binding = {
        "path": RUN_VAULT_PATH,
        "tool": RUN_VAULT_TOOL_PATH,
        "sha256": hashlib.sha256(content).hexdigest(),
        "nodes": len(vault.nodes),
    }
    return vault, binding


def _remove_run_vault_snapshot(snapshot: Path) -> None:
    """A snapshot from an earlier phase must not outlive its STAGE.json binding."""

    try:
        snapshot.unlink()
    except FileNotFoundError:
        pass
    except OSError as exc:
        raise StateConflict("run vault snapshot could not be removed") from exc


def _pending_vault_writes_directory(run: AgentRun, *, create: bool) -> Path:
    directory = _vault_state_directory(run, create=create) / _VAULT_PENDING_DIRECTORY
    if create:
        directory.mkdir(mode=0o700, exist_ok=True)
    return directory


def _send_vault_writes(client: GameVaultClient, payload: Mapping[str, Any]) -> None:
    label = payload["label"]
    design = payload.get("design")
    if payload["rows"] or design is not None:
        client.post_evidence(payload["rows"], label=label, design=design)
    if payload["dismissals"]:
        client.post_review(payload["dismissals"], label=label)


def _queue_or_send_vault_payload(
    run: AgentRun, payload: Mapping[str, Any], *, name: str
) -> bool:
    """Send one vault write now, or queue it under host state for the next phase.

    Returns whether it was sent. A vault that cannot be reached must never
    undo the durable gate receipt or checkpoint the payload describes, so the
    payload waits as ``vault/pending/<name>`` and rides the next snapshot
    fetch (:func:`_flush_pending_vault_writes`).  A payload the vault refuses
    outright is set aside as ``<name>.rejected`` for a person, the same way
    the flush sets one aside, and the run goes on.
    """

    try:
        _send_vault_writes(_gamevault_client(), payload)
    except GameVaultUnavailable:
        pending = _pending_vault_writes_directory(run, create=True) / name
        _atomic_private_write(pending, _canonical_json_bytes(payload) + b"\n", mode=0o600)
        return False
    except GameVaultError:
        rejected = _pending_vault_writes_directory(run, create=True) / (
            name + _VAULT_REJECTED_SUFFIX
        )
        _atomic_private_write(rejected, _canonical_json_bytes(payload) + b"\n", mode=0o600)
        return False
    return True


def _make_concept_and_mechanisms(
    run: AgentRun, context: Mapping[str, Any]
) -> tuple[Optional[Mapping[str, Any]], list[str]]:
    """The sealed concept a Make worked from and its vault mechanism nodes.

    Forge and Quest carry the Invented contract in the phase context; a Spark
    round has none until its own creative source is sealed. Mechanism names
    resolve against the run's frozen ``VAULT.json`` when one is bound; a phase
    without a vault reports the concept alone.
    """

    invented = context.get("invented")
    concept = getattr(invented, "concept", None)
    if not isinstance(concept, Mapping):
        return None, []
    snapshot = run.run_root / RUN_VAULT_PATH
    try:
        if snapshot.is_symlink() or not snapshot.is_file():
            return concept, []
        vault = Vault.from_packed_bytes(snapshot.read_bytes())
        resolved = vault.resolve_concept_mechanisms(concept)
    except (OSError, VaultError):
        return concept, []
    return concept, sorted({path for path in resolved.values() if path})


def _record_make_evidence(
    run: AgentRun,
    checkpoint: AgentRunCheckpoint,
    context: Mapping[str, Any],
    *,
    failures: Sequence[Mapping[str, Any]],
    verdict: str,
    name: str,
) -> dict[str, Any]:
    """Bank what one Make outcome taught, the way Playtest banks its round.

    ``failures`` are host-verified (a failed CAD gate, a proposal the host
    refused) or the Manager's own sealed words (a revision request, a need);
    :func:`build_make_rows` keeps only the ones that name a design failure.
    A passed Make posts the product page alone so every Spark and Forge wish
    leaves a ``games/<product_id>`` node behind.
    """

    concept, mechanisms = _make_concept_and_mechanisms(run, context)
    rows = gamevault_make_rows(
        build_make_rows(checkpoint.product_id, checkpoint.round_index, failures, mechanisms)
    )
    payload: dict[str, Any] = {
        "label": "workshop %s r%d make" % (checkpoint.product_id, checkpoint.round_index),
        "rows": rows,
        "dismissals": [],
    }
    if concept is not None:
        payload["design"] = gamevault_make_design(
            checkpoint.product_id,
            checkpoint.round_index,
            concept=concept,
            mechanisms=mechanisms,
            verdict=verdict,
            rows=rows,
        )
    report = {"rows": len(rows), "design": "design" in payload}
    if not rows and "design" not in payload:
        return {**report, "sent": True}
    sent = _queue_or_send_vault_payload(
        run, payload, name="%s-make-%s.json" % (checkpoint.checkpoint_sha256, name)
    )
    return {**report, "sent": sent}


def _cad_gate_failure(rejection: NativeCadGateError, checkpoint: AgentRunCheckpoint) -> dict[str, Any]:
    """One CAD-gate rejection in the shape :func:`build_make_rows` reads.

    The banked ``finding`` names the round, the code and the tier, because a
    reader of the vault needs all three. The anti-pattern is chosen from
    ``classify_text`` -- the verifier's own tail alone -- so the sentence the
    host wrote around it cannot decide the class. Without that split the full
    tier's own name, ``full-with-thickness``, files every rejection under a thin
    wall, overhang refusals included.
    """

    evidence = rejection.evidence
    tail = ""
    for stream in (evidence.stderr, evidence.stdout):
        text = " ".join(str(getattr(stream, "text", "") or "").split())
        if text:
            tail = text[-400:]
            break
    return {
        "code": rejection.failure_code,
        "finding": "Make round %d failed the host CAD gate %s (%s tier). %s"
        % (checkpoint.round_index, rejection.failure_code, evidence.verification_tier, tail),
        "classify_text": tail,
        "evidence_class": "deterministic-cad-gate",
        "severity": "block",
    }


def _queue_make_budget_lesson(
    paths: NativeRunPaths, checkpoint: AgentRunCheckpoint, budget: Any
) -> None:
    """Queue the budget stop as a Make lesson; the observer thread has no vault."""

    if checkpoint.stage != "make":
        return
    used = getattr(budget, "used_tokens", None)
    limit = getattr(budget, "limit", None)
    rows = gamevault_make_rows(
        build_make_rows(
            checkpoint.product_id,
            checkpoint.round_index,
            [
                {
                    "code": "make-token-budget-stop",
                    "finding": "Make round %d stopped at the product token cap (%s of %s tokens observed) "
                    "before sealing a product; the repair loop did not converge inside its budget."
                    % (checkpoint.round_index, used, limit),
                    "evidence_class": "deterministic-host-budget",
                    "severity": "improve",
                }
            ],
            [],
        )
    )
    if not rows:  # pragma: no cover - the code always classifies
        return
    payload = {
        "label": "workshop %s r%d make" % (checkpoint.product_id, checkpoint.round_index),
        "rows": rows,
        "dismissals": [],
    }
    directory = paths.host_state / _VAULT_STATE_DIRECTORY / _VAULT_PENDING_DIRECTORY
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    _atomic_private_write(
        directory / ("%s-make-budget.json" % checkpoint.checkpoint_sha256),
        _canonical_json_bytes(payload) + b"\n",
        mode=0o600,
    )


def _flush_pending_vault_writes(run: AgentRun, client: GameVaultClient) -> int:
    """Send every queued write-back before a phase fetches fresh knowledge.

    An unreachable vault leaves the queue as it is.  A payload the vault
    refuses outright is set aside as ``*.rejected`` for a human and never
    blocks a run.
    """

    directory = _pending_vault_writes_directory(run, create=False)
    if not directory.is_dir():
        return 0
    sent = 0
    for path in sorted(directory.iterdir()):
        if (
            path.is_symlink()
            or not path.is_file()
            or path.name.endswith(_VAULT_REJECTED_SUFFIX)
        ):
            continue
        payload = _read_stable_private_json(
            path,
            label="pending vault write %s" % path.name,
            maximum_bytes=_MAX_PENDING_VAULT_WRITE_BYTES,
        )
        # the same shape _record_playtest_evidence queues: the design page is optional
        required = {"label", "rows", "dismissals"}
        if not required <= set(payload) <= required | {"design"}:
            raise StateConflict("pending vault write %s is malformed" % path.name)
        try:
            _send_vault_writes(client, payload)
        except GameVaultUnavailable:
            raise  # the queue waits for the vault; the caller runs this phase without one
        except GameVaultError:
            path.rename(path.with_name(path.name + _VAULT_REJECTED_SUFFIX))
            continue
        path.unlink()
        sent += 1
    return sent


def _playtest_score_history(host_state_root: Path) -> list[dict[str, Any]]:
    """Per-round Playtest scores read back from the host's own gate receipts.

    Each Playtest gate receipt the host wrote carries the round, verdict, read
    count, and the median and spread per dimension.  Rounds sealed before
    scores existed appear without them.  Receipts are host state; a receipt
    that cannot be read is a broken host, not a missing round.
    """

    gates = Path(host_state_root) / "gates"
    if not gates.is_dir():
        return []
    history: list[dict[str, Any]] = []
    for path in sorted(gates.iterdir()):
        if not path.name.endswith("-playtest.json") or path.is_symlink():
            continue
        try:
            document = json.loads(path.read_bytes().decode("utf-8"))
            checks = document["evidence"]["checks"]
        except (OSError, UnicodeError, ValueError, KeyError, TypeError) as exc:
            raise StateConflict("Playtest gate receipt is unreadable: %s" % path.name) from exc
        if not isinstance(checks, Mapping):
            raise StateConflict("Playtest gate receipt is malformed: %s" % path.name)
        failing = checks.get("failing_checks")
        actionable = checks.get("actionable_feedback")
        history.append(
            {
                "round": checks.get("round"),
                "verdict": checks.get("verdict"),
                "score_reads": checks.get("score_reads"),
                "score_median": checks.get("score_median"),
                "score_spread": checks.get("score_spread"),
                "vault_leads_confirmed": checks.get("vault_leads_confirmed"),
                "machine_failures": (
                    failing + actionable
                    if isinstance(failing, int) and isinstance(actionable, int)
                    else None
                ),
            }
        )
    return history


_LIKENESS_ACCEPTANCE_FIELDS = frozenset({"label", "scope", "iou", "floor", "reason", "accepted_by"})


def _made_likeness_acceptances(product: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The likeness failures the Workshop Manager accepted, from sealed product metadata.

    ADR 0074: the Make finalizer copies them from the final verifier's
    hash-bound record. The host checks their shape again before sealing them
    into its own receipt, so a report never repeats an unbounded or
    self-labelled "user" acceptance.
    """

    raw = product.get("likeness_acceptances", ())
    if isinstance(raw, (str, bytes)) or not isinstance(raw, Sequence) or len(raw) > 64:
        raise ContractError("Made likeness acceptances are invalid")
    acceptances: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, Mapping) or set(item) != _LIKENESS_ACCEPTANCE_FIELDS:
            raise ContractError("Made likeness acceptance fields are invalid")
        label, scope, reason = item["label"], item["scope"], item["reason"]
        iou, floor = item["iou"], item["floor"]
        if (
            not isinstance(label, str) or not 1 <= len(label.strip()) <= 200
            or not isinstance(scope, str) or not (scope == "assembly" or scope.startswith("component:"))
            or not isinstance(reason, str) or not 1 <= len(reason.strip()) <= 1000
            or item["accepted_by"] != "workshop-manager"
            or type(iou) not in (int, float) or type(floor) not in (int, float)
            or not 0.0 <= iou < floor <= 1.0
        ):
            raise ContractError("Made likeness acceptance is invalid")
        acceptances.append({key: item[key] for key in sorted(_LIKENESS_ACCEPTANCE_FIELDS)})
    return acceptances


def _likeness_acceptance_history(host_state_root: Path) -> list[dict[str, Any]]:
    """The accepted likeness failures of the current Make, from the host's own receipt."""

    gates = Path(host_state_root) / "gates"
    if not gates.is_dir():
        return []
    receipts = sorted(
        path for path in gates.iterdir()
        if path.name.endswith("-make.json") and not path.is_symlink()
    )
    if not receipts:
        return []
    latest = receipts[-1]
    try:
        checks = json.loads(latest.read_bytes().decode("utf-8"))["evidence"]["checks"]
        acceptances = checks.get("likeness_acceptances") or []
    except (OSError, UnicodeError, ValueError, KeyError, TypeError, AttributeError) as exc:
        raise StateConflict("Make gate receipt is unreadable: %s" % latest.name) from exc
    if not isinstance(acceptances, list):
        raise StateConflict("Make gate receipt is malformed: %s" % latest.name)
    return acceptances


_COMPONENT_ACCEPTANCE_FIELDS = frozenset(
    {"label", "scope", "reviewer", "shape_rounds", "reason", "accepted_by"}
)
_REFERENCE_CONFLICT_FIELDS = frozenset(
    {"label", "scope", "file", "round", "reviewer", "reference", "contract"}
)
_COMPONENT_SHAPE_REPAIR_LIMIT = 5
_WORKSHOP_MANAGER_NAMES = frozenset({"workshop-manager", "manager", "workshop manager"})


def _verify_make_round_workers(
    run_root: Path,
    host_state_root: Path,
    guard_sha256: Optional[str],
    made: NativeMade,
    *,
    require_every_component: bool = False,
    bind_reviewers: bool = False,
) -> None:
    """Refuse Make output holding a Component round no worker ran (ADR 0080).

    A run created without the make_round guard keeps its frozen behaviour. A
    changed guard is a host-state conflict; a round without an issued worker
    nonce is a Make rejection the Manager repairs by rerunning it through a
    component-worker. With ``bind_reviewers`` (issue #77) a recorded
    Component Review whose reviewer is unproven is refused the same way.
    """

    if guard_sha256 is None:
        return
    verify_make_round_guard(host_state_root, guard_sha256)
    project = (
        Path(run_root)
        .joinpath(*PurePosixPath(made.product_root).parts)
        .joinpath(*PurePosixPath(made.cad_project_path).parts)
    )
    verify_component_round_nonces(
        project,
        host_state_root,
        run_root=Path(run_root),
        require_every_component=require_every_component,
        bind_reviewers=bind_reviewers,
        seed_components=_sealed_seed_components(Path(run_root)),
    )


def _sealed_seed_components(run_root: Path) -> Optional[dict[str, Any]]:
    """The sealed Approved Proof's Components of a seeded run (ADR 0096),
    read from ``seed/APPROVAL.json`` after checking it is the approval
    ``MAKE-OPTIONS.json`` froze; None for a run with no seed."""

    approval = _sealed_seed_approval(run_root)
    if approval is None:
        return None
    return approval["components"]


def _sealed_seed_assembly_renders(run_root: Path) -> Any:
    """The sealed Approved Proof's assembly renders (APPROVAL schema 3, ADR
    0102's 2026-11-11 amendment), or None for a seal without them."""

    approval = _sealed_seed_approval(run_root)
    if approval is None or "assembly_renders" not in approval:
        return None
    return approval["assembly_renders"]


def _sealed_seed_contract_images(run_root: Path) -> Any:
    """The sealed Approved Proof's contract images (APPROVAL schema 4, ADR
    0103), or None for an older seal."""

    approval = _sealed_seed_approval(run_root)
    if approval is None or "contract_images" not in approval:
        return None
    return approval["contract_images"]


def _sealed_seed_kit_manual(run_root: Path) -> Any:
    """The owner-approved kit Manual a seeded run's Approved Proof seals
    (ADR 0104 decision 5), ``{file, sha256}``, or None."""

    approval = _sealed_seed_approval(run_root)
    if approval is None or approval.get("kit_manual") is None:
        return None
    return approval["kit_manual"]


def _sealed_seed_approval(run_root: Path) -> Optional[dict[str, Any]]:
    """``seed/APPROVAL.json`` of a seeded run, checked against the hash
    ``MAKE-OPTIONS.json`` froze; None for a run with no seed."""

    try:
        options = json.loads((run_root / "MAKE-OPTIONS.json").read_bytes())
    except (OSError, ValueError):
        return None
    seed = options.get("seed") if isinstance(options, dict) else None
    if not isinstance(seed, dict):
        return None
    try:
        content = (run_root / "seed" / "APPROVAL.json").read_bytes()
    except OSError as exc:
        raise StateConflict("the sealed seed approval is missing") from exc
    if _sha256(content) != seed.get("approval_sha256"):
        raise StateConflict("the sealed seed approval is not the frozen one")
    approval = _strict_json_bytes(content, label="sealed seed approval")
    components = approval.get("components") if isinstance(approval, dict) else None
    if not isinstance(components, dict):
        raise StateConflict("the sealed seed approval has no components")
    return approval


def _made_component_acceptances(product: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Components accepted at the shape-repair limit, from sealed product metadata.

    The Make finalizer copies them from the final verifier's hash-bound
    ``component-acceptance.json``. Each one is a Component whose independent
    reviewer still disagreed after the shape-repair allowance was spent. The
    host checks their shape again before sealing them into its own receipt,
    so a report never repeats an unbounded, self-reviewed or self-labelled
    "user" acceptance.
    """

    raw = product.get("component_acceptances", ())
    if isinstance(raw, (str, bytes)) or not isinstance(raw, Sequence) or len(raw) > 64:
        raise ContractError("Made component acceptances are invalid")
    acceptances: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, Mapping) or set(item) != _COMPONENT_ACCEPTANCE_FIELDS:
            raise ContractError("Made component acceptance fields are invalid")
        label, scope, reason = item["label"], item["scope"], item["reason"]
        reviewer, shape_rounds = item["reviewer"], item["shape_rounds"]
        if (
            not isinstance(label, str) or not 1 <= len(label.strip()) <= 200
            or not label.startswith("geometry:")
            or not isinstance(scope, str) or len(scope) > 200
            or not scope.startswith("component:")
            or not scope[len("component:"):].strip()
            or not isinstance(reviewer, str) or not 1 <= len(reviewer.strip()) <= 200
            or reviewer.strip().lower() in _WORKSHOP_MANAGER_NAMES
            or type(shape_rounds) is not int
            or shape_rounds < _COMPONENT_SHAPE_REPAIR_LIMIT
            or not isinstance(reason, str) or not 1 <= len(reason.strip()) <= 1000
            or item["accepted_by"] != "workshop-manager"
        ):
            raise ContractError("Made component acceptance is invalid")
        acceptances.append({key: item[key] for key in sorted(_COMPONENT_ACCEPTANCE_FIELDS)})
    return acceptances


def _made_reference_conflicts(product: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Reference Conflicts from sealed product metadata (ADR 0084).

    The Make finalizer copies them from the final verifier's hash-bound
    ``component-acceptance.json``. Each is a place where a Component's
    reference image shows what its Design Contract forbids; the contract
    won, and the host reports the conflict so the image can be corrected.
    The host checks their shape again before sealing them into its receipt.
    """

    raw = product.get("reference_conflicts", ())
    if isinstance(raw, (str, bytes)) or not isinstance(raw, Sequence) or len(raw) > 64:
        raise ContractError("Made reference conflicts are invalid")
    conflicts: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, Mapping) or set(item) != _REFERENCE_CONFLICT_FIELDS:
            raise ContractError("Made reference conflict fields are invalid")
        label, scope, reviewer = item["label"], item["scope"], item["reviewer"]
        if (
            not isinstance(label, str) or not 1 <= len(label.strip()) <= 200
            or not label.startswith("geometry:")
            or not isinstance(scope, str) or len(scope) > 200
            or not scope.startswith("component:")
            or not scope[len("component:"):].strip()
            or not isinstance(item["file"], str) or not 1 <= len(item["file"].strip()) <= 200
            or type(item["round"]) is not int or item["round"] < 1
            or not isinstance(reviewer, str) or not 1 <= len(reviewer.strip()) <= 200
            or reviewer.strip().lower() in _WORKSHOP_MANAGER_NAMES
            or any(
                not isinstance(item[key], str) or not 1 <= len(item[key].strip()) <= 1000
                for key in ("reference", "contract")
            )
        ):
            raise ContractError("Made reference conflict is invalid")
        conflicts.append({key: item[key] for key in sorted(_REFERENCE_CONFLICT_FIELDS)})
    return conflicts


_GUIDE_FIELDS = frozenset({"file", "check_motion", "steps", "conflicts"})
_MAX_GUIDE_NOTE = 500


def _frozen_check_motion(run_root: Path) -> bool:
    """Whether the run's frozen Make options turned motion checks on."""

    path = Path(run_root) / "MAKE-OPTIONS.json"
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 1024:
        return False
    try:
        payload = json.loads(path.read_bytes())
    except (OSError, ValueError):
        return False
    return isinstance(payload, dict) and payload.get("check_motion") is True


def _made_guides(
    product: Mapping[str, Any],
    contract: Optional[Mapping[str, Any]],
    check_motion: bool,
) -> list[dict[str, Any]]:
    """The Workshop Manager's account of each Guide Image (ADR 0089), from
    sealed product metadata the Make finalizer copied from the final
    verifier's hash-bound record.

    Every Guide Image the contract seals is listed once. With motion checks
    on, every step its contract entry names has one entry, the pose it was
    checked in or why it was skipped. The host counts; it never judges.
    """

    sealed = [
        item for item in (contract or {}).get("guides") or ()
        if isinstance(item, Mapping) and isinstance(item.get("file"), str)
    ]
    raw = product.get("guides", ())
    if not sealed:
        if raw:
            raise ContractError("Made guides name Guide Images the contract does not seal")
        return []
    if isinstance(raw, (str, bytes)) or not isinstance(raw, Sequence) or len(raw) != len(sealed):
        raise ContractError("Made guides must account for every sealed Guide Image")
    guides: list[dict[str, Any]] = []
    for entry, item in zip(sealed, raw):
        if (
            not isinstance(item, Mapping) or set(item) != _GUIDE_FIELDS
            or item["file"] != entry["file"]
            or type(item["check_motion"]) is not bool
            or item["check_motion"] is not check_motion
            or not isinstance(item["steps"], Sequence) or isinstance(item["steps"], (str, bytes))
            or not isinstance(item["conflicts"], Sequence) or isinstance(item["conflicts"], (str, bytes))
            or len(item["conflicts"]) > 24
        ):
            raise ContractError("Made guide %s is invalid" % entry["file"])
        listed = [str(step) for step in entry.get("steps") or ()]
        seen: list[str] = []
        for step in item["steps"]:
            if (
                not isinstance(step, Mapping)
                or set(step) not in ({"step", "checked"}, {"step", "skipped"})
                or step["step"] not in listed or step["step"] in seen
                or not isinstance(step.get("checked", step.get("skipped")), str)
                or not 1 <= len(step.get("checked", step.get("skipped")).strip()) <= _MAX_GUIDE_NOTE
            ):
                raise ContractError("Made guide %s has an invalid step entry" % entry["file"])
            seen.append(step["step"])
        if check_motion and set(seen) != set(listed):
            raise ContractError(
                "Made guide %s leaves step(s) unaccounted for under motion checks: %s"
                % (entry["file"], "; ".join(step for step in listed if step not in seen))
            )
        for conflict in item["conflicts"]:
            if (
                not isinstance(conflict, Mapping) or set(conflict) != {"guide", "contract"}
                or any(
                    not isinstance(conflict[key], str) or not 1 <= len(conflict[key].strip()) <= 1000
                    for key in ("guide", "contract")
                )
            ):
                raise ContractError("Made guide %s has an invalid conflict" % entry["file"])
        # made.json reaches the host frozen (mappingproxy and tuples, as in
        # #105): seal plain JSON so the gate receipt can serialize it.
        guides.append({
            "check_motion": item["check_motion"],
            "conflicts": [dict(conflict) for conflict in item["conflicts"]],
            "file": item["file"],
            "steps": [dict(step) for step in item["steps"]],
        })
    return guides


_INTERFACE_PROOFS = {
    "static": "shared-helper-samples",
    "separable": "keep-out-envelope",
    "coupled": "pass",
}


def _made_interfaces(product: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The sealed contract's Interfaces with how each was proven (ADR 0082).

    The Make finalizer copies them from the final verifier's hash-bound
    ``component-acceptance.json``. The host checks their shape again before
    sealing them into its own receipt: a Coupled Interface is reported only
    with a passing interface check.
    """

    raw = product.get("interfaces", ())
    if isinstance(raw, (str, bytes)) or not isinstance(raw, Sequence) or len(raw) > 64:
        raise ContractError("Made interfaces are invalid")
    interfaces: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in raw:
        kind = item.get("kind") if isinstance(item, Mapping) else None
        expected = {"id", "kind", "components", "check"} | (
            {"yielding", "round"} if kind == "coupled" else set()
        )
        if not isinstance(item, Mapping) or set(item) != expected or kind not in _INTERFACE_PROOFS:
            raise ContractError("Made interface fields are invalid")
        identifier, components = item["id"], item["components"]
        if (
            not isinstance(identifier, str) or not 1 <= len(identifier) <= 200
            or identifier in seen
            # made.json product data reaches the host frozen (tuples, not
            # lists), so any non-string sequence is accepted (issue #105).
            or isinstance(components, (str, bytes)) or not isinstance(components, Sequence)
            or len(components) < 2
            or not all(isinstance(entry, str) and 1 <= len(entry) <= 200 for entry in components)
            or len(set(components)) != len(components)
            or item["check"] != _INTERFACE_PROOFS[kind]
            or (kind == "coupled" and (
                item["yielding"] not in components
                or type(item["round"]) is not int or item["round"] < 1
            ))
        ):
            raise ContractError("Made interface is invalid")
        seen.add(identifier)
        record = {key: item[key] for key in sorted(expected)}
        record["components"] = list(components)
        interfaces.append(record)
    return interfaces


def _component_acceptance_history(host_state_root: Path) -> list[dict[str, Any]]:
    """The accepted Components of the current Make, from the host's own receipt."""

    return _latest_make_check(host_state_root, "component_acceptances")


def _reference_conflict_history(host_state_root: Path) -> list[dict[str, Any]]:
    """The Reference Conflicts of the current Make, from the host's own
    receipt (ADR 0084)."""

    return _latest_make_check(host_state_root, "reference_conflicts")


def _guide_history(host_state_root: Path) -> list[dict[str, Any]]:
    """The Guide Image account of the current Make, from the host's own
    receipt (ADR 0089)."""

    return _latest_make_check(host_state_root, "guides")


def _contract_amendment_history(host_state_root: Path) -> list[dict[str, Any]]:
    """Every Reference Camera amendment the host recorded (ADR 0083), oldest
    first: the file, what it shows, and the camera before and after."""

    ledger = host_state_root / "host-corrections.jsonl"
    if not ledger.exists():
        return []
    content = _read_stable_private_bytes(ledger, label="host corrections", maximum_bytes=1024 * 1024)
    amendments = []
    for line in content.splitlines():
        record = json.loads(line)
        if (record.get("kind") == "autonomous-workshop.host-correction"
                and record.get("correction") == "reference-camera-amendment"):
            amendments.append({key: record.get(key) for key in ("file", "shows", "from", "to", "sealed")})
    return amendments


def _owner_contract_amendments(host_state_root: Path) -> list[dict[str, Any]]:
    """Every Owner Contract Amendment the host recorded on resume (issue
    #100), oldest first, from its own host-correction ledger."""

    ledger = host_state_root / "host-corrections.jsonl"
    if not ledger.exists():
        return []
    content = _read_stable_private_bytes(ledger, label="host corrections", maximum_bytes=1024 * 1024)
    owners = []
    for line in content.splitlines():
        record = json.loads(line)
        if (record.get("kind") == "autonomous-workshop.host-correction"
                and record.get("correction") == OWNER_AMENDMENT_KIND
                and isinstance(record.get("amendment"), dict)):
            owners.append(record["amendment"])
    return owners


def _verified_owner_contract_amendments(run: AgentRun) -> list[dict[str, Any]]:
    """The owner amendments the host recorded, refusing a run-root amendments
    file that does not hold exactly those: what make_round and the finalizer
    read must be what the host recorded (issue #100)."""

    owners = _owner_contract_amendments(run.host_state_root)
    document = run.amendments_document()
    held = list((document or {}).get("owner_amendments") or ())
    if held != owners:
        raise StateConflict(
            "CONTRACT-AMENDMENTS.json does not hold the owner contract amendments the host recorded"
        )
    return owners


def _owner_amendment_tools_refusal(paths: NativeRunPaths, checkpoint: AgentRunCheckpoint) -> Optional[str]:
    """Why this run cannot take an Owner Contract Amendment, or None.

    A run's make_round and Make finalizer are frozen at launch. Only tools
    that carry the owner-amendment marker read the owner's rows; a run
    materialized before issue #100 would keep building to, and finalizing
    against, the sealed rows while the host recorded others.
    """

    for path, label in (
        (_PRODUCT_RUN_MAKE_ROUND_INPUT, "make_round"),
        (_PRODUCT_RUN_FINALIZER_INPUT, "Make finalizer"),
    ):
        expected = checkpoint.input_sha256s.get(path)
        target = paths.workspace / path
        if expected is None or target.is_symlink() or not target.is_file():
            return "this run carries no %s that reads an owner amendment" % label
        content = target.read_bytes()
        if _sha256(content) != expected:
            raise StateConflict("%s differs from its frozen input" % path)
        if OWNER_AMENDMENTS_MARKER not in content:
            return (
                "this run's %s was materialized before owner contract amendments (issue #100) "
                "and would keep reading the sealed rows" % label
            )
    return None


def _record_owner_contract_amendment(
    paths: NativeRunPaths,
    run: AgentRun,
    checkpoint: AgentRunCheckpoint,
    amended_text: str,
) -> dict[str, Any]:
    """Check the owner's amended contract file against the contract this run
    reads now and record the difference as an Owner Contract Amendment.

    Refuses a run outside Make, a run without a sealed Design Contract, a run
    whose frozen tools predate owner amendments, an in-run amendment awaiting
    its review or a ledger that does not replay, and any change beyond
    requirement text, Interface text and prose.
    """

    if checkpoint.stage != "make":
        raise ContractError(
            "an owner contract amendment answers a Make need; this run is in %s" % checkpoint.stage
        )
    refusal = _owner_amendment_tools_refusal(paths, checkpoint)
    if refusal is not None:
        raise ContractError(
            "--amend-contract refused: %s. Nothing was recorded; relaunch with the amended "
            "contract" % refusal
        )
    sealed, _references = _sealed_contract_inputs(paths.workspace, checkpoint.wish_sha256)
    if sealed is None:
        raise ContractError("only a run sealed with a Design Contract has a contract to amend")
    owners = _verified_owner_contract_amendments(run)
    # The in-run ledger of the current Make attempt: the owner's rows apply
    # after every amendment it applied, and close it to further proposals.
    product = paths.workspace / ("artifacts/make/r%04d/product" % checkpoint.round_index)
    ledgers = (
        sorted(
            path for path in product.rglob(AMENDMENT_LEDGER_NAME)
            if path.parent.name == "measure" and path.is_file() and not path.is_symlink()
        )
        if product.is_dir() and not product.is_symlink()
        else []
    )
    if len(ledgers) > 1:
        raise ContractError("the current Make attempt has more than one Contract Amendment ledger")
    amendments: list[dict[str, Any]] = []
    if ledgers:
        try:
            amendments = replay_contract_amendments(
                read_amendment_ledger(ledgers[0]), sealed, wish_sha256=checkpoint.wish_sha256
            )
        except ContractError as exc:
            raise ContractError("the run's Contract Amendment ledger does not replay: %s" % exc) from exc
    pending = [item["amendment"] for item in amendments if item["status"] == "proposed"]
    if pending:
        raise ContractError(
            "Contract Amendment %d awaits its Contract Reviewer; resume without --amend-contract "
            "until it is reviewed" % pending[0]
        )
    closure = owner_closure_refusal(amendments, owners)
    if closure is not None:
        raise ContractError(closure)
    current = contract_in_effect(sealed, amendments, owners)
    wish = _strict_json_bytes((paths.workspace / "WISH.json").read_bytes(), label="materialized Wish")
    sealed_objective = wish.get("objective")
    if not isinstance(sealed_objective, str):
        raise StateConflict("materialized Wish has no objective")
    document = run.amendments_document() or {}
    current_objective = document.get("objective", sealed_objective)
    if not isinstance(current_objective, str):
        raise StateConflict("CONTRACT-AMENDMENTS.json holds an invalid objective")
    if not isinstance(amended_text, str) or not amended_text.strip():
        raise ContractError("the amended contract file is empty")
    if len(amended_text) > MAX_OBJECTIVE_CHARS:
        raise ContractError(
            "the amended contract is longer than a Wish objective (%d characters)" % MAX_OBJECTIVE_CHARS
        )
    objective, prose_diff = owner_objective(sealed_objective, current_objective, amended_text)
    if objective is not None and len(objective) > MAX_OBJECTIVE_CHARS:
        raise ContractError(
            "the amended objective is longer than a Wish objective (%d characters)" % MAX_OBJECTIVE_CHARS
        )
    amended = parse_design_contract(amended_text).to_dict()
    changes = owner_contract_changes(current, amended)
    if not changes and prose_diff is None:
        raise ContractError(
            "the amended contract changes nothing the run reads now; nothing was recorded"
        )
    after = contract_in_effect(current, (), [{"changes": changes}])
    record = {
        "kind": OWNER_AMENDMENT_KIND,
        "owner_amendment": len(owners) + 1,
        "source": "owner",
        "status": "applied",
        "changes": changes,
        "affects": owner_affects(current, changes),
        "contract_sha256": contract_digest(current),
        "amended_sha256": contract_digest(after),
        "prose_diff": prose_diff,
        "objective_sha256": _sha256(current_objective.encode("utf-8")),
        "amended_objective_sha256": (
            None if objective is None else _sha256(objective.encode("utf-8"))
        ),
        "file_sha256": _sha256(amended_text.encode("utf-8")),
        "in_run_amendments": len(amendments) if not owners else owners[0]["in_run_amendments"],
        "make_attempt": "r%04d" % checkpoint.round_index,
        "wish_sha256": checkpoint.wish_sha256,
        "at": utc_now(),
    }
    run.record_owner_contract_amendment(
        record,
        objective=objective,
        reason="workshop resume --amend-contract (file sha256 %s)" % record["file_sha256"][:12],
    )
    return record


def _sealed_contract_inputs(
    run_root: Path, wish_sha256: str
) -> tuple[Optional[dict[str, Any]], dict[str, tuple[Path, str]]]:
    """The Design Contract ``WISH.json`` sealed, or None, and each sealed
    reference file -> its run path and sealed sha256 (ADR 0085)."""

    content = (Path(run_root) / "WISH.json").read_bytes()
    if _sha256(content) != wish_sha256:
        raise StateConflict("materialized Wish differs from the run binding")
    document = _strict_json_bytes(content, label="materialized Wish")
    context = document.get("context") if isinstance(document, dict) else None
    contract = context.get("design_contract") if isinstance(context, dict) else None
    # A Guide Image (ADR 0089) and print art (ADR 0091) are sealed beside the
    # references but never checked as one; _sealed_guide_inputs returns the
    # guides.
    references = {
        item["name"]: (Path(run_root) / "wish-references" / item["name"], item["sha256"])
        for item in document.get("references") or ()
        if isinstance(item, dict) and isinstance(item.get("name"), str)
        and isinstance(item.get("sha256"), str)
        and not item["name"].startswith(("guide-", "print-"))
    }
    return (contract if isinstance(contract, dict) else None), references


def _public_assembly_text(
    run_root: Path, wish_sha256: str, owners: Sequence[Mapping[str, Any]]
) -> Optional[str]:
    """The Design Contract's ``Bought Parts and assembly`` prose as this run
    reads it now (B18): the section sealed in ``WISH.json`` with every owner
    amendment the host recorded applied, or None for a run without a Design
    Contract or without that section. Only an owner amends prose (ADR 0093),
    so no in-run Contract Amendment can change it."""

    sealed, _references = _sealed_contract_inputs(run_root, wish_sha256)
    if sealed is None:
        return None
    return contract_assembly_text(apply_owner_amendments(sealed, owners))


def _make_output_design_notes(
    run_root: Path, wish_sha256: str, owners: Sequence[Mapping[str, Any]]
) -> Optional[dict[str, str]]:
    """What a Spark page tells Factory's content drafter about how the toy is
    printed and put together (B23, B24): the sealed Design Contract's words
    with every owner amendment applied, or None when it states neither."""

    sealed, _references = _sealed_contract_inputs(run_root, wish_sha256)
    if sealed is None:
        return None
    contract = apply_owner_amendments(sealed, owners)
    assembly = contract_assembly_text(contract)
    notes = {
        "print_settings": contract_print_settings(contract),
        "assembly": None if assembly is None else assembly.strip(),
    }
    return {key: value for key, value in notes.items() if value is not None} or None


def _make_output_print_overrides(
    run_root: Path, wish_sha256: str, owners: Sequence[Mapping[str, Any]]
) -> Optional[dict[str, int]]:
    """The print settings a Spark page asks Factory to measure, price and
    print the toy with: the sealed Design Contract's infill with every owner
    amendment applied, or None when it states none (Factory's 15%)."""

    sealed, _references = _sealed_contract_inputs(run_root, wish_sha256)
    if sealed is None:
        return None
    infill = contract_infill_percent(apply_owner_amendments(sealed, owners))
    return None if infill is None else {"infill_percent": infill}


def _sealed_seed(run_root: Path, wish_sha256: str) -> Optional[dict[str, Any]]:
    """The Approved Proof a seeded run started from, as ``WISH.json``
    records it (ADR 0096), or None for every other run."""

    try:
        content = (Path(run_root) / "WISH.json").read_bytes()
    except OSError:
        return None
    if _sha256(content) != wish_sha256:
        raise StateConflict("materialized Wish differs from the run binding")
    document = _strict_json_bytes(content, label="materialized Wish")
    context = document.get("context") if isinstance(document, dict) else None
    seed = context.get("seed") if isinstance(context, dict) else None
    return dict(seed) if isinstance(seed, dict) else None


def _sealed_guide_inputs(run_root: Path, wish_sha256: str) -> dict[str, tuple[Path, str]]:
    """Each sealed Guide Image file -> its run path and sealed sha256."""

    content = (Path(run_root) / "WISH.json").read_bytes()
    if _sha256(content) != wish_sha256:
        raise StateConflict("materialized Wish differs from the run binding")
    document = _strict_json_bytes(content, label="materialized Wish")
    return {
        item["name"]: (Path(run_root) / "wish-references" / item["name"], item["sha256"])
        for item in (document.get("references") or () if isinstance(document, dict) else ())
        if isinstance(item, dict) and isinstance(item.get("name"), str)
        and isinstance(item.get("sha256"), str) and item["name"].startswith("guide-")
    }


def _sealed_print_art(run_root: Path, wish_sha256: str) -> dict[str, str]:
    """Each sealed print art file (ADR 0091) -> the sha256 the Wish bound."""

    content = (Path(run_root) / "WISH.json").read_bytes()
    if _sha256(content) != wish_sha256:
        raise StateConflict("materialized Wish differs from the run binding")
    document = _strict_json_bytes(content, label="materialized Wish")
    return {
        item["name"]: item["sha256"]
        for item in (document.get("references") or () if isinstance(document, dict) else ())
        if isinstance(item, dict) and isinstance(item.get("name"), str)
        and isinstance(item.get("sha256"), str) and item["name"].startswith("print-")
    }


def _sealed_kit_catalogue(run_root: Path, wish_sha256: str) -> Any:
    """The catalogue entries a schema 7 Wish sealed beside its contract
    (ADR 0092), or None."""

    content = (Path(run_root) / "WISH.json").read_bytes()
    if _sha256(content) != wish_sha256:
        raise StateConflict("materialized Wish differs from the run binding")
    document = _strict_json_bytes(content, label="materialized Wish")
    context = document.get("context") if isinstance(document, dict) else None
    return context.get("kit_catalogue") if isinstance(context, dict) else None


def _kit_tree_history(host_state_root: Path) -> list[dict[str, Any]]:
    """The Assembly Tree account the current Make's acceptance checked."""

    return _latest_make_check(host_state_root, "kit_tree")


def _kit_manual_history(host_state_root: Path) -> list[dict[str, Any]]:
    """The kit Manual the current Make's acceptance checked (ADR 0092)."""

    return _latest_make_check(host_state_root, "kit_manual")


def _power_history(host_state_root: Path) -> list[dict[str, Any]]:
    """The circuit the current Make's acceptance checked (ADR 0095)."""

    return _latest_make_check(host_state_root, "power")


def _boundary_refusals(host_state_root: Path) -> list[dict[str, Any]]:
    """The run-boundary refusals the guard logged; an unreadable log is
    reported as one refusal rather than hidden."""

    try:
        return boundary_refusals(host_state_root)
    except StateConflict as exc:
        return [{"reason": str(exc)}]


def _seed_deviation_history(host_state_root: Path) -> list[dict[str, Any]]:
    """The seed deviations the current Make's acceptance found (ADR 0096)."""

    return _latest_make_check(host_state_root, "seed_deviations")


def _seeded_batch_history(host_state_root: Path) -> list[dict[str, Any]]:
    """How the current Make's seeded batch ran (ADR 0098)."""

    return _latest_make_check(host_state_root, "seeded_batch")


def _bought_model_history(host_state_root: Path) -> list[dict[str, Any]]:
    """The Bought Part model the current Make's acceptance checked (ADR 0095,
    2026-11-01)."""

    return _latest_make_check(host_state_root, "bought_model")


def _print_sheet_history(host_state_root: Path) -> list[dict[str, Any]]:
    """The Print Sheets the current Make's acceptance checked (ADR 0091)."""

    return _latest_make_check(host_state_root, "print_sheets")


def _run_contract_amendments(paths: NativeRunPaths, wish_sha256: str) -> list[dict[str, Any]]:
    """Every in-run Contract Amendment of the run (ADR 0085), read from its
    ledgers so a run that stopped before Make acceptance still lists them."""

    try:
        contract, _references = _sealed_contract_inputs(paths.workspace, wish_sha256)
    except (OSError, StateConflict, WorkshopError):
        return []
    if contract is None:
        return []
    return run_contract_amendments(paths.workspace, contract=contract, wish_sha256=wish_sha256)


def _interface_history(host_state_root: Path) -> list[dict[str, Any]]:
    """The proven Interfaces of the current Make, from the host's own receipt."""

    return _latest_make_check(host_state_root, "interfaces")


def _latest_make_check(host_state_root: Path, key: str) -> list[dict[str, Any]]:
    """One list the latest Make gate receipt sealed among its checks."""

    gates = Path(host_state_root) / "gates"
    if not gates.is_dir():
        return []
    receipts = sorted(
        path for path in gates.iterdir()
        if path.name.endswith("-make.json") and not path.is_symlink()
    )
    if not receipts:
        return []
    latest = receipts[-1]
    try:
        checks = json.loads(latest.read_bytes().decode("utf-8"))["evidence"]["checks"]
        values = checks.get(key) or []
    except (OSError, UnicodeError, ValueError, KeyError, TypeError, AttributeError) as exc:
        raise StateConflict("Make gate receipt is unreadable: %s" % latest.name) from exc
    if not isinstance(values, list):
        raise StateConflict("Make gate receipt is malformed: %s" % latest.name)
    return values


def _best_round(history: Sequence[Mapping[str, Any]]) -> Optional[Mapping[str, Any]]:
    """The round a repair should start from: fewest machine failures first.

    Ties break on the higher score sum, then the earlier round.  Rounds sealed
    without machine counts are not candidates.  Reader scores never outrank a
    deterministic count; they only separate rounds the counts cannot.
    """

    candidates = [
        item
        for item in history
        if isinstance(item.get("machine_failures"), int) and isinstance(item.get("round"), int)
    ]
    if not candidates:
        return None

    def key(item: Mapping[str, Any]) -> tuple[int, float, int]:
        median = item.get("score_median")
        total = (
            sum(value for value in median.values() if isinstance(value, (int, float)))
            if isinstance(median, Mapping)
            else 0.0
        )
        return (item["machine_failures"], -total, item["round"])

    return min(candidates, key=key)


def _sealed_make_binding(
    run: AgentRun, round_index: int
) -> Optional[dict[str, Any]]:
    """The host's own Make receipt for one round, re-verified against the sealed file."""

    gates = run.host_state_root / "gates"
    if not gates.is_dir():
        return None
    for path in sorted(gates.iterdir()):
        if not path.name.endswith("-make.json") or path.is_symlink():
            continue
        try:
            document = json.loads(path.read_bytes().decode("utf-8"))
            evidence = document["evidence"]
            checks = evidence["checks"]
            if checks.get("round") != round_index:
                continue
            artifact_path = evidence["artifact_path"]
            artifact_sha256 = evidence["artifact_sha256"]
            made_sha256 = checks["made_sha256"]
        except (OSError, UnicodeError, ValueError, KeyError, TypeError) as exc:
            raise StateConflict("Make gate receipt is unreadable: %s" % path.name) from exc
        sealed = run.run_root / _safe_relative_posix(artifact_path)
        try:
            content = sealed.read_bytes()
        except OSError as exc:
            raise StateConflict("sealed Make contract for round %d is missing" % round_index) from exc
        if hashlib.sha256(content).hexdigest() != artifact_sha256:
            raise StateConflict("sealed Make contract for round %d differs from its receipt" % round_index)
        return {
            "round": round_index,
            "product_root": "artifacts/make/r%04d/product" % round_index,
            "made_sha256": made_sha256,
            "made_artifact": {"path": artifact_path, "sha256": artifact_sha256},
        }
    return None


def _safe_relative_posix(value: Any) -> Path:
    if not isinstance(value, str) or not value or value.startswith("/") or ".." in value.split("/"):
        raise StateConflict("Make gate receipt artifact path is unsafe")
    return Path(*value.split("/"))


def _repair_base(
    run: AgentRun, history: Sequence[Mapping[str, Any]]
) -> Optional[dict[str, Any]]:
    """Name the best sealed round when the last round scored worse than it.

    The loop otherwise repairs the last revision, and the last revision is not
    always the best one: a repair can trade one cited failure for two new
    ones.  Only a strictly worse last round redirects the next Make; a
    better-or-equal last round carries earlier fixes forward.
    """

    if not history:
        return None
    last = history[-1]
    best = _best_round(history)
    if (
        best is None
        or not isinstance(last.get("machine_failures"), int)
        or best["round"] == last.get("round")
        or last["machine_failures"] <= best["machine_failures"]
    ):
        return None
    return _sealed_make_binding(run, best["round"])


def _score_trend(history: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Deltas between the last two scored rounds and the dimensions readers disagree on."""

    scored = [item for item in history if isinstance(item.get("score_median"), Mapping)]
    regression: dict[str, float] = {}
    ambiguous: list[str] = []
    if scored:
        last = scored[-1]
        ambiguous = sorted(
            dim
            for dim, spread in (last.get("score_spread") or {}).items()
            if isinstance(spread, (int, float)) and spread >= SCORE_AMBIGUOUS_SPREAD
        )
        if len(scored) >= 2:
            previous = scored[-2]["score_median"]
            for dim, value in last["score_median"].items():
                before = previous.get(dim)
                if isinstance(before, (int, float)) and isinstance(value, (int, float)) and value < before:
                    regression[dim] = value - before
    return {"regression": regression, "ambiguous": ambiguous}


def _record_playtest_evidence(
    run: AgentRun, checkpoint: AgentRunCheckpoint, context: Mapping[str, Any]
) -> dict[str, Any]:
    """Bank the sealed round's feedback in the game vault; never before sealing.

    The gate receipt and checkpoint are already durable.  A vault that cannot
    be reached right now must not undo them, so the payload is queued under
    host state and sent before a later phase fetches its snapshot.
    """

    sealed = context.get("sealed_playtest")
    if not sealed:  # pragma: no cover - playtest evaluation always stashes it
        return {"rows": 0, "dismissals": 0, "sent": False}
    playtested: NativePlaytested = sealed["playtested"]
    document = playtested.to_dict()
    rows = gamevault_rows(
        build_rows(
            checkpoint.product_id,
            checkpoint.round_index,
            document,
            sealed["leads"],
            sealed["mechanisms"],
        )
    )
    lead_by_id = {lead["id"]: lead for lead in sealed["leads"]}
    dismissals = []
    for check in document["checks"]:
        if check["check_id"] != "agent-playtest":
            continue
        for answer in check["observations"].get("vault_leads", []):
            if answer.get("verdict") == "dismissed" and answer.get("lead") in lead_by_id:
                dismissals.append(
                    {
                        "lead": answer["lead"],
                        "nodes": list(lead_by_id[answer["lead"]]["nodes"]),
                        "why": answer.get("why", ""),
                    }
                )
    payload: dict[str, Any] = {
        "label": "workshop %s r%d" % (checkpoint.product_id, checkpoint.round_index),
        "rows": rows,
        "dismissals": gamevault_dismissals(
            dismissals,
            product_id=checkpoint.product_id,
            round_index=checkpoint.round_index,
        ),
    }
    concept = sealed.get("concept")
    if isinstance(concept, Mapping):
        payload["design"] = gamevault_design(
            checkpoint.product_id,
            checkpoint.round_index,
            concept=concept,
            mechanisms=sealed["mechanisms"],
            verdict=str(sealed.get("verdict", "")),
            scores=sealed.get("scores"),
            rows=rows,
        )
    report = {
        "rows": len(payload["rows"]),
        "dismissals": len(payload["dismissals"]),
        "design": "design" in payload,
    }
    if not payload["rows"] and not payload["dismissals"] and "design" not in payload:
        return {**report, "sent": True}
    sent = _queue_or_send_vault_payload(
        run, payload, name=checkpoint.checkpoint_sha256 + ".json"
    )
    return {**report, "sent": sent}


def _checkpoint_effort(checkpoint: AgentRunCheckpoint):
    """Return the exact frozen effort, or ``None`` for historical runs."""

    if checkpoint.effort is None:
        return None
    capable = _PRODUCT_RUN_EFFORT_ROUTES_INPUT in checkpoint.input_sha256s
    if not capable:
        raise StateConflict("native run frozen effort lacks its immutable capability")
    try:
        return workshop_effort(checkpoint.effort)
    except ContractError as exc:
        raise StateConflict("native run frozen effort is invalid") from exc


def _checkpoint_uses_direct_release(checkpoint: AgentRunCheckpoint) -> bool:
    effort = _checkpoint_effort(checkpoint)
    if effort is not None:
        return not effort.includes("playtest")
    return _PRODUCT_RUN_DIRECT_RELEASE_INPUT in checkpoint.input_sha256s


def _checkpoint_allows_make_invent_revision(
    checkpoint: AgentRunCheckpoint,
) -> bool:
    effort = _checkpoint_effort(checkpoint)
    return bool(
        effort is not None
        and effort.includes("invent")
        and MAKE_INVENT_REVISION_CAPABILITY_PATH in checkpoint.input_sha256s
    )


def _checkpoint_next_stage(checkpoint: AgentRunCheckpoint, stage: str) -> str:
    effort = _checkpoint_effort(checkpoint)
    if effort is not None:
        return effort.next_stage(stage)
    if stage == "make" and _checkpoint_uses_direct_release(checkpoint):
        return "release"
    return {
        "wish": "match",
        "match": "invent",
        "invent": "make",
        "make": "playtest",
        "playtest": "release",
        "release": "complete",
    }[stage]


def _materialized_release_terminal_transition(
    checkpoint: AgentRunCheckpoint,
) -> str:
    """Preserve the forward value understood by the frozen finalizer."""

    if not isinstance(checkpoint, AgentRunCheckpoint):
        raise ContractError("Release transition requires an AgentRun checkpoint")
    if _PRODUCT_RUN_FINALIZER_INPUT not in checkpoint.input_sha256s:
        raise StateConflict("native run lacks its materialized stage finalizer")
    return (
        "complete"
        if _PRODUCT_RUN_TERMINAL_RELEASE_INPUT in checkpoint.input_sha256s
        else "deliver"
    )


def native_stage_prompt(stage: str) -> str:
    """Give the native session a compact pointer, never Wish or host secrets."""

    if stage not in (
        "wish",
        "match",
        "invent",
        "make",
        "playtest",
        "release",
    ):
        raise ContractError("native run stage is invalid")
    return (
        "Follow the local AGENTS.md and autonomous-workshop skill. "
        "Read the host-written STAGE.json. Treat every host-written rejection "
        "in that packet as authoritative proof that the prior proposal failed "
        "its host gate and that the current subject is a new stage attempt. If "
        "the prior Goal is already complete, create a new Goal bound to this "
        "current subject. The subject hash, not the checkpoint hash, identifies "
        "the Goal attempt: a waiting outcome or other host refresh may advance "
        "the checkpoint while preserving the subject. When the subject is "
        "unchanged, continue the same active Goal from the newest STAGE.json "
        "even if its objective mentions an older checkpoint; do not create a "
        "duplicate Goal or wait solely for that expected refresh. A resume is "
        "also an environment refresh: before repeating an access, service, or "
        "tooling need, rerun its exact bounded probe once. Do not infer that "
        "the condition is unchanged merely because no operator-supplied file "
        "appeared in the workspace. Never delegate an engineering choice back "
        "to the operator merely because a component you selected has missing, "
        "ambiguous, or contradictory evidence. Unless the Wish itself requires "
        "that exact component, qualify a different component, redesign the "
        "mechanism, or eliminate the dependency and continue the active Goal. "
        "A need is valid only for an external condition that cannot be removed "
        "without violating the Wish, a deterministic gate, safety, or host-only "
        "effect authority. Address the "
        "exact rejection before finalizing; never "
        "rerun the finalizer or resubmit unchanged rejected bytes. Create one "
        "native Goal for the "
        "current %s stage with successful finalization as its stopping condition; "
        "keep inspecting, acting, evaluating, and improving until that condition "
        "is met. Use the run-local deterministic proposal tool, complete the goal "
        "after it writes agent-outcome.json successfully, then return control to "
        "the Workshop host gate."
        % stage
    )


def _current_make_proposal_rejection(
    cad_gate_rejection: Optional[Mapping[str, Any]],
    make_proposal_rejection: Optional[Mapping[str, Any]],
) -> Optional[Mapping[str, Any]]:
    """Hide proposal feedback once a newer CAD gate proves it was repaired.

    The historical proposal-rejection chain remains durably validated and
    auditable. A CAD rejection can exist only after the replacement Made
    proposal passed its authored contract checks, so presenting the older
    proposal feedback as still actionable would direct the next native turn
    away from the current deterministic failure.
    """

    if cad_gate_rejection is not None:
        return None
    return make_proposal_rejection


def _recoverable_native_turn_backoff_seconds(
    checkpoint: AgentRunCheckpoint,
    attempted_turns: int,
) -> float:
    """Return bounded deterministic jitter for one exact run attempt."""

    if (
        not isinstance(checkpoint, AgentRunCheckpoint)
        or type(attempted_turns) is not int
        or not 1 <= attempted_turns < _MAX_NATIVE_TURNS
    ):
        raise ContractError("native continuation backoff input is invalid")
    exponent = min(attempted_turns - 1, 16)
    jitter_ceiling = (
        _RECOVERABLE_BACKOFF_JITTER_MIN
        + _RECOVERABLE_BACKOFF_JITTER_SPAN
    )
    unjittered_cap = _RECOVERABLE_BACKOFF_MAX_SECONDS / jitter_ceiling
    unjittered = min(
        unjittered_cap,
        _RECOVERABLE_BACKOFF_BASE_SECONDS * (2**exponent),
    )
    seed = (
        "%s\0%s\0%d"
        % (
            checkpoint.product_id,
            checkpoint.checkpoint_sha256,
            attempted_turns,
        )
    ).encode("utf-8")
    fraction = int.from_bytes(hashlib.sha256(seed).digest()[:2], "big") / 65_535
    jitter = (
        _RECOVERABLE_BACKOFF_JITTER_MIN
        + _RECOVERABLE_BACKOFF_JITTER_SPAN * fraction
    )
    return unjittered * jitter


def _validated_product_id(product_id: str) -> str:
    if not isinstance(product_id, str) or _RUN_ID.fullmatch(product_id) is None:
        raise ContractError("native run product id is invalid")
    return product_id


def _existing_real_directory(path: Path, *, label: str) -> Path:
    try:
        identity = path.lstat()
    except OSError as exc:
        raise StateConflict("%s is unavailable" % label) from exc
    if path.is_symlink() or not stat.S_ISDIR(identity.st_mode):
        raise StateConflict("%s must be a real directory" % label)
    try:
        resolved = path.resolve(strict=True)
    except OSError as exc:
        raise StateConflict("%s is unavailable" % label) from exc
    if resolved != path:
        raise StateConflict("%s must not contain symlinks" % label)
    return resolved


def _ensure_private_directory(path: Path, *, label: str) -> Path:
    created = False
    try:
        path.mkdir(mode=0o700)
        created = True
    except FileExistsError:
        pass
    except OSError as exc:
        raise StateConflict("%s could not be created" % label) from exc
    resolved = _existing_real_directory(path, label=label)
    if created:
        os.chmod(resolved, 0o700)
    if stat.S_IMODE(resolved.stat().st_mode) != 0o700:
        raise StateConflict("%s permissions must be 0700" % label)
    return resolved


def _workshop_home() -> Path:
    selected = Path(default_workshop_home()).expanduser()
    if not selected.is_absolute():
        raise ContractError("Workshop home must be absolute")
    try:
        selected.mkdir(mode=0o700, parents=True, exist_ok=True)
    except OSError as exc:
        raise StateConflict("Workshop home could not be created") from exc
    return _existing_real_directory(selected, label="Workshop home")


def _source_checkout_root() -> Optional[Path]:
    """Return the repository root when this module is running from ``src/``."""

    module = Path(__file__).resolve()
    if len(module.parents) < 4:
        return None
    candidate = module.parents[3]
    if (
        (candidate / "src" / "workshop" / "workflow" / "native_run.py").resolve()
        != module
        or not (candidate / ".agents" / "product-run" / "AGENTS.md").is_file()
        or not (
            candidate
            / ".agents"
            / "product-run"
            / ".agents"
            / "skills"
            / "autonomous-workshop"
            / "SKILL.md"
        ).is_file()
    ):
        return None
    return _existing_real_directory(candidate, label="Workshop repository")


def _public_example_repository_for_run(run_root: Path) -> Optional[Path]:
    """Return the checkout only for a run created in the new private layout.

    Legacy runs are exact-path compatible but are never retroactively projected
    into a different public-example convention during status or resume.
    """

    expected_runs = _workshop_home() / "runs"
    if (
        run_root.name != "workspace"
        or run_root.parent.parent != expected_runs
    ):
        return None
    return _source_checkout_root()


def _public_example_status_path(run: AgentRun) -> Path:
    return run.host_state_root / _PUBLIC_EXAMPLE_STATUS_NAME


def _record_public_example_projection(
    run: AgentRun,
    *,
    release: NativeRelease,
    made: NativeMade,
    inventor_id: str,
    receipt: Optional[Receipt] = None,
    public_title: Optional[str] = None,
) -> Mapping[str, Any]:
    """Project the toy directory and optionally commit and push it.

    ``receipt`` is the authenticated Factory readback of a published toy.
    ``None`` projects a locally sealed, unpublished toy instead; the archive
    keeps its usual shape and records ``unreleased`` publication status.
    """

    checkpoint = run.snapshot()
    github_requested = _github_publication_requested(run)

    try:
        repository = _public_example_repository_for_run(run.run_root)
    except Exception:
        repository = None
        repository_error = True
    else:
        repository_error = False
    if repository is None:
        public = {
            "status": "error" if repository_error else "unavailable",
            "reason": (
                "Public Git projection is available only for new private runs "
                "started from a Workshop source checkout."
            ),
        }
    else:
        try:
            target = materialize_public_example_if_source_checkout(
                repository,
                run.run_root,
                release=release,
                made=made,
                inventor_id=inventor_id,
                receipt=receipt,
                manager_id=checkpoint.manager_id,
                effort=checkpoint.effort,
                manager_model=checkpoint.manager_model,
                manager_reasoning_effort=checkpoint.manager_reasoning_effort,
                github_requested=github_requested,
                token_summary=_native_token_summary(
                    NativeRunPaths(run.run_root, run.host_state_root),
                    checkpoint,
                ),
                wish_id=checkpoint.product_id,
                stage_timing_record=read_wish_run_timing_record(
                    run.host_state_root / WISH_RUN_TIMING_RECORD_FILENAME,
                    product_id=checkpoint.product_id,
                ),
                public_title=public_title,
                assembly_text=_public_assembly_text(
                    run.run_root,
                    checkpoint.wish_sha256,
                    _verified_owner_contract_amendments(run),
                ),
                printed_primary=_accepted_printed_primary(run),
            )
            target_relative = (
                target.relative_to(repository).as_posix()
                if target is not None
                else None
            )
        except Exception:
            public = {
                "status": "error",
                "reason": (
                    "Git projection failed closed; the sealed Release is "
                    "unchanged and the projection can be retried later."
                ),
            }
        else:
            if target is None:  # pragma: no cover - repository is non-null above
                public = {"status": "unavailable"}
            elif github_requested:
                try:
                    pushed_path = push_toy_directory(
                        repository,
                        target,
                        title=public_title or str(release.product["title"]),
                    )
                except (GitPushError, StateConflict, OSError):
                    public = {
                        "status": "error",
                        "path": target_relative,
                        "reason": (
                            "The toy snapshot was generated, but git add, commit, "
                            "or push failed."
                        ),
                    }
                else:
                    public = {
                        "status": "pushed",
                        "path": pushed_path,
                    }
            else:
                public = {
                    "status": "materialized",
                    "path": target_relative,
                }
    document = {
        "schema_version": 1,
        "kind": "autonomous-workshop.public-example-projection",
        "product_id": checkpoint.product_id,
        "native_release_sha256": release.release_sha256,
        "package_artifact_sha256": release.package_manifest.artifact_sha256,
        "publication_slug": (
            receipt.slug
            if receipt is not None
            else unreleased_public_slug(public_title or release.product["title"])
        ),
        "projection": public,
    }
    try:
        _write_private_json(_public_example_status_path(run), document)
    except Exception:
        # This convenience status is not lifecycle or Factory evidence.
        pass
    return public


def _try_record_public_example_projection(
    run: AgentRun,
    *,
    release: NativeRelease,
    made: NativeMade,
    inventor_id: str,
    receipt: Optional[Receipt] = None,
    public_title: Optional[str] = None,
) -> Mapping[str, Any]:
    """Keep even an unexpected projection regression outside the lifecycle."""

    try:
        return _record_public_example_projection(
            run,
            release=release,
            made=made,
            inventor_id=inventor_id,
            receipt=receipt,
            public_title=public_title,
        )
    except Exception:
        return {
            "status": "error",
            "reason": (
                "Git projection failed outside the lifecycle; the sealed "
                "Release remains authoritative and projection is retryable."
            ),
        }


def _read_public_example_projection(
    run: AgentRun, release: NativeRelease
) -> Mapping[str, Any]:
    path = _public_example_status_path(run)
    if not path.exists() and not path.is_symlink():
        return {"status": "not-attempted"}
    try:
        identity = path.lstat()
        content = path.read_bytes()
    except OSError:
        return {"status": "unavailable"}
    if (
        path.is_symlink()
        or not stat.S_ISREG(identity.st_mode)
        or stat.S_IMODE(identity.st_mode) != 0o600
    ):
        return {"status": "unavailable"}
    try:
        value = _strict_json_bytes(content, label="public example projection")
    except WorkshopError:
        return {"status": "unavailable"}
    expected = {
        "schema_version",
        "kind",
        "product_id",
        "native_release_sha256",
        "package_artifact_sha256",
        "publication_slug",
        "projection",
    }
    projection = value.get("projection")
    if (
        set(value) != expected
        or value.get("schema_version") != 1
        or value.get("kind")
        != "autonomous-workshop.public-example-projection"
        or value.get("product_id") != run.snapshot().product_id
        or value.get("native_release_sha256") != release.release_sha256
        or value.get("package_artifact_sha256")
        != release.package_manifest.artifact_sha256
        or not isinstance(projection, Mapping)
        or projection.get("status")
        not in ("materialized", "pushed", "error", "unavailable")
    ):
        return {"status": "unavailable"}
    return dict(projection)


def _product_run_inventor_source_root(assets: Any) -> Path:
    if assets.source == "repository":
        repository = assets.constitution.parents[2]
        inventors = repository / "inventors"
    else:
        inventors = packaged_inventors_root()
        if inventors is None:
            raise StateConflict("installed Workshop has no Inventors")
    return _existing_real_directory(Path(inventors), label="Inventor source root")


def _inventor_roster(checkpoint: AgentRunCheckpoint) -> InventorRoster:
    """Derive Match's public roster from host-verified custom agents only."""

    inventors: list[InventorRosterEntry] = []
    for item in checkpoint.inventor_roster:
        try:
            entry = InventorRosterEntry(
                inventor_id=item["inventor_id"],
                agent_path=item["agent_path"],
                agent_sha256=item["agent_sha256"],
                source_manifest_sha256=item["source_manifest_sha256"],
                taste_sha256=item["taste_sha256"],
            )
        except (KeyError, TypeError, ContractError) as exc:
            raise StateConflict("host Inventor roster is invalid") from exc
        if checkpoint.input_sha256s.get(entry.agent_path) != entry.agent_sha256:
            raise StateConflict("Inventor roster differs from immutable run inputs")
        inventors.append(entry)
    try:
        return InventorRoster(tuple(inventors))
    except ContractError as exc:
        raise StateConflict("host Inventor roster is invalid") from exc


def _selected_inventor_binding(
    run_root: Path,
    checkpoint: AgentRunCheckpoint,
    assignment: NativeMatchAssignment,
) -> Any:
    """Recover exact Taste and skill identity from the selected custom agent."""

    path = run_root / assignment.selected_agent_path
    try:
        before = path.lstat()
        content = path.read_bytes()
        after = path.lstat()
    except OSError as exc:
        raise StateConflict("selected Inventor custom agent is unavailable") from exc
    if (
        path.is_symlink()
        or not stat.S_ISREG(before.st_mode)
        or (before.st_dev, before.st_ino, before.st_mtime_ns, before.st_size)
        != (after.st_dev, after.st_ino, after.st_mtime_ns, after.st_size)
        or _sha256(content) != assignment.selected_agent_sha256
        or checkpoint.input_sha256s.get(assignment.selected_agent_path)
        != assignment.selected_agent_sha256
    ):
        raise StateConflict("selected Inventor custom agent changed")
    try:
        binding = parse_inventor_custom_agent_bytes(content)
    except ContractError as exc:
        raise StateConflict("selected Inventor custom agent is invalid") from exc
    if (
        binding.inventor_id != assignment.selected_inventor_id
        or binding.agent_path != assignment.selected_agent_path
        or binding.agent_sha256 != assignment.selected_agent_sha256
        or binding.source_manifest_sha256
        != assignment.selected_source_manifest_sha256
        or binding.taste_sha256 != assignment.selected_taste_sha256
    ):
        raise StateConflict("selected Inventor differs from the Match assignment")
    return binding


def _read_contract(
    run_root: Path, artifact: AgentArtifact, contract_type: Any, *, label: str
) -> Any:
    document, content = read_bounded_json_artifact(
        run_root, artifact.path, label=label
    )
    if _sha256(content) != artifact.sha256:
        raise StateConflict("%s differs from its sealed artifact binding" % label)
    return contract_type.from_mapping(document)


def _stage_primary(
    checkpoint: AgentRunCheckpoint, stage: str
) -> AgentArtifact:
    artifacts = checkpoint.stage_artifacts.get(stage)
    if not artifacts:
        raise TransitionError("native run lacks the %s contract" % stage)
    return artifacts[0]


def _stage_subject(stage: str, inputs: Mapping[str, Any]) -> str:
    return _sha256(
        _canonical_json_bytes(
            {
                "schema_version": 1,
                "kind": _SUBJECT_KIND,
                "stage": stage,
                "inputs": dict(inputs),
            }
        )
    )


def _stage_artifact_named(
    checkpoint: AgentRunCheckpoint, stage: str, name: str
) -> AgentArtifact:
    artifacts = checkpoint.stage_artifacts.get(stage, ())
    matches = tuple(item for item in artifacts if PurePosixPath(item.path).name == name)
    if len(matches) != 1:
        raise TransitionError(
            "native run requires exactly one %s artifact from %s" % (name, stage)
        )
    return matches[0]


def _stage_artifact_at(
    checkpoint: AgentRunCheckpoint, stage: str, path: str
) -> AgentArtifact:
    artifacts = checkpoint.stage_artifacts.get(stage, ())
    matches = tuple(item for item in artifacts if item.path == path)
    if len(matches) != 1:
        raise TransitionError(
            "native run requires exactly one %s artifact from %s" % (path, stage)
        )
    return matches[0]


def _routed_invent_contract_paths(
    checkpoint: AgentRunCheckpoint,
) -> tuple[str, str]:
    repairing = bool(
        checkpoint.stage_artifacts.get("invent")
        and "invent" in checkpoint.invalidated_stages
    )
    prefix = (
        "artifacts/invent/r%04d" % checkpoint.round_index
        if repairing
        else "artifacts/invent"
    )
    return "%s/assignment.json" % prefix, "%s/invented.json" % prefix


def _routed_make_creative_paths(round_index: int) -> tuple[str, str]:
    prefix = "artifacts/make/r%04d" % round_index
    return "%s/assignment.json" % prefix, "%s/invented.json" % prefix


def _routed_creative_context(
    run: AgentRun,
    checkpoint: AgentRunCheckpoint,
    roster: InventorRoster,
) -> tuple[
    NativeMatchAssignment,
    NativeInvented,
    AgentArtifact,
    AgentArtifact,
    Any,
]:
    effort = _checkpoint_effort(checkpoint)
    if effort is None:
        raise StateConflict("routed creative context requires a frozen effort")
    creative_stage = "make" if effort.name == "spark" else "invent"
    if effort.name == "spark":
        assignment_path, invented_path = _routed_make_creative_paths(
            checkpoint.round_index
        )
        assignment_artifact = _stage_artifact_at(
            checkpoint, creative_stage, assignment_path
        )
        invented_artifact = _stage_artifact_at(
            checkpoint, creative_stage, invented_path
        )
    else:
        assignment_artifact = _stage_artifact_named(
            checkpoint, creative_stage, "assignment.json"
        )
        invented_artifact = _stage_artifact_named(
            checkpoint, creative_stage, "invented.json"
        )
    assignment = _read_contract(
        run.run_root,
        assignment_artifact,
        NativeMatchAssignment,
        label="routed native Match assignment",
    )
    assignment.assert_context(
        wish_sha256=checkpoint.wish_sha256,
        roster=roster,
    )
    invented = _read_contract(
        run.run_root,
        invented_artifact,
        NativeInvented,
        label="routed native Invented contract",
    )
    invented.assert_context(assignment)
    inventor_binding = _selected_inventor_binding(
        run.run_root, checkpoint, assignment
    )
    return (
        assignment,
        invented,
        assignment_artifact,
        invented_artifact,
        inventor_binding,
    )


def native_run_paths(
    product_id: str,
    *,
    create: bool = False,
) -> NativeRunPaths:
    """Resolve one private Codex workspace and its sibling host state.

    New runs always live below ``$WORKSHOP_HOME/runs``.  Read paths retain
    compatibility with exact path-bound runs created by older Workshop
    versions in a source checkout's ``toys`` directory or in
    ``$WORKSHOP_HOME/toys``.  More than one extant layout is ambiguous and
    fails closed; an active run is never moved between roots.
    """

    product_id = _validated_product_id(product_id)
    home = _workshop_home()
    repository = _source_checkout_root()
    runs = home / "runs"
    run_container = runs / product_id
    new_workspace = run_container / "workspace"
    legacy_workspaces = []
    if repository is not None:
        legacy_workspaces.append(repository / "toys" / product_id)
    legacy_workspaces.append(home / "toys" / product_id)
    # WORKSHOP_HOME may itself be the source checkout.  One exact path is one
    # candidate, not an ambiguity between two names for the same directory.
    workspace_candidates = tuple(
        dict.fromkeys((new_workspace, *legacy_workspaces))
    )
    states = home / "state"
    if create:
        existing = [
            path
            for path in workspace_candidates
            if path.exists() or path.is_symlink()
        ]
        if run_container.exists() or run_container.is_symlink():
            if new_workspace not in existing:
                existing.insert(0, new_workspace)
        if existing:
            raise StateConflict("native run workspace already exists")
        if (states / product_id).exists() or (states / product_id).is_symlink():
            raise StateConflict("native run host state already exists")
        runs = _ensure_private_directory(runs, label="private runs directory")
        states = _ensure_private_directory(states, label="toy state directory")
        try:
            run_container.mkdir(mode=0o700)
        except OSError as exc:
            raise StateConflict(
                "native run container could not be created exclusively"
            ) from exc
        run_container = _existing_real_directory(
            run_container, label="native run container"
        )
        if stat.S_IMODE(run_container.stat().st_mode) != 0o700:
            raise StateConflict("native run container permissions must be 0700")
        workspace = run_container / "workspace"
        host_state = states / product_id
    else:
        present = []
        if run_container.exists() or run_container.is_symlink():
            present.append(new_workspace)
        for candidate in legacy_workspaces:
            if (
                candidate.exists() or candidate.is_symlink()
            ) and candidate not in present:
                present.append(candidate)
        if not present:
            raise StateConflict("native run workspace is unavailable")
        if len(present) != 1:
            raise StateConflict(
                "native run workspace is ambiguous across multiple layouts"
            )
        workspace = present[0]
        if workspace == new_workspace:
            runs = _existing_real_directory(runs, label="private runs directory")
            run_container = _existing_real_directory(
                run_container, label="native run container"
            )
            for path, label in (
                (runs, "private runs directory"),
                (run_container, "native run container"),
            ):
                if stat.S_IMODE(path.stat().st_mode) != 0o700:
                    raise StateConflict("%s permissions must be 0700" % label)
        else:
            legacy_parent = _existing_real_directory(
                workspace.parent, label="legacy toy projects directory"
            )
            del legacy_parent
        states = _existing_real_directory(states, label="toy state directory")
        workspace = _existing_real_directory(
            workspace, label="native run workspace"
        )
        host_state = _existing_real_directory(
            states / product_id, label="toy host-state directory"
        )
        for path, label in (
            (workspace, "native run workspace"),
            (host_state, "toy host-state directory"),
        ):
            if stat.S_IMODE(path.stat().st_mode) != 0o700:
                raise StateConflict("%s permissions must be 0700" % label)
    return NativeRunPaths(
        workspace=workspace,
        host_state=host_state,
    )


def native_run_exists(product_id: str) -> bool:
    """Return whether this id has any native-run state, including partial state."""

    product_id = _validated_product_id(product_id)
    home = Path(default_workshop_home()).expanduser()
    if not home.is_absolute():
        raise ContractError("Workshop home must be absolute")
    repository = _source_checkout_root()
    candidates = [
        home / "runs" / product_id,
        home / "toys" / product_id,
    ]
    if repository is not None:
        candidates.append(repository / "toys" / product_id)
    host_state = home / "state" / product_id
    candidates.append(host_state)
    return any(
        path.exists() or path.is_symlink()
        for path in dict.fromkeys(candidates)
    )


def _open_native_run(product_id: str) -> tuple[AgentRun, AgentRunCheckpoint]:
    paths = native_run_paths(product_id)
    run = _open_budgeted_agent_run(paths)
    return run, run.snapshot()


def _open_budgeted_agent_run(paths: NativeRunPaths) -> AgentRun:
    return AgentRun.open(
        paths.workspace, host_state_root=paths.host_state,
        budget_authority=_persistent_token_budget_authority(paths),
    )


def _artifact_binding(artifact: AgentArtifact) -> dict[str, str]:
    return {"path": artifact.path, "sha256": artifact.sha256}


_SELECTION_PREMATURE_OUTCOME_FEEDBACK = (
    "Workshop preserved a premature stage proposal without accepting it. "
    "Finish inventor selection first: write only the selection marker named "
    "in inputs.workshop_selection, then return. Do not invoke Make or a stage "
    "finalizer until the host supplies the accepted selection. Keep existing "
    "product files; this setup repair does not require regenerating them."
)


def _selection_setup_feedback(run: AgentRun, checkpoint: AgentRunCheckpoint) -> Optional[str]:
    path = run.host_state_root / "inventor-selection-feedback.json"
    if not path.exists() and not path.is_symlink():
        return None
    value = _read_stable_private_json(path, label="selection setup feedback", maximum_bytes=4096)
    if (
        set(value) != {"schema_version", "kind", "product_id", "wish_sha256", "checkpoint_sha256", "proposal_sha256"}
        or type(value["schema_version"]) is not int or value["schema_version"] != 1
        or value["kind"] != "autonomous-workshop.inventor-selection-feedback"
        or value["product_id"] != checkpoint.product_id
        or value["wish_sha256"] != checkpoint.wish_sha256
    ):
        raise StateConflict("selection setup feedback belongs to different host inputs")
    for key in ("checkpoint_sha256", "proposal_sha256"):
        require_sha256(value[key], "selection setup feedback %s" % key)
    preserved = run.host_state_root / "inventor-selection-quarantine" / (value["proposal_sha256"] + ".json")
    content = _read_stable_private_bytes(preserved, label="preserved premature proposal", maximum_bytes=MAX_SELECTION_BYTES)
    if _sha256(content) != value["proposal_sha256"]:
        raise StateConflict("preserved premature selection proposal changed")
    return _SELECTION_PREMATURE_OUTCOME_FEEDBACK


def _quarantine_preselection_outcome(run: AgentRun, checkpoint: AgentRunCheckpoint) -> None:
    """Preserve a setup mistake privately, without a product gate or retry cap."""

    path = run.run_root / _AGENT_OUTCOME_NAME
    try:
        descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
        try:
            before = os.fstat(descriptor)
            if not stat.S_ISREG(before.st_mode) or not 1 <= before.st_size <= MAX_SELECTION_BYTES:
                raise StateConflict("premature selection proposal must be regular bounded bytes")
            with os.fdopen(descriptor, "rb", closefd=False) as stream:
                content = stream.read(MAX_SELECTION_BYTES + 1)
            after = os.fstat(descriptor)
            current = path.lstat()
        finally:
            os.close(descriptor)
    except OSError as error:
        raise StateConflict("premature selection proposal cannot be preserved") from error
    fingerprint = lambda value: (value.st_dev, value.st_ino, value.st_size, value.st_mtime_ns)
    if fingerprint(before) != fingerprint(after) or fingerprint(after) != fingerprint(current) or len(content) != before.st_size:
        raise StateConflict("premature selection proposal changed while preserving")
    digest = _sha256(content)
    directory = _ensure_private_directory(
        run.host_state_root / "inventor-selection-quarantine", label="selection proposal quarantine"
    )
    destination = directory / (digest + ".json")
    _atomic_private_write(destination, content, mode=0o600)
    _write_private_json(run.host_state_root / "inventor-selection-feedback.json", {
        "schema_version": 1, "kind": "autonomous-workshop.inventor-selection-feedback",
        "product_id": checkpoint.product_id, "wish_sha256": checkpoint.wish_sha256,
        "checkpoint_sha256": checkpoint.checkpoint_sha256, "proposal_sha256": digest,
    })
    # Every exact byte is durable above before removing the live proposal slot.
    if fingerprint(path.lstat()) != fingerprint(current):
        raise StateConflict("premature selection proposal changed before quarantine")
    path.unlink()


def _workshop_inventor_selection(
    run: AgentRun, checkpoint: AgentRunCheckpoint, roster: InventorRoster
) -> tuple[Optional[NativeMatchAssignment], Optional[str]]:
    """Bind setup before Make, without a new stage, Goal, or root session."""

    receipt_path = run.host_state_root / INVENTOR_SELECTION_RECEIPT_NAME
    if receipt_path.exists() or receipt_path.is_symlink():
        receipt = _read_stable_private_json(
            receipt_path, label="Workshop inventor selection", maximum_bytes=MAX_SELECTION_BYTES
        )
        return assignment_from_receipt(receipt, checkpoint=checkpoint, roster=roster), None
    required_inventor_id = _load_wish(run.run_root).context.get("inventor_id")
    if required_inventor_id is not None:
        receipt = pinned_selection_receipt(
            checkpoint=checkpoint, roster=roster, required_inventor_id=required_inventor_id
        )
    else:
        marker_path = run.run_root / INVENTOR_SELECTION_MARKER_NAME
        if not marker_path.exists() and not marker_path.is_symlink():
            return None, _selection_setup_feedback(run, checkpoint)
        try:
            identity = marker_path.lstat()
            if not stat.S_ISREG(identity.st_mode) or identity.st_size > MAX_SELECTION_BYTES:
                raise ContractError("selection marker must be a regular JSON file")
            descriptor = os.open(marker_path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
            try:
                opened = os.fstat(descriptor)
                if (opened.st_dev, opened.st_ino) != (identity.st_dev, identity.st_ino):
                    raise ContractError("selection marker changed while opening")
                with os.fdopen(descriptor, "rb", closefd=False) as stream:
                    content = stream.read(MAX_SELECTION_BYTES + 1)
                after = os.fstat(descriptor)
                current = marker_path.lstat()
                fingerprint = lambda value: (value.st_dev, value.st_ino, value.st_size, value.st_mtime_ns)
                if fingerprint(opened) != fingerprint(after) or fingerprint(after) != fingerprint(current):
                    raise ContractError("selection marker changed while reading")
            finally:
                os.close(descriptor)
            receipt = selection_receipt(content, checkpoint=checkpoint, roster=roster)
        except (OSError, ContractError) as error:
            # An agent-authored setup mistake is repairable in this same
            # session; no product work or Make gate has been invoked yet.
            return None, "Correct the inventor-selection marker: %s" % error
    _write_private_json(receipt_path, receipt, mode=0o600)
    return assignment_from_receipt(receipt, checkpoint=checkpoint, roster=roster), None


def _inventor_discovery_index(
    run: AgentRun,
    roster: InventorRoster,
) -> Mapping[str, Any]:
    """Derive the complete cheap-routing index from bound custom-agent bytes."""

    inventors: list[dict[str, str]] = []
    for entry in roster.inventors:
        path = run.run_root / entry.agent_path
        try:
            content = path.read_bytes()
        except OSError as exc:
            raise StateConflict("materialized Inventor agent cannot be read") from exc
        if _sha256(content) != entry.agent_sha256:
            raise StateConflict("materialized Inventor agent differs from its binding")
        binding = parse_inventor_custom_agent_bytes(content)
        taste = parse_taste_bytes(
            binding.taste_bytes,
            path=(
                run.run_root
                / ".codex"
                / "inventor-discovery"
                / entry.inventor_id
                / "TASTE.md"
            ),
        )
        inventors.append({
            "inventor_id": entry.inventor_id,
            "agent_path": entry.agent_path,
            "name": taste.name,
            "description": taste.description,
        })
    return {
        "schema_version": 1,
        "kind": "autonomous-workshop.inventor-discovery-index",
        "roster_sha256": roster.roster_sha256,
        "inventors": inventors,
    }


def _prepare_effort_stage_input(
    run: AgentRun,
    checkpoint: AgentRunCheckpoint,
    *,
    roster: InventorRoster,
    cad_gate_rejection: Optional[Mapping[str, Any]],
    make_proposal_rejection: Optional[Mapping[str, Any]],
    playtest_proposal_rejection: Optional[Mapping[str, Any]],
) -> tuple[str, Mapping[str, Any], Mapping[str, Any]]:
    """Prepare a selectable-effort stage without fabricating skipped stages."""

    effort = _checkpoint_effort(checkpoint)
    if effort is None or checkpoint.stage not in effort.enabled_stages:
        raise TransitionError("native run stage is disabled by its frozen effort")
    stage = checkpoint.stage
    blueprint = ToyBlueprint()
    normal_transition = effort.next_stage(stage)
    context: dict[str, Any] = {
        "roster": roster,
        "blueprint": blueprint,
        "effort": effort,
    }
    base: dict[str, Any] = {
        "effort": effort.name,
        "wish": {"path": "WISH.json", "sha256": checkpoint.wish_sha256},
        "wish_sha256": checkpoint.wish_sha256,
        "inventor_roster": roster.to_dict(),
        "blueprint": blueprint.to_dict(),
        "blueprint_sha256": blueprint.sha256,
    }
    wish_references = _wish_reference_bindings(_load_wish(run.run_root))
    if wish_references:
        base["wish_references"] = wish_references
    vault, vault_binding = _phase_design_vault(run, checkpoint)
    context["design_vault"] = vault
    if vault_binding is not None:
        base["design_vault"] = vault_binding

    if stage == "invent":
        assignment_path, invented_path = _routed_invent_contract_paths(checkpoint)
        subject_inputs: dict[str, Any] = {
            "effort": effort.name,
            "wish_sha256": checkpoint.wish_sha256,
            "inventor_roster_sha256": roster.roster_sha256,
            "blueprint_sha256": blueprint.sha256,
            "repair_round": None,
        }
        inputs: dict[str, Any] = {
            **base,
            "inventor_discovery_index": _inventor_discovery_index(run, roster),
            "assignment_contract_path": assignment_path,
            "contract_path": invented_path,
        }
        prior_paths = checkpoint.stage_artifacts.get("invent")
        if prior_paths:
            if "invent" not in checkpoint.invalidated_stages:
                raise StateConflict("an effort Invent retry requires invalidation")
            (
                prior_assignment,
                prior_invented,
                prior_assignment_artifact,
                prior_invented_artifact,
                unused_binding,
            ) = _routed_creative_context(run, checkpoint, roster)
            del unused_binding
            make_revision_paths = tuple(
                artifact
                for artifact in checkpoint.stage_artifacts.get("make", ())
                if PurePosixPath(artifact.path).name
                == "invent-revision-request.json"
            )
            if make_revision_paths:
                if (
                    len(make_revision_paths) != 1
                    or not _checkpoint_allows_make_invent_revision(checkpoint)
                ):
                    raise StateConflict(
                        "routed re-Invent has an invalid Make revision capability"
                    )
                make_revision_artifact = make_revision_paths[0]
                make_revision = _read_contract(
                    run.run_root,
                    make_revision_artifact,
                    NativeMakeInventRevision,
                    label="routed Make Invent-revision request",
                )
                make_revision.assert_context(
                    prior_assignment,
                    prior_invented,
                    expected_round=checkpoint.round_index - 1,
                )
                make_revision.validate_evidence_tree(run.run_root)
                feedback = [item.to_dict() for item in make_revision.feedback]
                subject_inputs.update(
                    {
                        "repair_round": checkpoint.round_index,
                        "prior_assignment_sha256": (
                            prior_assignment.assignment_sha256
                        ),
                        "prior_invented_sha256": prior_invented.invented_sha256,
                        "prior_invented_artifact_sha256": (
                            prior_invented_artifact.sha256
                        ),
                        "make_revision_request_sha256": (
                            make_revision.revision_request_sha256
                        ),
                        "make_revision_artifact_sha256": (
                            make_revision_artifact.sha256
                        ),
                        "feedback_sha256": make_revision.feedback_sha256,
                    }
                )
                inputs.update(
                    {
                        "repair_round": checkpoint.round_index,
                        "prior_assignment": prior_assignment.to_dict(),
                        "prior_assignment_artifact": _artifact_binding(
                            prior_assignment_artifact
                        ),
                        "prior_invented": prior_invented.to_dict(),
                        "prior_invented_artifact": _artifact_binding(
                            prior_invented_artifact
                        ),
                        "make_revision_request": make_revision.to_dict(),
                        "make_revision_request_artifact": _artifact_binding(
                            make_revision_artifact
                        ),
                        "feedback": feedback,
                        "feedback_sha256": make_revision.feedback_sha256,
                    }
                )
            else:
                prior_made = _read_contract(
                    run.run_root,
                    _stage_primary(checkpoint, "make"),
                    NativeMade,
                    label="prior routed native Made contract",
                )
                prior_made.assert_context(
                    prior_assignment,
                    prior_invented,
                    expected_round=prior_made.round,
                )
                failing_playtested_artifact = _stage_primary(checkpoint, "playtest")
                failing_playtested = _read_contract(
                    run.run_root,
                    failing_playtested_artifact,
                    NativePlaytested,
                    label="failing routed native Playtested contract",
                )
                failing_playtested.assert_context(prior_made, blueprint)
                if failing_playtested.proposed_transition != "invent":
                    raise StateConflict(
                        "routed re-Invent requires concept-revision feedback"
                    )
                feedback = [item.to_dict() for item in failing_playtested.feedback]
                subject_inputs.update(
                    {
                        "repair_round": checkpoint.round_index,
                        "prior_assignment_sha256": (
                            prior_assignment.assignment_sha256
                        ),
                        "prior_invented_sha256": prior_invented.invented_sha256,
                        "prior_invented_artifact_sha256": (
                            prior_invented_artifact.sha256
                        ),
                        "failing_playtested_sha256": (
                            failing_playtested.playtested_sha256
                        ),
                        "feedback_sha256": failing_playtested.feedback_sha256,
                    }
                )
                inputs.update(
                    {
                        "repair_round": checkpoint.round_index,
                        "prior_assignment": prior_assignment.to_dict(),
                        "prior_assignment_artifact": _artifact_binding(
                            prior_assignment_artifact
                        ),
                        "prior_invented": prior_invented.to_dict(),
                        "prior_invented_artifact": _artifact_binding(
                            prior_invented_artifact
                        ),
                        "failing_playtested": failing_playtested.to_dict(),
                        "failing_playtested_artifact": _artifact_binding(
                            failing_playtested_artifact
                        ),
                        "feedback": feedback,
                        "feedback_sha256": failing_playtested.feedback_sha256,
                    }
                )
        # Vault leads reach Invent too (2026-08-29): round one answers for the
        # mechanisms the Wish itself names, a repair round for the sealed
        # concept Make or Playtest just refused -- the same findings Make sees,
        # so the revision is written against them instead of discovering them
        # one stage later.
        if vault is not None:
            if prior_paths:
                lead_concept: Mapping[str, Any] = prior_invented.concept
            else:
                lead_concept = {
                    "mechanisms": list(
                        vault.mechanisms_named_in(_load_wish(run.run_root).objective)
                    )
                }
            inputs["vault_leads"] = vault.leads_for_concept(lead_concept)
            inputs["make_lessons"] = make_lessons(vault, lead_concept)
        subject = _stage_subject("invent", subject_inputs)
        context.update(
            {
                "routed_invent": True,
                "assignment_contract_path": assignment_path,
                "invent_contract_path": invented_path,
            }
        )

    elif stage == "make":
        context["make_transition"] = normal_transition
        if effort.name == "spark":
            assignment_path, invented_path = _routed_make_creative_paths(
                checkpoint.round_index
            )
            common = dict(base)
            common.update(
                {
                    "inventor_discovery_index": _inventor_discovery_index(
                        run, roster
                    ),
                    "creative_source_required": True,
                    "assignment_contract_path": assignment_path,
                    "invented_contract_path": invented_path,
                }
            )
            if selection_enabled(checkpoint):
                selected, feedback = _workshop_inventor_selection(run, checkpoint, roster)
                common["workshop_selection"] = selection_packet(checkpoint, roster, selected)
                if feedback is not None:
                    common["workshop_selection"]["feedback"] = feedback
                context["workshop_selected_assignment"] = selected
            assignment = invented = None
            context.update(
                {
                    "routed_make_creative": True,
                    "assignment_contract_path": assignment_path,
                    "invented_contract_path": invented_path,
                }
            )
            # Spark seals its concept inside Make, so the lessons come from
            # the mechanisms the Wish itself names.
            common["make_lessons"] = make_lessons(
                vault,
                {"mechanisms": list(vault.mechanisms_named_in(_load_wish(run.run_root).objective))}
                if vault is not None
                else None,
            )
        else:
            (
                assignment,
                invented,
                assignment_artifact,
                invented_artifact,
                inventor_binding,
            ) = _routed_creative_context(run, checkpoint, roster)
            context.update(
                {
                    "assignment": assignment,
                    "invented": invented,
                    "inventor_binding": inventor_binding,
                }
            )
            common = {
                **base,
                "assignment": assignment.to_dict(),
                "assignment_artifact": {
                    **_artifact_binding(assignment_artifact),
                    "assignment_sha256": assignment.assignment_sha256,
                },
                "invented": invented.to_dict(),
                "invented_artifact": {
                    **_artifact_binding(invented_artifact),
                    "invented_sha256": invented.invented_sha256,
                },
                "selected_inventor_agent": {
                    "path": assignment.selected_agent_path,
                    "sha256": assignment.selected_agent_sha256,
                    "source_manifest_sha256": (
                        assignment.selected_source_manifest_sha256
                    ),
                    "taste_sha256": assignment.selected_taste_sha256,
                },
            }
            common["vault_leads"] = (
                vault.leads_for_concept(invented.concept) if vault is not None else []
            )
            common["make_lessons"] = make_lessons(vault, invented.concept)
        feedback_artifact: Optional[AgentArtifact] = None
        prior = checkpoint.stage_artifacts.get("playtest")
        if prior and "playtest" in checkpoint.invalidated_stages:
            feedback_artifact = prior[0]
        subject_inputs = {
            "effort": effort.name,
            "wish_sha256": checkpoint.wish_sha256,
            "inventor_roster_sha256": roster.roster_sha256,
            "assignment_sha256": (
                assignment.assignment_sha256 if assignment is not None else None
            ),
            "invented_sha256": (
                invented.invented_sha256 if invented is not None else None
            ),
            "blueprint_sha256": blueprint.sha256,
            "round": checkpoint.round_index,
            "feedback_sha256": (
                feedback_artifact.sha256 if feedback_artifact else None
            ),
            "host_cad_gate_rejection_sha256": (
                cad_gate_rejection["rejection_sha256"]
                if cad_gate_rejection is not None
                else None
            ),
        }
        make_invent_revision_allowed = _checkpoint_allows_make_invent_revision(
            checkpoint
        )
        if make_invent_revision_allowed:
            subject_inputs["make_invent_revision_capability_sha256"] = (
                checkpoint.input_sha256s[MAKE_INVENT_REVISION_CAPABILITY_PATH]
            )
        if make_proposal_rejection is not None:
            subject_inputs["host_make_proposal_rejection_sha256"] = (
                make_proposal_rejection["rejection_sha256"]
            )
        # ADR 0098: a seeded batch's check failure, for the repair turn.
        # Absent in every other run, so their subjects keep their bytes.
        seeded_failure = seeded_batch_host.current_failure(
            run.run_root, run.host_state_root, checkpoint.checkpoint_sha256
        )
        if seeded_failure is not None:
            subject_inputs["seeded_batch_failure_sha256"] = _sha256(
                _canonical_json_bytes(seeded_failure)
            )
        subject = _stage_subject("make", subject_inputs)
        score_history = _playtest_score_history(run.host_state_root)
        inputs = {
            **common,
            "round": checkpoint.round_index,
            "previous_playtest": (
                _artifact_binding(feedback_artifact)
                if feedback_artifact is not None
                else None
            ),
            "score_history": score_history,
            **_score_trend(score_history),
            "repair_base": _repair_base(run, score_history),
            "host_cad_gate_rejection": cad_gate_rejection,
            "product_root": "artifacts/make/r%04d/product"
            % checkpoint.round_index,
            "contract_path": "artifacts/make/r%04d/made.json"
            % checkpoint.round_index,
            "required_root_files": [
                "product.json",
                "assembled.step",
                "assembled.step.json",
            ],
            **({"production_parts_rule": _MAKE_PRODUCTION_PARTS_RULE} if effort.name != "spark" else {}),
        }
        if make_invent_revision_allowed:
            inputs.update(
                {
                    "invent_revision_allowed": True,
                    "invent_revision_contract_path": (
                        "artifacts/make/r%04d/invent-revision-request.json"
                        % checkpoint.round_index
                    ),
                    "invent_revision_evidence_root": (
                        "artifacts/make/r%04d/revision-evidence"
                        % checkpoint.round_index
                    ),
                }
            )
            context["make_invent_revision_allowed"] = True
        if make_proposal_rejection is not None:
            inputs["host_make_proposal_rejection"] = make_proposal_rejection
        if seeded_failure is not None:
            inputs["seeded_batch_failure"] = seeded_failure

    else:
        (
            assignment,
            invented,
            assignment_artifact,
            invented_artifact,
            inventor_binding,
        ) = _routed_creative_context(run, checkpoint, roster)
        made_artifact = _stage_primary(checkpoint, "make")
        made = _read_contract(
            run.run_root,
            made_artifact,
            NativeMade,
            label="routed native Made contract",
        )
        made.assert_context(
            assignment, invented, expected_round=checkpoint.round_index
        )
        context.update(
            {
                "assignment": assignment,
                "invented": invented,
                "made": made,
                "inventor_binding": inventor_binding,
            }
        )
        common = {
            **base,
            "assignment": assignment.to_dict(),
            "assignment_artifact": {
                **_artifact_binding(assignment_artifact),
                "assignment_sha256": assignment.assignment_sha256,
            },
            "invented": invented.to_dict(),
            "invented_artifact": {
                **_artifact_binding(invented_artifact),
                "invented_sha256": invented.invented_sha256,
            },
            "made": made.to_dict(),
            "made_artifact": {
                **_artifact_binding(made_artifact),
                "made_sha256": made.made_sha256,
                "product_artifact_sha256": made.product_manifest.artifact_sha256,
                "product_root": made.product_root,
            },
            "selected_inventor_agent": {
                "path": assignment.selected_agent_path,
                "sha256": assignment.selected_agent_sha256,
                "source_manifest_sha256": assignment.selected_source_manifest_sha256,
                "taste_sha256": assignment.selected_taste_sha256,
            },
            "vault_leads": (
                vault.leads_for_concept(invented.concept) if vault is not None else []
            ),
        }
        if stage == "playtest":
            subject_inputs = {
                "effort": effort.name,
                "made_sha256": made.made_sha256,
                "product_artifact_sha256": made.product_manifest.artifact_sha256,
                "blueprint_sha256": blueprint.sha256,
                "round": checkpoint.round_index,
                "host_cad_gate_rejection_sha256": (
                    cad_gate_rejection["rejection_sha256"]
                    if cad_gate_rejection is not None
                    else None
                ),
            }
            if playtest_proposal_rejection is not None:
                subject_inputs["host_playtest_proposal_rejection_sha256"] = (
                    playtest_proposal_rejection["rejection_sha256"]
                )
            subject = _stage_subject("playtest", subject_inputs)
            inputs = {
                **common,
                "round": checkpoint.round_index,
                "host_cad_gate_rejection": cad_gate_rejection,
                "required_check_ids": list(blueprint.required_playtest_checks()),
                **(
                    {
                        "score_dimensions": list(blueprint.score_dimensions()),
                        "score_floor": blueprint.score_floor(),
                        "score_minimum_reads": blueprint.score_minimum_reads(),
                    }
                    if vault is not None
                    else {}
                ),
                "evidence_root": "artifacts/playtest/r%04d/evidence"
                % checkpoint.round_index,
                "contract_path": "artifacts/playtest/r%04d/playtested.json"
                % checkpoint.round_index,
            }
            if playtest_proposal_rejection is not None:
                inputs["host_playtest_proposal_rejection"] = (
                    playtest_proposal_rejection
                )
        elif stage == "release":
            release_contract = _materialized_release_contract(checkpoint)
            terminal_transition = _materialized_release_terminal_transition(checkpoint)
            normal_transition = terminal_transition
            context.update(
                {
                    "release_contract": release_contract,
                    "terminal_transition": terminal_transition,
                }
            )
            subject_inputs = {
                "effort": effort.name,
                "wish_sha256": checkpoint.wish_sha256,
                "taste_sha256": assignment.selected_taste_sha256,
                "blueprint_sha256": blueprint.sha256,
                "made_sha256": made.made_sha256,
                "product_artifact_sha256": made.product_manifest.artifact_sha256,
                "round": checkpoint.round_index,
                "release_contract": release_contract,
                "host_cad_gate_rejection_sha256": (
                    cad_gate_rejection["rejection_sha256"]
                    if cad_gate_rejection is not None
                    else None
                ),
            }
            inputs = {
                **common,
                "round": checkpoint.round_index,
                "host_cad_gate_rejection": cad_gate_rejection,
                "package_root": (
                    MAKE_OUTPUT_RELEASE_PACKAGE_ROOT
                    if release_contract["native_release_schema_version"] == 4
                    else "artifacts/release/package"
                ),
                "contract_path": "artifacts/release/release.json",
                "release_contract": release_contract,
                "required_package_files": [
                    "product.json",
                ],
                "host_renders": host_renders_stage_input(
                    run.run_root, made, load_host_renders(run.host_state_root, made)
                ),
            }
            if release_contract["manual_path"] is not None:
                inputs["required_package_files"].append(release_contract["manual_path"])
            if release_contract.get("manual_design_evidence_path") is not None:
                inputs["required_package_files"].append(
                    release_contract["manual_design_evidence_path"]
                )
            if effort.includes("playtest"):
                playtested_artifact = _stage_primary(checkpoint, "playtest")
                playtested = _read_contract(
                    run.run_root,
                    playtested_artifact,
                    NativePlaytested,
                    label="routed native Playtested contract",
                )
                playtested.assert_context(made, blueprint)
                if playtested.verdict != "pass":
                    raise TransitionError("Release requires a passing Playtest")
                context["playtested"] = playtested
                subject_inputs.update(
                    {
                        "playtested_sha256": playtested.playtested_sha256,
                        "evidence_artifact_sha256": (
                            playtested.evidence_manifest.artifact_sha256
                        ),
                    }
                )
                inputs.update(
                    {
                        "playtested": playtested.to_dict(),
                        "playtested_artifact": {
                            **_artifact_binding(playtested_artifact),
                            "playtested_sha256": playtested.playtested_sha256,
                            "evidence_artifact_sha256": (
                                playtested.evidence_manifest.artifact_sha256
                            ),
                        },
                    }
                )
            else:
                context["playtested"] = None
                subject_inputs["playtest_status"] = DIRECT_RELEASE_PLAYTEST_STATUS
                inputs["required_package_files"].append(
                    NATIVE_RELEASE_PLAYTEST_OMISSION_PATH
                )
            selected_contract = _pending_spark_release_contract(
                run, checkpoint, subject_inputs, context
            )
            if selected_contract != release_contract:
                subject_inputs["release_contract"] = selected_contract
                context["release_contract"] = selected_contract
                inputs["release_contract"] = selected_contract
                inputs["package_root"] = "artifacts/release/package"
                inputs["required_package_files"] = [
                    selected_contract["manual_path"], "product.json",
                    NATIVE_RELEASE_PLAYTEST_OMISSION_PATH,
                ]
                if selected_contract.get("manual_design_evidence_path") is not None:
                    inputs["required_package_files"].append(selected_contract["manual_design_evidence_path"])
            subject = _stage_subject("release", subject_inputs)
            if effort.name == "spark" and context["release_contract"]["native_release_schema_version"] == 4:
                # Host-only publication consumes the validated typed contract
                # in context. Keep its exact artifact/hash binding in STAGE,
                # without duplicating an arbitrarily large file manifest into
                # a packet which no native Release turn needs to read.
                inputs.pop("made")
        else:  # pragma: no cover - effort membership is checked above
            raise TransitionError("effort route cannot prepare this stage")

    packet = {
        "schema_version": 1,
        "kind": _STAGE_INPUT_KIND,
        "product_id": checkpoint.product_id,
        "stage": stage,
        "checkpoint_sha256": checkpoint.checkpoint_sha256,
        "subject_sha256": subject,
        "next_transition": normal_transition,
        "round": (
            checkpoint.round_index
            if stage in ("make", "playtest", "release")
            else None
        ),
        # Frozen older finalizers require round <= max_rounds. Keep that packet
        # shape without turning legacy metadata into a token-run spending cap.
        "max_rounds": max(checkpoint.max_rounds, checkpoint.round_index)
        if _checkpoint_uses_token_budget(checkpoint)
        else checkpoint.max_rounds,
        "inputs": inputs,
    }
    encoded = _canonical_json_bytes(packet) + b"\n"
    if len(encoded) > _MAX_STAGE_INPUT_BYTES:
        raise ArtifactError("native effort stage input exceeded its byte limit")
    _atomic_private_write(run.run_root / _STAGE_INPUT_NAME, encoded, mode=0o400)
    return subject, packet, context


def _prepare_stage_input(
    run: AgentRun, checkpoint: AgentRunCheckpoint
) -> tuple[str, Mapping[str, Any], Mapping[str, Any]]:
    """Build the exact public input vector for the current native stage.

    The returned context mapping contains typed host values and is never
    serialized for the native session.  The packet is deliberately free of
    credentials and outside-effect receipts.
    """

    stage = checkpoint.stage
    if stage == "wish":
        raise TransitionError("%s does not use a native stage packet" % stage)
    roster = _inventor_roster(checkpoint)
    context: dict[str, Any] = {"roster": roster}
    direct_release = _checkpoint_uses_direct_release(checkpoint)
    cad_gate_rejection = _read_cad_gate_rejection(run, checkpoint)
    make_proposal_rejection = _read_make_proposal_rejection(run, checkpoint)
    make_proposal_rejection = _current_make_proposal_rejection(
        cad_gate_rejection,
        make_proposal_rejection,
    )
    playtest_proposal_rejection = _read_playtest_proposal_rejection(
        run, checkpoint
    )
    if _checkpoint_effort(checkpoint) is not None:
        return _prepare_effort_stage_input(
            run,
            checkpoint,
            roster=roster,
            cad_gate_rejection=cad_gate_rejection,
            make_proposal_rejection=make_proposal_rejection,
            playtest_proposal_rejection=playtest_proposal_rejection,
        )
    normal_transition = {
        "match": "invent",
        "invent": "make",
        "make": "release" if direct_release else "playtest",
        "playtest": "release",
        "release": "complete",
    }[stage]
    round_value: Optional[int] = (
        checkpoint.round_index
        if stage in ("make", "playtest", "release")
        else None
    )

    if stage == "match":
        blueprint = ToyBlueprint()
        subject = match_gate_subject_sha256(
            wish_sha256=checkpoint.wish_sha256,
            inventor_roster_sha256=roster.roster_sha256,
        )
        inputs: Mapping[str, Any] = {
            "wish_sha256": checkpoint.wish_sha256,
            "wish": {"path": "WISH.json", "sha256": checkpoint.wish_sha256},
            "inventor_roster": roster.to_dict(),
            "blueprint": blueprint.to_dict(),
            "blueprint_sha256": blueprint.sha256,
            "contract_path": "artifacts/match/assignment.json",
        }
    else:
        assignment_artifact = _stage_primary(checkpoint, "match")
        assignment = _read_contract(
            run.run_root,
            assignment_artifact,
            NativeMatchAssignment,
            label="native Match assignment",
        )
        assignment.assert_context(
            wish_sha256=checkpoint.wish_sha256, roster=roster
        )
        blueprint = ToyBlueprint()
        inventor_binding = _selected_inventor_binding(
            run.run_root, checkpoint, assignment
        )
        context.update(
            {
                "assignment": assignment,
                "blueprint": blueprint,
                "inventor_binding": inventor_binding,
            }
        )
        common: dict[str, Any] = {
            "wish": {"path": "WISH.json", "sha256": checkpoint.wish_sha256},
            "assignment": assignment.to_dict(),
            "assignment_artifact": {
                **_artifact_binding(assignment_artifact),
                "assignment_sha256": assignment.assignment_sha256,
            },
            "selected_inventor_agent": {
                "path": assignment.selected_agent_path,
                "sha256": assignment.selected_agent_sha256,
                "source_manifest_sha256": (
                    assignment.selected_source_manifest_sha256
                ),
                "taste_sha256": assignment.selected_taste_sha256,
            },
            "blueprint": blueprint.to_dict(),
            "blueprint_sha256": blueprint.sha256,
        }
        vault, vault_binding = _phase_design_vault(run, checkpoint)
        common["design_vault"] = vault_binding
        context["design_vault"] = vault
        if stage == "invent":
            prior_invented_paths = checkpoint.stage_artifacts.get("invent")
            if prior_invented_paths:
                if "invent" not in checkpoint.invalidated_stages:
                    raise StateConflict(
                        "an Invent retry requires explicit Playtest invalidation"
                    )
                prior_invented_artifact = prior_invented_paths[0]
                prior_invented = _read_contract(
                    run.run_root,
                    prior_invented_artifact,
                    NativeInvented,
                    label="prior native Invented contract",
                )
                prior_invented.assert_context(assignment)
                prior_made_artifact = _stage_primary(checkpoint, "make")
                prior_made = _read_contract(
                    run.run_root,
                    prior_made_artifact,
                    NativeMade,
                    label="prior native Made contract",
                )
                prior_made.assert_context(
                    assignment,
                    prior_invented,
                    expected_round=prior_made.round,
                )
                failing_playtested_artifact = _stage_primary(checkpoint, "playtest")
                failing_playtested = _read_contract(
                    run.run_root,
                    failing_playtested_artifact,
                    NativePlaytested,
                    label="failing native Playtested contract",
                )
                failing_playtested.assert_context(prior_made, blueprint)
                if failing_playtested.proposed_transition != "invent":
                    raise StateConflict(
                        "re-Invent requires explicit concept-revision feedback"
                    )
                feedback = [
                    item.to_dict() for item in failing_playtested.feedback
                ]
                subject_inputs = {
                    "wish_sha256": checkpoint.wish_sha256,
                    "assignment_sha256": assignment.assignment_sha256,
                    "taste_sha256": assignment.selected_taste_sha256,
                    "blueprint_sha256": blueprint.sha256,
                    "prior_invented_artifact_sha256": (
                        prior_invented_artifact.sha256
                    ),
                    "prior_invented_sha256": prior_invented.invented_sha256,
                    "failing_playtested_artifact_sha256": (
                        failing_playtested_artifact.sha256
                    ),
                    "failing_playtested_sha256": (
                        failing_playtested.playtested_sha256
                    ),
                    "feedback_sha256": failing_playtested.feedback_sha256,
                    "repair_round": checkpoint.round_index,
                }
                subject = _stage_subject("invent", subject_inputs)
                inputs = {
                    **common,
                    "repair_round": checkpoint.round_index,
                    "prior_invented": prior_invented.to_dict(),
                    "prior_invented_artifact": {
                        **_artifact_binding(prior_invented_artifact),
                        "invented_sha256": prior_invented.invented_sha256,
                    },
                    "failing_playtested": failing_playtested.to_dict(),
                    "failing_playtested_artifact": {
                        **_artifact_binding(failing_playtested_artifact),
                        "playtested_sha256": (
                            failing_playtested.playtested_sha256
                        ),
                    },
                    "feedback": feedback,
                    "feedback_sha256": failing_playtested.feedback_sha256,
                    "contract_path": (
                        "artifacts/invent/r%04d/invented.json"
                        % checkpoint.round_index
                    ),
                }
                context.update(
                    {
                        "prior_invented": prior_invented,
                        "prior_made": prior_made,
                        "failing_playtested": failing_playtested,
                        "invent_contract_path": inputs["contract_path"],
                    }
                )
            else:
                if "invent" in checkpoint.invalidated_stages:
                    raise StateConflict(
                        "re-Invent lacks its exact prior Invented contract"
                    )
                subject = invent_gate_subject_sha256(assignment)
                inputs = {
                    **common,
                    "contract_path": "artifacts/invent/invented.json",
                }
                context["invent_contract_path"] = inputs["contract_path"]
            # Vault leads reach Invent too (2026-08-29): round one for the
            # mechanisms the Wish names outright, a repair round for the
            # sealed concept Playtest just refused -- the findings Make saw.
            if vault is not None:
                if prior_invented_paths:
                    lead_concept: Mapping[str, Any] = prior_invented.concept
                else:
                    lead_concept = {
                        "mechanisms": list(
                            vault.mechanisms_named_in(
                                _load_wish(run.run_root).objective
                            )
                        )
                    }
                inputs["vault_leads"] = vault.leads_for_concept(lead_concept)
                inputs["make_lessons"] = make_lessons(vault, lead_concept)
        else:
            invented_artifact = _stage_primary(checkpoint, "invent")
            invented = _read_contract(
                run.run_root,
                invented_artifact,
                NativeInvented,
                label="native Invented contract",
            )
            invented.assert_context(assignment)
            context["invented"] = invented
            common["invented"] = invented.to_dict()
            common["vault_leads"] = (
                vault.leads_for_concept(invented.concept) if vault is not None else []
            )
            if stage == "make":
                common["make_lessons"] = make_lessons(vault, invented.concept)
            common["invented_artifact"] = {
                **_artifact_binding(invented_artifact),
                "invented_sha256": invented.invented_sha256,
            }
            if stage in ("make", "playtest", "release"):
                if stage == "make":
                    context["make_transition"] = normal_transition
                    feedback_artifact: Optional[AgentArtifact] = None
                    prior = checkpoint.stage_artifacts.get("playtest")
                    if prior and "playtest" in checkpoint.invalidated_stages:
                        feedback_artifact = prior[0]
                    subject_inputs = {
                        "wish_sha256": checkpoint.wish_sha256,
                        "assignment_sha256": assignment.assignment_sha256,
                        "taste_sha256": assignment.selected_taste_sha256,
                        "blueprint_sha256": blueprint.sha256,
                        "invented_sha256": invented.invented_sha256,
                        "round": checkpoint.round_index,
                        "feedback_sha256": (
                            feedback_artifact.sha256 if feedback_artifact else None
                        ),
                        "host_cad_gate_rejection_sha256": (
                            cad_gate_rejection["rejection_sha256"]
                            if cad_gate_rejection is not None
                            else None
                        ),
                    }
                    if make_proposal_rejection is not None:
                        # Omitting this field before the first rejection keeps
                        # pre-upgrade/frozen Make subjects byte-compatible.
                        subject_inputs["host_make_proposal_rejection_sha256"] = (
                            make_proposal_rejection["rejection_sha256"]
                        )
                    subject = _stage_subject("make", subject_inputs)
                    score_history = _playtest_score_history(run.host_state_root)
                    inputs = {
                        **common,
                        "round": checkpoint.round_index,
                        "previous_playtest": (
                            _artifact_binding(feedback_artifact)
                            if feedback_artifact is not None
                            else None
                        ),
                        "score_history": score_history,
                        **_score_trend(score_history),
                        "repair_base": _repair_base(run, score_history),
                        "host_cad_gate_rejection": cad_gate_rejection,
                        "product_root": "artifacts/make/r%04d/product"
                        % checkpoint.round_index,
                        "contract_path": "artifacts/make/r%04d/made.json"
                        % checkpoint.round_index,
                        "required_root_files": [
                            "product.json",
                            "assembled.step",
                            "assembled.step.json",
                        ],
                        "production_parts_rule": _MAKE_PRODUCTION_PARTS_RULE,
                    }
                    if make_proposal_rejection is not None:
                        inputs["host_make_proposal_rejection"] = (
                            make_proposal_rejection
                        )
                else:
                    made_artifact = _stage_primary(checkpoint, "make")
                    made = _read_contract(
                        run.run_root,
                        made_artifact,
                        NativeMade,
                        label="native Made contract",
                    )
                    made.assert_context(
                        assignment, invented, expected_round=checkpoint.round_index
                    )
                    context["made"] = made
                    common["made"] = made.to_dict()
                    common["made_artifact"] = {
                        **_artifact_binding(made_artifact),
                        "made_sha256": made.made_sha256,
                        "product_artifact_sha256": made.product_manifest.artifact_sha256,
                        "product_root": made.product_root,
                    }
                    if stage == "playtest":
                        subject_inputs = {
                            "made_sha256": made.made_sha256,
                            "product_artifact_sha256": made.product_manifest.artifact_sha256,
                            "blueprint_sha256": blueprint.sha256,
                            "round": checkpoint.round_index,
                            "host_cad_gate_rejection_sha256": (
                                cad_gate_rejection["rejection_sha256"]
                                if cad_gate_rejection is not None
                                else None
                            ),
                        }
                        if playtest_proposal_rejection is not None:
                            subject_inputs[
                                "host_playtest_proposal_rejection_sha256"
                            ] = playtest_proposal_rejection["rejection_sha256"]
                        subject = _stage_subject("playtest", subject_inputs)
                        inputs = {
                            **common,
                            "round": checkpoint.round_index,
                            "host_cad_gate_rejection": cad_gate_rejection,
                            "required_check_ids": list(
                                blueprint.required_playtest_checks()
                            ),
                            **(
                                {
                                    "score_dimensions": list(blueprint.score_dimensions()),
                                    "score_floor": blueprint.score_floor(),
                                    "score_minimum_reads": blueprint.score_minimum_reads(),
                                }
                                if vault is not None
                                else {}
                            ),
                            "evidence_root": "artifacts/playtest/r%04d/evidence"
                            % checkpoint.round_index,
                            "contract_path": "artifacts/playtest/r%04d/playtested.json"
                            % checkpoint.round_index,
                        }
                        if playtest_proposal_rejection is not None:
                            inputs["host_playtest_proposal_rejection"] = (
                                playtest_proposal_rejection
                            )
                    else:
                        release_contract = _materialized_release_contract(checkpoint)
                        context["release_contract"] = release_contract
                        terminal_transition = _materialized_release_terminal_transition(
                            checkpoint
                        )
                        context["terminal_transition"] = terminal_transition
                        normal_transition = terminal_transition
                        subject_inputs: dict[str, Any] = {
                            "wish_sha256": checkpoint.wish_sha256,
                            "taste_sha256": assignment.selected_taste_sha256,
                            "blueprint_sha256": blueprint.sha256,
                            "made_sha256": made.made_sha256,
                            "product_artifact_sha256": made.product_manifest.artifact_sha256,
                            "round": checkpoint.round_index,
                            "release_contract": release_contract,
                            "host_cad_gate_rejection_sha256": (
                                cad_gate_rejection["rejection_sha256"]
                                if cad_gate_rejection is not None
                                else None
                            ),
                        }
                        inputs = {
                            **common,
                            "round": checkpoint.round_index,
                            "host_cad_gate_rejection": cad_gate_rejection,
                            "package_root": "artifacts/release/package",
                            "contract_path": "artifacts/release/release.json",
                            "release_contract": release_contract,
                            "required_package_files": [
                                release_contract["manual_path"],
                                "product.json",
                            ],
                        }
                        if (
                            release_contract.get("manual_design_evidence_path")
                            is not None
                        ):
                            inputs["required_package_files"].append(
                                release_contract["manual_design_evidence_path"]
                            )
                        if direct_release:
                            context["playtested"] = None
                            subject_inputs["playtest_status"] = (
                                DIRECT_RELEASE_PLAYTEST_STATUS
                            )
                            inputs["required_package_files"].append(
                                NATIVE_RELEASE_PLAYTEST_OMISSION_PATH
                            )
                        else:
                            playtested_artifact = _stage_primary(
                                checkpoint, "playtest"
                            )
                            playtested = _read_contract(
                                run.run_root,
                                playtested_artifact,
                                NativePlaytested,
                                label="native Playtested contract",
                            )
                            playtested.assert_context(made, blueprint)
                            if playtested.verdict != "pass":
                                raise TransitionError(
                                    "Release requires a passing Playtest"
                                )
                            context["playtested"] = playtested
                            subject_inputs.update(
                                {
                                    "playtested_sha256": playtested.playtested_sha256,
                                    "evidence_artifact_sha256": (
                                        playtested.evidence_manifest.artifact_sha256
                                    ),
                                }
                            )
                            inputs.update(
                                {
                                    "playtested": playtested.to_dict(),
                                    "playtested_artifact": {
                                        **_artifact_binding(playtested_artifact),
                                        "playtested_sha256": playtested.playtested_sha256,
                                        "evidence_artifact_sha256": (
                                            playtested.evidence_manifest.artifact_sha256
                                        ),
                                    },
                                }
                            )
                        subject = _stage_subject("release", subject_inputs)

    packet = {
        "schema_version": 1,
        "kind": _STAGE_INPUT_KIND,
        "product_id": checkpoint.product_id,
        "stage": stage,
        "checkpoint_sha256": checkpoint.checkpoint_sha256,
        "subject_sha256": subject,
        "next_transition": normal_transition,
        "round": round_value,
        "max_rounds": checkpoint.max_rounds,
        "inputs": inputs,
    }
    encoded = _canonical_json_bytes(packet) + b"\n"
    if len(encoded) > _MAX_STAGE_INPUT_BYTES:
        raise ArtifactError("native stage input exceeded its byte limit")
    _atomic_private_write(
        run.run_root / _STAGE_INPUT_NAME, encoded, mode=0o400
    )
    return subject, packet, context


def _phased_deep_capability_path(
    checkpoint: AgentRunCheckpoint,
) -> Optional[str]:
    """Return the exact frozen phased-deep profile path, newest first."""

    for path in (
        DEEP_ECONOMICS_CAPABILITY_PATH,
        DEEP_ECONOMICS_V14_CAPABILITY_PATH,
        DEEP_ECONOMICS_V13_CAPABILITY_PATH,
        DEEP_ECONOMICS_V12_CAPABILITY_PATH,
        DEEP_ECONOMICS_V11_CAPABILITY_PATH,
        DEEP_ECONOMICS_V10_CAPABILITY_PATH,
        DEEP_ECONOMICS_V9_CAPABILITY_PATH,
        DEEP_ECONOMICS_V8_CAPABILITY_PATH,
        DEEP_ECONOMICS_V7_CAPABILITY_PATH,
        DEEP_ECONOMICS_V6_CAPABILITY_PATH,
        DEEP_ECONOMICS_V5_CAPABILITY_PATH,
    ):
        if path in checkpoint.input_sha256s:
            return path
    return None


def _phased_deep_profile_name(checkpoint: AgentRunCheckpoint) -> str:
    """Return the frozen deep profile's human-readable version label."""

    path = _phased_deep_capability_path(checkpoint)
    names = {
        DEEP_ECONOMICS_CAPABILITY_PATH: "v15",
        DEEP_ECONOMICS_V14_CAPABILITY_PATH: "v14",
        DEEP_ECONOMICS_V13_CAPABILITY_PATH: "v13",
        DEEP_ECONOMICS_V12_CAPABILITY_PATH: "v12",
        DEEP_ECONOMICS_V11_CAPABILITY_PATH: "v11",
        DEEP_ECONOMICS_V10_CAPABILITY_PATH: "v10",
        DEEP_ECONOMICS_V9_CAPABILITY_PATH: "v9",
        DEEP_ECONOMICS_V8_CAPABILITY_PATH: "v8",
        DEEP_ECONOMICS_V7_CAPABILITY_PATH: "v7",
        DEEP_ECONOMICS_V6_CAPABILITY_PATH: "v6",
        DEEP_ECONOMICS_V5_CAPABILITY_PATH: "v5",
    }
    return names.get(path, "deep")


def _uses_dynamic_deep_profile(checkpoint: AgentRunCheckpoint) -> bool:
    return (
        checkpoint.manager_id == DEFAULT_MANAGER_ID
        and checkpoint.effort in ("forge", "quest")
        and (
            _phased_deep_capability_path(checkpoint) is not None
            or DEEP_ECONOMICS_V4_CAPABILITY_PATH in checkpoint.input_sha256s
            or DEEP_ECONOMICS_V3_CAPABILITY_PATH in checkpoint.input_sha256s
        )
    )


# The concrete class is patched by host tests, so keep the real type for the
# identity check below.
_CODEX_LAUNCHER_TYPE = CodexNativeSessionLauncher
CLAUDE_MANAGER_ID = "claude"
# Managers whose usage the host can meter against one product token allowance.
TOKEN_BUDGET_MANAGER_IDS = (DEFAULT_MANAGER_ID, CLAUDE_MANAGER_ID)


def _command_budget() -> CommandBudget:
    """Construct this command's two clocks; tests inject a fake clock here."""

    return CommandBudget()


def _save_lifetime_budget(
    paths: NativeRunPaths, checkpoint: AgentRunCheckpoint, budget: LifetimeBudget
) -> None:
    _write_private_json(paths.host_state / "native-budget.json", {
        "schema_version": 1,
        "product_id": checkpoint.product_id,
        "wish_sha256": checkpoint.wish_sha256,
        "capability_sha256": checkpoint.input_sha256s[
            TOKEN_BUDGET_CAPABILITY_PATH
            if TOKEN_BUDGET_CAPABILITY_PATH in checkpoint.input_sha256s
            else TURN_BUDGETS_CAPABILITY_PATH
            if TURN_BUDGETS_CAPABILITY_PATH in checkpoint.input_sha256s
            else LIFETIME_BUDGETS_CAPABILITY_PATH
        ],
        "budget": budget.to_dict(),
    })


def _load_lifetime_budget(
    paths: NativeRunPaths, checkpoint: AgentRunCheckpoint, *, initialize: bool = False
) -> Optional[LifetimeBudget]:
    # Only Codex exposes the host-rebindable timeout used to enforce a smaller
    # remaining allowance. Claude Code streams per-request usage, so it keeps
    # only the product token allowance. Other adapters retain their historical
    # policy.
    capability = (
        TOKEN_BUDGET_CAPABILITY_PATH
        if TOKEN_BUDGET_CAPABILITY_PATH in checkpoint.input_sha256s
        else TURN_BUDGETS_CAPABILITY_PATH
        if TURN_BUDGETS_CAPABILITY_PATH in checkpoint.input_sha256s
        else LIFETIME_BUDGETS_CAPABILITY_PATH
    )
    if capability not in checkpoint.input_sha256s:
        return None
    path = paths.host_state / "native-budget.json"
    if checkpoint.manager_id != DEFAULT_MANAGER_ID:
        if (
            checkpoint.manager_id != CLAUDE_MANAGER_ID
            or capability != TOKEN_BUDGET_CAPABILITY_PATH
        ):
            return None
        if not path.exists() and not path.is_symlink() and not initialize:
            # A Claude run created before its allowance keeps its unbudgeted
            # policy on resume.
            return None
    budget = ProductTokenBudget() if capability == TOKEN_BUDGET_CAPABILITY_PATH else LifetimeTurnBudget() if capability == TURN_BUDGETS_CAPABILITY_PATH else LifetimeBudget()
    if not path.exists() and not path.is_symlink() and initialize:
        _save_lifetime_budget(paths, checkpoint, budget)
        return budget
    value = _read_stable_private_json(path, label="persistent native budget", maximum_bytes=None)
    if (
        set(value) != {"schema_version", "product_id", "wish_sha256", "capability_sha256", "budget"}
        or type(value["schema_version"]) is not int
        or value["schema_version"] != 1
        or value["product_id"] != checkpoint.product_id
        or value["wish_sha256"] != checkpoint.wish_sha256
        or value["capability_sha256"] != checkpoint.input_sha256s[capability]
    ):
        raise StateConflict("persistent native budget binding is invalid")
    try:
        if isinstance(value["budget"], dict) and value["budget"].get("unit") == "tokens":
            if capability != TOKEN_BUDGET_CAPABILITY_PATH and value["budget"].get("previous_budget") is None:
                raise StateConflict("token-budget adoption lacks preserved prior accounting")
            budget = ProductTokenBudget()
        if capability == LIFETIME_BUDGETS_CAPABILITY_PATH and isinstance(value["budget"], dict) and value["budget"].get("unit") == "native_turns":
            if value["budget"].get("previous_time_budget") is None:
                raise StateConflict("turn-budget adoption lacks preserved prior accounting")
            budget = LifetimeTurnBudget()
        budget.restore(value["budget"])
    except (ContractError, TypeError, KeyError) as exc:
        raise StateConflict("persistent native budget is invalid") from exc
    return budget


@dataclass(frozen=True)
class _BudgetCheckpointBinding:
    product_id: str
    wish_sha256: str
    manager_id: str
    input_sha256s: Mapping[str, str]


def _persistent_token_budget_authority(paths: NativeRunPaths):
    """Let AgentRun consult verified host accounting, never invent a capability."""
    def authority(payload: Mapping[str, Any]) -> bool:
        inputs = payload.get("inputs")
        if not isinstance(inputs, list) or any(
            not isinstance(item, Mapping) or not isinstance(item.get("path"), str)
            or not isinstance(item.get("sha256"), str) for item in inputs
        ):
            raise StateConflict("agent run budget input bindings are invalid")
        hashes = {item["path"]: item["sha256"] for item in inputs}
        if len(hashes) != len(inputs) or "WISH.json" not in hashes:
            raise StateConflict("agent run budget input bindings are invalid")
        checkpoint = _BudgetCheckpointBinding(
            product_id=payload.get("product_id"), wish_sha256=hashes["WISH.json"],
            manager_id=payload.get("manager_id", DEFAULT_MANAGER_ID), input_sha256s=hashes,
        )
        return isinstance(_load_lifetime_budget(paths, checkpoint), ProductTokenBudget)
    return authority


def _checkpoint_uses_token_budget(checkpoint: AgentRunCheckpoint) -> bool:
    return bool(getattr(checkpoint, "token_budgeted", False)) or (
        TOKEN_BUDGET_CAPABILITY_PATH in checkpoint.input_sha256s
    )


def _read_product_token_usage(paths, checkpoint):
    session_path = paths.host_state / "codex-session.json"
    if not session_path.exists() and not session_path.is_symlink():
        raise UsageNotReady("native token session has not been bound yet")
    session = _read_stable_private_json(
        session_path, label="native token session", maximum_bytes=32768
    )
    identity = {key: value for key, value in session.items() if key != "checkpoint_sha256"}
    if (
        session.get("product_id") != checkpoint.product_id
        or session.get("wish_sha256") != checkpoint.wish_sha256
        or hashlib.sha256(_canonical_json_bytes(identity)).hexdigest() != session.get("checkpoint_sha256")
        or session.get("run_root_sha256") != hashlib.sha256(str(paths.workspace).encode()).hexdigest()
    ):
        raise StateConflict("native token session binding is invalid")
    sessions = Path(os.environ.get("CODEX_HOME", str(Path.home() / ".codex"))) / "sessions"
    return read_product_usage(sessions, thread_id=session.get("thread_id"), workspace=paths.workspace)


def _adopt_token_budget(paths, checkpoint, limit):
    validate_limit(limit)
    if checkpoint.manager_id not in TOKEN_BUDGET_MANAGER_IDS or checkpoint.status == "complete":
        raise ContractError("token budgeting requires an unfinished Codex or Claude Code product")
    previous = _load_lifetime_budget(paths, checkpoint)
    if previous is None:
        raise ContractError("this frozen run lacks a supported persistent budget")
    if checkpoint.manager_id != DEFAULT_MANAGER_ID:
        # A Claude allowance exists from its first turn, so only its limit moves.
        if not isinstance(previous, ProductTokenBudget):
            raise ContractError("this frozen run lacks a supported persistent budget")
        previous.limit = limit
        _save_lifetime_budget(paths, checkpoint, previous)
        return
    budget = previous if isinstance(previous, ProductTokenBudget) else ProductTokenBudget(limit)
    if budget is not previous:
        budget.previous_budget = previous.to_dict()
    recovered = _read_product_token_usage(paths, checkpoint)
    # Initial adoption needs complete historical coverage. An existing token
    # ledger already tracks pending descendants (including children canceled
    # at the cap); changing its limit must preserve, not deadlock on, them.
    # observe() still rejects lost threads, regressing counters and bad usage.
    if budget is not previous and any(
        thread.get("status") == "pending" for thread in recovered["threads"]
    ):
        raise ContractError("cannot adopt a token cap with unobserved native threads")
    budget.observe(recovered)
    budget.limit = limit
    _save_lifetime_budget(paths, checkpoint, budget)


def _reasoning_override_context(paths, checkpoint):
    validate_reasoning_selection(checkpoint, checkpoint.manager_reasoning_effort)
    if not isinstance(_load_lifetime_budget(paths, checkpoint), ProductTokenBudget):
        raise ContractError("reasoning effort override requires a persistent token budget")
    session = _read_stable_private_json(
        paths.host_state / "codex-session.json",
        label="reasoning effort native session", maximum_bytes=32768,
    )
    return session, reasoning_override_binding(paths, checkpoint, session)


def _read_reasoning_override(paths, checkpoint):
    path = paths.host_state / REASONING_OVERRIDE_NAME
    if not path.exists() and not path.is_symlink():
        return None
    value = _read_stable_private_json(
        path, label="reasoning effort override", maximum_bytes=None,
    )
    _, binding = _reasoning_override_context(paths, checkpoint)
    return validate_reasoning_override(value, binding=binding, checkpoint=checkpoint)


def _set_reasoning_override(paths, checkpoint, effort):
    """Persist explicit operator policy under the caller's run mutation lock."""
    if checkpoint.status == "complete":
        raise ContractError("reasoning effort override requires an unfinished product")
    validate_reasoning_selection(checkpoint, effort)
    previous = _read_reasoning_override(paths, checkpoint)
    session, binding = _reasoning_override_context(paths, checkpoint)
    value = append_reasoning_override(
        previous, binding=binding, checkpoint=checkpoint, session=session,
        effort=effort, requested_at=utc_now(),
    )
    if value is not None:
        _write_private_json(paths.host_state / REASONING_OVERRIDE_NAME, value)


def _token_budget_launcher(paths, checkpoint, launcher, budget, reasoning_override):
    # Preserve the profile identity already used by token-budget sessions.
    # Effort changes never replace the native model or mutate frozen inputs.
    if reasoning_override is not None and launcher.model != checkpoint.manager_model:
        raise ContractError("reasoning effort override must preserve the frozen model")
    result = CodexNativeSessionLauncher(
        model=launcher.model,
        reasoning_effort=(
            reasoning_override["changes"][-1]["effort"]
            if reasoning_override is not None else launcher.reasoning_effort
        ),
        auto_compact_token_limit=launcher.auto_compact_token_limit,
        runtime_profile_sha256=checkpoint.input_sha256s.get(BUDGETS_CAPABILITY_PATH),
        binary=launcher.binary, timeout_seconds=None,
        cli_version=launcher.cli_version,
        popen_factory=launcher._popen_factory,
        version_runner=launcher._version_runner,
    )
    if not supports_rollout_usage_version(result.cli_version):
        raise ContractError("token-budget rollout adapter requires Codex CLI 0.153.4 or newer")
    result.token_budget_observer = _product_token_observer(paths, checkpoint, budget)
    return result


def _root_token_counts(observation):
    if observation is None:
        return {"input_tokens": 0, "output_tokens": 0}
    root = next(thread for thread in observation["threads"]
                if thread["thread_id"] == observation["root_thread_id"])
    return {key: root["tokens"][key] for key in ("input_tokens", "output_tokens")}


def _record_token_accounting_need(paths, checkpoint, baseline, *, completed_turn=False, terminal_usage=None):
    path = paths.host_state / "token-accounting-need.json"
    if path.exists() or path.is_symlink():
        previous = _read_stable_private_json(path, label="token accounting need", maximum_bytes=4096)
        if not (set(previous) == {"schema_version", "product_id", "wish_sha256", "baseline_root_tokens", "completed_turn", "terminal_usage"}
                and previous.get("schema_version") == 1 and type(previous.get("schema_version")) is int
                and previous.get("terminal_usage") is None
                and completed_turn and previous.get("completed_turn") is False
                and previous.get("product_id") == checkpoint.product_id
                and previous.get("wish_sha256") == checkpoint.wish_sha256
                and previous.get("baseline_root_tokens") == baseline):
            return  # Never replace an unresolved completed-turn expectation.
    _write_private_json(path, {
        "schema_version": 1, "product_id": checkpoint.product_id,
        "wish_sha256": checkpoint.wish_sha256, "baseline_root_tokens": baseline,
        "completed_turn": completed_turn, "terminal_usage": terminal_usage,
    })


def _reconcile_token_accounting_need(paths, checkpoint, budget):
    """Recover exact metering before any continuation or pending product effect."""
    path = paths.host_state / "token-accounting-need.json"
    if not path.exists() and not path.is_symlink():
        return
    need = _read_stable_private_json(path, label="token accounting need", maximum_bytes=4096)
    def counters(value):
        return (isinstance(value, dict) and set(value) == {"input_tokens", "output_tokens"}
                and all(type(count) is int and 0 <= count <= 10**12 for count in value.values()))
    if (set(need) != {"schema_version", "product_id", "wish_sha256", "baseline_root_tokens", "completed_turn", "terminal_usage"}
            or need["schema_version"] != 1 or type(need["schema_version"]) is not int
            or need["product_id"] != checkpoint.product_id or need["wish_sha256"] != checkpoint.wish_sha256
            or not counters(need["baseline_root_tokens"]) or type(need["completed_turn"]) is not bool
            or (need["terminal_usage"] is not None and not counters(need["terminal_usage"]))
            or (not need["completed_turn"] and need["terminal_usage"] is not None)):
        raise StateConflict("token accounting need binding is invalid")
    value = _read_product_token_usage(paths, checkpoint)
    budget.observe(value)
    _save_lifetime_budget(paths, checkpoint, budget)
    current = _root_token_counts(value)
    baseline = need["baseline_root_tokens"]
    terminal = need["terminal_usage"]
    if need["completed_turn"]:
        advanced = any(current[key] > baseline[key] for key in current)
        if terminal is None:
            reconciled = advanced
        else:
            # Codex has emitted both request-local deltas and cumulative root
            # counters in turn.completed across supported resume paths. Accept
            # either exact monotonic relationship without guessing between
            # them or weakening the requirement that the rollout advanced.
            delta_reconciled = all(
                current[key] >= baseline[key] + terminal[key]
                for key in current
            )
            cumulative_reconciled = (
                all(
                    current[key] >= terminal[key] >= baseline[key]
                    for key in current
                )
                and any(terminal[key] > baseline[key] for key in current)
            )
            root = next(thread for thread in value["threads"]
                        if thread["thread_id"] == value["root_thread_id"])
            snapshot = root.get("terminal_notification")
            ledger_reconciled = (
                root.get("accounting_source") == "response-ledger-v1"
                and isinstance(snapshot, dict)
                and all(type(snapshot.get(key)) is int
                        and snapshot[key] == terminal[key] for key in current)
            )
            reconciled = advanced and (
                delta_reconciled or cumulative_reconciled or ledger_reconciled
            )
        if not reconciled:
            raise UsageUnavailable("completed native turn lacks reconciled token usage")
    path.unlink()


def _product_token_observer(paths, checkpoint, budget):
    baseline = _root_token_counts(budget.observation)
    def observe():
        try:
            value = _read_product_token_usage(paths, checkpoint)
            budget.observe(value)
            _save_lifetime_budget(paths, checkpoint, budget)
        except UsageNotReady:
            if budget.observation is None:
                return  # Pre-identity startup, not fabricated zero-token usage.
            _record_token_accounting_need(paths, checkpoint, baseline)
            raise
        except (WorkshopError, OSError, ValueError):
            _record_token_accounting_need(paths, checkpoint, baseline)
            _write_private_json(paths.host_state / "token-budget-stop.json", {
                "reason": "native token usage unavailable or inconsistent",
                "product_id": checkpoint.product_id,
            })
            raise
        if budget.exhausted(checkpoint.stage):
            _write_private_json(paths.host_state / "token-budget-stop.json", {
                "reason": "product token limit reached", "product_id": checkpoint.product_id,
            })
            try:
                _queue_make_budget_lesson(paths, checkpoint, budget)
            except (WorkshopError, OSError):
                pass  # the stop record above is the authority; the lesson is enrichment
            raise ContractError("product token limit reached")

    def reconcile_completed_turn(usage):
        terminal = None if usage is None else {"input_tokens": usage[0], "output_tokens": usage[3]}
        _record_token_accounting_need(
            paths, checkpoint, baseline, completed_turn=True, terminal_usage=terminal
        )
        _reconcile_token_accounting_need(paths, checkpoint, budget)

    observe.reconcile_completed_turn = reconcile_completed_turn
    return observe


_CLAUDE_TOKEN_SOURCE = "claude-native-stream-v1"


def _resumed_session_tokens(prior, counters, streamed):
    """One session's running total after a later invocation resumed it.

    The prior charge plus this invocation's streamed requests, raised by the
    invocation's own counters (whose result totals the whole session). No
    counter falls below the session's recorded charge.
    """

    tokens = {key: max(prior[key] + streamed[key], counters[key]) for key in prior}
    tokens["input_tokens"] = max(
        tokens["input_tokens"], tokens["cached_input_tokens"] + tokens["cache_write_input_tokens"]
    )
    tokens["output_tokens"] = max(tokens["output_tokens"], tokens["reasoning_output_tokens"])
    return tokens


def _claude_token_observer(paths, checkpoint, budget):
    """Charge one Claude invocation's streamed usage to the product allowance.

    The ledger holds one observed thread per native session (#84). A
    ``--print`` invocation of a new session adds a thread; one that resumes a
    recorded session replaces that thread's counters with the session's new
    running total and counts the invocation, because a resumed result totals
    the whole session. Threads recorded before sessions were named never
    match, so their recorded charge stays as it was. The launcher reports
    running counters as requests stream in and the final counters once the
    invocation ends; the ledger is durable per report.
    """

    previous = [] if budget.observation is None else budget.observation["threads"]
    thread_id = "claude-invocation-%06d" % (len(previous) + 1)
    root_thread_id = previous[0]["thread_id"] if previous else thread_id

    def observe(counters, *, final=False, session_id=None, streamed=None):
        index = next((
            position for position, thread in enumerate(previous)
            if session_id is not None and thread.get("session_id") == session_id
        ), None)
        if index is None:
            thread = {"thread_id": thread_id, "status": "observed", "tokens": dict(counters),
                      "invocations": 1}
            if session_id is not None:
                thread["session_id"] = session_id
            threads = [*previous, thread]
        else:
            prior = previous[index]
            threads = list(previous)
            threads[index] = {
                **prior,
                "tokens": _resumed_session_tokens(
                    prior["tokens"], counters, counters if streamed is None else streamed
                ),
                "invocations": prior.get("invocations", 1) + 1,
            }
        totals = {key: sum(thread["tokens"][key] for thread in threads) for key in counters}
        try:
            budget.observe({
                "schema_version": 1, "source": _CLAUDE_TOKEN_SOURCE, "status": "observed",
                "root_thread_id": root_thread_id, "threads": threads, "tokens": totals,
                "total_tokens": totals["input_tokens"] + totals["output_tokens"],
            })
            _save_lifetime_budget(paths, checkpoint, budget)
        except (WorkshopError, OSError, ValueError):
            _write_private_json(paths.host_state / "token-budget-stop.json", {
                "reason": "native token usage unavailable or inconsistent",
                "product_id": checkpoint.product_id,
            })
            raise
        if budget.exhausted(checkpoint.stage):
            _write_private_json(paths.host_state / "token-budget-stop.json", {
                "reason": "product token limit reached", "product_id": checkpoint.product_id,
            })
            try:
                _queue_make_budget_lesson(paths, checkpoint, budget)
            except (WorkshopError, OSError):
                pass  # the stop record above is the authority; the lesson is enrichment
            raise ContractError("product token limit reached")

    return observe


def _meter_claude_turn(paths, checkpoint, launcher, budget):
    """Bind one Claude turn to the product allowance instead of a wall clock.

    Tokens bound a budgeted turn (ADR 0049), so the adapter's one-hour default
    boundary is lifted; an operator-selected boundary still applies.
    """

    launcher.token_budget_observer = _claude_token_observer(paths, checkpoint, budget)
    if _turn_override(checkpoint) is _NO_TURN_OVERRIDE:
        launcher.timeout_seconds = None


def _adopt_turn_budget(paths: NativeRunPaths, checkpoint: AgentRunCheckpoint) -> None:
    """Explicit operator-only adoption before the first creative stage passes.

    Retain the frozen session, tool bytes and prior clock record. Conservative
    telemetry is used only to seed this one opt-in migration, never to enforce
    subsequent budgets. Missing or ambiguous history refuses migration.
    """
    budget = _load_lifetime_budget(paths, checkpoint)
    if isinstance(budget, ProductTokenBudget):
        raise ContractError("a token-budgeted run cannot switch back to turn accounting")
    if isinstance(budget, LifetimeTurnBudget):
        return  # Repeating the option must never replenish the allowance.
    if budget is None or checkpoint.stage not in {"make", "invent"} or checkpoint.status != "active":
        raise ContractError("turn-budget adoption requires an active first creative stage with a persistent budget")
    path = paths.host_state / NATIVE_PROGRESS_FILENAME
    progress = trusted_native_progress(
        path, product_id=checkpoint.product_id, wish_sha256=checkpoint.wish_sha256,
        checkpoint_sha256=checkpoint.checkpoint_sha256, checkpoint_stage=checkpoint.stage,
    )
    if (
        progress is None
        or progress.native_turns != native_progress_turn_floor(path)
        or progress.stage_attempt != progress.native_turns
        or set(budget._spent_by_step) != {checkpoint.stage}
    ):
        raise StateConflict("cannot safely reconstruct prior turns for budget adoption")
    adopted = LifetimeTurnBudget()
    adopted.used_by_stage = {checkpoint.stage: progress.native_turns}
    adopted.previous_time_budget = budget.to_dict()
    adopted.restore(adopted.to_dict())
    _save_lifetime_budget(paths, checkpoint, adopted)


def _uses_command_budget(checkpoint: AgentRunCheckpoint) -> bool:
    """Whether this frozen run replaced its turn counters with two clocks."""

    return uses_command_budget(checkpoint.input_sha256s)


_NO_TURN_OVERRIDE = object()


def _turn_override(checkpoint: AgentRunCheckpoint) -> Any:
    """Return the operator-selected turn boundary frozen into this run.

    ``_NO_TURN_OVERRIDE`` means the run keeps its frozen policy boundary.
    ``None`` means the operator removed the host wall clock entirely. An int is
    an exact number of seconds that outranks every host-side clamp, including
    the budgeted Spark boundary and a remaining step clock.
    """

    if getattr(checkpoint, "turn_untimed", False):
        return None
    seconds = getattr(checkpoint, "turn_seconds", None)
    return _NO_TURN_OVERRIDE if seconds is None else seconds


def _budgeted_turn_launcher(
    checkpoint: AgentRunCheckpoint,
    launcher: NativeSessionLauncher,
    seconds: int,
) -> NativeSessionLauncher:
    """Rebind one already-shaped launcher to what the clocks still allow.

    The frozen budgets file becomes the runtime profile identity, so a turn
    boundary that shrinks as a clock runs down never reads as policy drift on
    the next resume of the same persistent session.
    """

    digest = checkpoint.input_sha256s.get(BUDGETS_CAPABILITY_PATH)
    if (
        digest is None
        or checkpoint.manager_id != DEFAULT_MANAGER_ID
        or not isinstance(launcher, _CODEX_LAUNCHER_TYPE)
    ):
        # Only the concrete Codex launcher exposes a turn boundary to rebind.
        # Every other Manager, every injected test launcher, and every patched
        # construction is used exactly as the caller built it.
        return launcher
    frozen_turn_ceiling = getattr(launcher, "timeout_seconds", None)
    override = _turn_override(checkpoint)
    if override is not _NO_TURN_OVERRIDE:
        # An explicit operator boundary outranks both clamps below. The clocks
        # keep accounting for what this turn spends; they no longer cut it short.
        effective_seconds = override
    else:
        effective_seconds = (
            min(seconds, frozen_turn_ceiling)
            if type(frozen_turn_ceiling) is int
            else seconds
        )
        if checkpoint.effort == "spark" and (
            SPARK_ECONOMICS_CAPABILITY_PATH in checkpoint.input_sha256s
            or SPARK_ECONOMICS_V3_CAPABILITY_PATH in checkpoint.input_sha256s
        ):
            effective_seconds = min(effective_seconds, SPARK_BUDGETED_TURN_SECONDS)
    if (
        frozen_turn_ceiling == effective_seconds
        and getattr(launcher, "runtime_profile_sha256", None) == digest
    ):
        return launcher
    return CodexNativeSessionLauncher(
        model=launcher.model,
        reasoning_effort=launcher.reasoning_effort,
        auto_compact_token_limit=launcher.auto_compact_token_limit,
        runtime_profile_sha256=digest,
        timeout_seconds=effective_seconds,
        binary=launcher.binary,
        cli_version=launcher.cli_version,
        popen_factory=launcher._popen_factory,
        version_runner=launcher._version_runner,
    )


def _codex_launcher_for(
    checkpoint: AgentRunCheckpoint,
    *,
    reasoning_effort: str,
    **kwargs: Any,
) -> NativeSessionLauncher:
    """Apply a new run's frozen CLI choice over legacy stage-shaped defaults."""

    runtime_kwargs = dict(kwargs)
    if checkpoint.manager_model is not None:
        runtime_kwargs["model"] = checkpoint.manager_model
    override = _turn_override(checkpoint)
    if override is not _NO_TURN_OVERRIDE:
        # One operator boundary replaces every stage-shaped default below.
        runtime_kwargs["timeout_seconds"] = override
    return CodexNativeSessionLauncher(
        reasoning_effort=(
            checkpoint.manager_reasoning_effort or reasoning_effort
        ),
        **runtime_kwargs,
    )


def _native_launcher(
    checkpoint: AgentRunCheckpoint,
    *,
    initial_make_proof_boundary: bool = False,
    recoverable_continuation: bool = False,
) -> NativeSessionLauncher:
    """Construct the frozen Manager launcher.

    Codex stays constructed here so existing host tests can patch the concrete
    class without going through the registry. Other Managers load by id. New
    Marked Spark runs use Codex's low economics profile. Marked Forge and Quest
    v11 through v3 runs shape reasoning and turn boundaries while
    binding their whole frozen profile to one persistent session. Deep-v2
    retains its effective all-high session binding; deep-v1 retains its
    historical all-high profile.
    Older runs lack those markers and retain their historical profile on resume.
    """

    if checkpoint.manager_id == DEFAULT_MANAGER_ID:
        phased_deep_path = _phased_deep_capability_path(checkpoint)
        if checkpoint.effort in ("forge", "quest") and phased_deep_path:
            if checkpoint.stage == "invent":
                reasoning_effort = (
                    "medium" if recoverable_continuation else "high"
                )
                timeout_seconds = (
                    DEEP_V5_INVENT_RECOVERY_TIMEOUT_SECONDS
                    if recoverable_continuation
                    else DEEP_V5_INITIAL_INVENT_TIMEOUT_SECONDS
                )
            elif checkpoint.stage == "make":
                reasoning_effort = (
                    "medium" if initial_make_proof_boundary else "high"
                )
                if initial_make_proof_boundary:
                    timeout_seconds = (
                        DEEP_V8_INITIAL_MAKE_PROOF_TIMEOUT_SECONDS
                        if phased_deep_path in (
                            DEEP_ECONOMICS_CAPABILITY_PATH,
                            DEEP_ECONOMICS_V14_CAPABILITY_PATH,
                            DEEP_ECONOMICS_V13_CAPABILITY_PATH,
                            DEEP_ECONOMICS_V12_CAPABILITY_PATH,
                            DEEP_ECONOMICS_V11_CAPABILITY_PATH,
                            DEEP_ECONOMICS_V10_CAPABILITY_PATH,
                            DEEP_ECONOMICS_V9_CAPABILITY_PATH,
                            DEEP_ECONOMICS_V8_CAPABILITY_PATH,
                        )
                        else DEEP_V5_INITIAL_MAKE_PROOF_TIMEOUT_SECONDS
                    )
                elif (
                    phased_deep_path in (
                        DEEP_ECONOMICS_CAPABILITY_PATH,
                        DEEP_ECONOMICS_V14_CAPABILITY_PATH,
                        DEEP_ECONOMICS_V13_CAPABILITY_PATH,
                        DEEP_ECONOMICS_V12_CAPABILITY_PATH,
                        DEEP_ECONOMICS_V11_CAPABILITY_PATH,
                        DEEP_ECONOMICS_V10_CAPABILITY_PATH,
                    )
                    and not recoverable_continuation
                ):
                    timeout_seconds = (
                        DEEP_V13_INITIAL_FINAL_MAKE_TIMEOUT_SECONDS
                        if phased_deep_path in (
                            DEEP_ECONOMICS_CAPABILITY_PATH,
                            DEEP_ECONOMICS_V14_CAPABILITY_PATH,
                            DEEP_ECONOMICS_V13_CAPABILITY_PATH,
                        )
                        else (
                            DEEP_V12_INITIAL_FINAL_MAKE_TIMEOUT_SECONDS
                            if phased_deep_path
                            == DEEP_ECONOMICS_V12_CAPABILITY_PATH
                            else (
                                DEEP_V11_INITIAL_FINAL_MAKE_TIMEOUT_SECONDS
                                if phased_deep_path
                                == DEEP_ECONOMICS_V11_CAPABILITY_PATH
                                else DEEP_V10_INITIAL_FINAL_MAKE_TIMEOUT_SECONDS
                            )
                        )
                    )
                else:
                    timeout_seconds = DEEP_NATIVE_TURN_TIMEOUT_SECONDS
            else:
                reasoning_effort = "medium"
                timeout_seconds = DEEP_NATIVE_TURN_TIMEOUT_SECONDS
            return _codex_launcher_for(
                checkpoint,
                reasoning_effort=reasoning_effort,
                auto_compact_token_limit=(
                    DEEP_AUTO_COMPACT_TOKEN_LIMIT
                    if phased_deep_path in (
                        DEEP_ECONOMICS_CAPABILITY_PATH,
                        DEEP_ECONOMICS_V14_CAPABILITY_PATH,
                        DEEP_ECONOMICS_V13_CAPABILITY_PATH,
                        DEEP_ECONOMICS_V12_CAPABILITY_PATH,
                        DEEP_ECONOMICS_V11_CAPABILITY_PATH,
                        DEEP_ECONOMICS_V10_CAPABILITY_PATH,
                        DEEP_ECONOMICS_V9_CAPABILITY_PATH,
                    )
                    else DEEP_LEGACY_AUTO_COMPACT_TOKEN_LIMIT
                ),
                runtime_profile_sha256=checkpoint.input_sha256s[phased_deep_path],
                timeout_seconds=timeout_seconds,
            )
        if (
            checkpoint.effort in ("forge", "quest")
            and DEEP_ECONOMICS_V4_CAPABILITY_PATH in checkpoint.input_sha256s
        ):
            return _codex_launcher_for(
                checkpoint,
                reasoning_effort=(
                    "high" if checkpoint.stage in ("invent", "make") else "medium"
                ),
                auto_compact_token_limit=(
                    DEEP_MAKE_AUTO_COMPACT_TOKEN_LIMIT
                    if checkpoint.stage == "make"
                    else DEEP_LEGACY_AUTO_COMPACT_TOKEN_LIMIT
                ),
                runtime_profile_sha256=checkpoint.input_sha256s[
                    DEEP_ECONOMICS_V4_CAPABILITY_PATH
                ],
                timeout_seconds=(
                    DEEP_INITIAL_MAKE_PROOF_TIMEOUT_SECONDS
                    if checkpoint.stage == "make" and initial_make_proof_boundary
                    else DEEP_NATIVE_TURN_TIMEOUT_SECONDS
                ),
            )
        if (
            checkpoint.effort in ("forge", "quest")
            and DEEP_ECONOMICS_V3_CAPABILITY_PATH in checkpoint.input_sha256s
        ):
            return _codex_launcher_for(
                checkpoint,
                reasoning_effort=(
                    "high" if checkpoint.stage == "invent" else "medium"
                ),
                auto_compact_token_limit=DEEP_LEGACY_AUTO_COMPACT_TOKEN_LIMIT,
                runtime_profile_sha256=checkpoint.input_sha256s[
                    DEEP_ECONOMICS_V3_CAPABILITY_PATH
                ],
                timeout_seconds=(
                    DEEP_INITIAL_MAKE_PROOF_TIMEOUT_SECONDS
                    if checkpoint.stage == "make" and initial_make_proof_boundary
                    else DEEP_NATIVE_TURN_TIMEOUT_SECONDS
                ),
            )
        if (
            checkpoint.effort in ("forge", "quest")
            and DEEP_ECONOMICS_V2_CAPABILITY_PATH in checkpoint.input_sha256s
        ):
            return _codex_launcher_for(
                checkpoint,
                # V2 bound the first stage's exact turn configuration to the
                # persistent thread before stage-shaped resume was supported.
                # Keep its effective all-high policy so a stopped historical
                # run can resume without same-version runtime-policy drift.
                reasoning_effort="high",
                auto_compact_token_limit=DEEP_LEGACY_AUTO_COMPACT_TOKEN_LIMIT,
                timeout_seconds=DEEP_NATIVE_TURN_TIMEOUT_SECONDS,
            )
        if (
            checkpoint.effort in ("forge", "quest")
            and DEEP_ECONOMICS_V1_CAPABILITY_PATH in checkpoint.input_sha256s
        ):
            return _codex_launcher_for(
                checkpoint,
                reasoning_effort="high",
                auto_compact_token_limit=DEEP_V1_AUTO_COMPACT_TOKEN_LIMIT,
                timeout_seconds=DEEP_NATIVE_TURN_TIMEOUT_SECONDS,
            )
        if (
            checkpoint.effort == "spark"
            and SPARK_ECONOMICS_CAPABILITY_PATH in checkpoint.input_sha256s
        ):
            # A v4 run materializes the preserved v1-v3 references too, so this
            # newest marker is checked before them.
            return _codex_launcher_for(
                checkpoint,
                reasoning_effort="low",
                auto_compact_token_limit=SPARK_V4_AUTO_COMPACT_TOKEN_LIMIT,
                timeout_seconds=SPARK_NATIVE_TURN_TIMEOUT_SECONDS,
            )
        if (
            checkpoint.effort == "spark"
            and SPARK_ECONOMICS_V3_CAPABILITY_PATH in checkpoint.input_sha256s
        ):
            return _codex_launcher_for(
                checkpoint,
                reasoning_effort="low",
                auto_compact_token_limit=SPARK_AUTO_COMPACT_TOKEN_LIMIT,
                timeout_seconds=SPARK_NATIVE_TURN_TIMEOUT_SECONDS,
            )
        if (
            checkpoint.effort == "spark"
            and SPARK_ECONOMICS_V2_CAPABILITY_PATH in checkpoint.input_sha256s
        ):
            return _codex_launcher_for(
                checkpoint,
                reasoning_effort="low",
                auto_compact_token_limit=SPARK_AUTO_COMPACT_TOKEN_LIMIT,
            )
        reasoning_effort = (
            "low"
            if checkpoint.effort == "spark"
            and SPARK_ECONOMICS_V1_CAPABILITY_PATH in checkpoint.input_sha256s
            else "high"
        )
        return _codex_launcher_for(
            checkpoint,
            reasoning_effort=reasoning_effort,
        )
    launcher_kwargs: dict[str, Any] = {}
    if checkpoint.manager_model is not None:
        launcher_kwargs["model"] = checkpoint.manager_model
    if checkpoint.manager_reasoning_effort is not None:
        launcher_kwargs["reasoning_effort"] = checkpoint.manager_reasoning_effort
    if (
        checkpoint.manager_id == CLAUDE_MANAGER_ID
        and CONTEXT_COMPACTION_CAPABILITY_PATH in checkpoint.input_sha256s
    ):
        launcher_kwargs["autocompact_tokens"] = WIDE_AUTO_COMPACT_TOKEN_LIMIT
    override = _turn_override(checkpoint)
    if override is not _NO_TURN_OVERRIDE:
        launcher_kwargs["timeout_seconds"] = override
    return manager_launcher(checkpoint.manager_id, **launcher_kwargs)


def _native_turn_limit(checkpoint: AgentRunCheckpoint) -> int:
    """Return the per-invocation turn cap frozen into this Manager run."""

    if (
        checkpoint.manager_id == DEFAULT_MANAGER_ID
        and checkpoint.effort in ("forge", "quest")
        and (
            _phased_deep_capability_path(checkpoint) is not None
            or DEEP_ECONOMICS_V4_CAPABILITY_PATH in checkpoint.input_sha256s
            or DEEP_ECONOMICS_V3_CAPABILITY_PATH in checkpoint.input_sha256s
            or DEEP_ECONOMICS_V2_CAPABILITY_PATH in checkpoint.input_sha256s
        )
    ):
        return DEEP_NATIVE_TURN_LIMIT
    if (
        checkpoint.manager_id == DEFAULT_MANAGER_ID
        and checkpoint.effort in ("forge", "quest")
        and DEEP_ECONOMICS_V1_CAPABILITY_PATH in checkpoint.input_sha256s
    ):
        return DEEP_V1_NATIVE_TURN_LIMIT
    return _MAX_NATIVE_TURNS


def _deep_make_critical_path_prompt(
    checkpoint: AgentRunCheckpoint,
    *,
    proof_boundary: bool = True,
) -> str:
    """Return the versioned first-proof instruction for an initial Make turn."""

    if not (
        checkpoint.stage == "make"
        and checkpoint.effort in ("forge", "quest")
        and (
            DEEP_ECONOMICS_CAPABILITY_PATH in checkpoint.input_sha256s
            or DEEP_ECONOMICS_V14_CAPABILITY_PATH in checkpoint.input_sha256s
            or DEEP_ECONOMICS_V13_CAPABILITY_PATH in checkpoint.input_sha256s
            or DEEP_ECONOMICS_V12_CAPABILITY_PATH in checkpoint.input_sha256s
            or DEEP_ECONOMICS_V11_CAPABILITY_PATH in checkpoint.input_sha256s
            or DEEP_ECONOMICS_V10_CAPABILITY_PATH in checkpoint.input_sha256s
            or DEEP_ECONOMICS_V9_CAPABILITY_PATH in checkpoint.input_sha256s
            or DEEP_ECONOMICS_V8_CAPABILITY_PATH in checkpoint.input_sha256s
            or DEEP_ECONOMICS_V7_CAPABILITY_PATH in checkpoint.input_sha256s
            or DEEP_ECONOMICS_V6_CAPABILITY_PATH in checkpoint.input_sha256s
            or DEEP_ECONOMICS_V5_CAPABILITY_PATH in checkpoint.input_sha256s
            or DEEP_ECONOMICS_V4_CAPABILITY_PATH in checkpoint.input_sha256s
            or DEEP_ECONOMICS_V3_CAPABILITY_PATH in checkpoint.input_sha256s
            or DEEP_ECONOMICS_V2_CAPABILITY_PATH in checkpoint.input_sha256s
        )
    ):
        return ""
    if (
        _phased_deep_capability_path(checkpoint) is not None
        and not proof_boundary
    ):
        if (
            _phased_deep_capability_path(checkpoint)
            in (
                DEEP_ECONOMICS_CAPABILITY_PATH,
                DEEP_ECONOMICS_V14_CAPABILITY_PATH,
                DEEP_ECONOMICS_V13_CAPABILITY_PATH,
                DEEP_ECONOMICS_V12_CAPABILITY_PATH,
                DEEP_ECONOMICS_V11_CAPABILITY_PATH,
                DEEP_ECONOMICS_V10_CAPABILITY_PATH,
            )
        ):
            profile_name = _phased_deep_profile_name(checkpoint)
            return (
                f" The checkpoint-bound {profile_name} proof marker is valid. This first "
                "final-product continuation has a 15-minute source handoff "
                "boundary. Keep the same Make Goal. In one bounded first call, "
                "read STAGE.json, the exact early-proof source/finding, the "
                "current Make reference, and the CAD SKILL.md. Your next action "
                "must write the complete final product source by reusing the "
                "proof geometry and parameters. Before that edit, do not call "
                "update_plan or get_goal, search APIs, inspect tool source, read "
                "optional CAD references, invoke --help, or rediscover assembly "
                "helpers. Prefer direct build123d shapes and labeled Compound "
                "children. After source exists, run check_layout, generation, "
                "preflight, actual-state renders, the final independent hash-bound "
                "review, one integrated verifier, and the Make finalizer. The "
                "boundary preserves every byte for normal recovery; only "
                "agent-outcome.json completes this Goal."
            )
        return (
            " The checkpoint-bound phased-deep proof marker is already valid. Do not "
            "rewrite it, repeat early exploration, or restart the proof. "
            "Reuse the exact proof source and parameters, persist the "
            "smallest complete product baseline, finish print preflight and "
            "the final hash-bound blind review, make at most one focused "
            "repair, run the integrated verifier once, and invoke the Make "
            "finalizer. Only agent-outcome.json completes this Goal."
        )
    prompt = (
        "\n\nThis run uses the frozen deep-economics critical path. "
        "Your first Make deliverable must be the smallest exact causal "
        "or kinematic proof plus neutral held/signature blockout renders, "
        "saved under the declared CAD project at review/early-proof/. "
        "Create, run, inspect, and record that proof before authoring the "
        "complete part tree or detailing final geometry. Do not batch-write "
        "the whole product first. If the proof fails, simplify or repair "
        "the relationship immediately. Reuse the passing proof source in "
        "the final product and preserve the proof files in the product tree."
    )
    if (
        DEEP_ECONOMICS_CAPABILITY_PATH not in checkpoint.input_sha256s
        and DEEP_ECONOMICS_V14_CAPABILITY_PATH not in checkpoint.input_sha256s
        and DEEP_ECONOMICS_V13_CAPABILITY_PATH not in checkpoint.input_sha256s
        and DEEP_ECONOMICS_V12_CAPABILITY_PATH not in checkpoint.input_sha256s
        and DEEP_ECONOMICS_V11_CAPABILITY_PATH not in checkpoint.input_sha256s
        and DEEP_ECONOMICS_V10_CAPABILITY_PATH not in checkpoint.input_sha256s
        and DEEP_ECONOMICS_V9_CAPABILITY_PATH not in checkpoint.input_sha256s
        and DEEP_ECONOMICS_V8_CAPABILITY_PATH not in checkpoint.input_sha256s
        and DEEP_ECONOMICS_V7_CAPABILITY_PATH not in checkpoint.input_sha256s
        and DEEP_ECONOMICS_V6_CAPABILITY_PATH not in checkpoint.input_sha256s
        and DEEP_ECONOMICS_V5_CAPABILITY_PATH not in checkpoint.input_sha256s
        and DEEP_ECONOMICS_V4_CAPABILITY_PATH not in checkpoint.input_sha256s
    ):
        return prompt
    if (
        DEEP_ECONOMICS_CAPABILITY_PATH not in checkpoint.input_sha256s
        and DEEP_ECONOMICS_V14_CAPABILITY_PATH not in checkpoint.input_sha256s
        and DEEP_ECONOMICS_V13_CAPABILITY_PATH not in checkpoint.input_sha256s
        and DEEP_ECONOMICS_V12_CAPABILITY_PATH not in checkpoint.input_sha256s
        and DEEP_ECONOMICS_V11_CAPABILITY_PATH not in checkpoint.input_sha256s
        and DEEP_ECONOMICS_V10_CAPABILITY_PATH not in checkpoint.input_sha256s
        and DEEP_ECONOMICS_V9_CAPABILITY_PATH not in checkpoint.input_sha256s
        and DEEP_ECONOMICS_V8_CAPABILITY_PATH not in checkpoint.input_sha256s
    ):
        prompt += (
            " Before treating the held/signature blockout as passing, ask one "
            "independent native visual critic to inspect only those exact images "
            "without the Wish or concept. Record its unprompted object, form, "
            "control, and relationship read. Then reveal the Wish and concept, "
            "compare every positive and negative held-form requirement, and fail "
            "the proof on any generic, plaque-like, box-like, or exposed-mechanism "
            "reading. Repair and rerender the proof before expanding final parts."
        )
    if _phased_deep_capability_path(checkpoint) is None:
        return prompt
    if (
        _phased_deep_capability_path(checkpoint)
        == DEEP_ECONOMICS_V5_CAPABILITY_PATH
    ):
        return prompt + (
            " This v5 proof turn is action-only. After reading the mandatory "
            "root instructions and current-stage reference once, do not "
            "enumerate or reread skill trees, open optional CAD references, "
            "invoke --help, or delegate before a working proof source exists. "
            "The materialized CAD commands are exactly "
            ".agents/skills/cad/scripts/gen <source.step.py> --write, "
            ".agents/skills/cad/scripts/export <source.step> --stl, and "
            ".agents/skills/cad/scripts/render_product <source.stl> -o "
            "<cad-project>/review/early-proof/held.png --motion-sheet "
            "<cad-project>/review/early-proof/signature.png "
            "--motion-angles=-12,0,12. Replace bracketed paths from STAGE.json, "
            "write source first, then run only those commands. Once exact "
            "proof source, results, held/signature images, and the blind "
            "review are durable under review/early-proof/, write %s as "
            "canonical JSON containing exactly {\"checkpoint_sha256\":\"%s\","
            "\"kind\":\"autonomous-workshop.make-proof-ready\","
            "\"schema_version\":1} followed by one newline. The host uses "
            "that marker only to end this proof turn and resume the same "
            "Make Goal at high reasoning; it does not advance or waive the "
            "Make gate."
            % (_MAKE_PROOF_READY_NAME, checkpoint.checkpoint_sha256)
        )
    if (
        _phased_deep_capability_path(checkpoint)
        == DEEP_ECONOMICS_V6_CAPABILITY_PATH
    ):
        return prompt + (
            " This v6 proof turn is action-only. After reading the mandatory root "
            "instructions and current-stage reference once, do not enumerate or "
            "reread skill trees, open optional CAD references, invoke --help, or "
            "delegate before a working proof source exists. The materialized CAD "
            "source must define exactly one module-scope def gen_step() that "
            "returns the build123d shape. The materialized CAD commands are "
            "exactly \"$WORKSHOP_PYTHON\" .agents/skills/cad/scripts/gen "
            "<source.step.py> --write, \"$WORKSHOP_PYTHON\" "
            ".agents/skills/cad/scripts/export <source.step> --stl, and "
            "\"$WORKSHOP_PYTHON\" .agents/skills/cad/scripts/render_product "
            "<source.stl> -o "
            "<cad-project>/review/early-proof/held.png --motion-sheet "
            "<cad-project>/review/early-proof/signature.png "
            "--motion-angles=-12,0,12. Replace bracketed paths from STAGE.json, "
            "write source first, then run only those commands. Once exact proof "
            "source, results, held/signature images, "
            "and the blind review are durable under review/early-proof/, write "
            "%s as canonical JSON containing exactly {\"checkpoint_sha256\":\"%s\","
            "\"kind\":\"autonomous-workshop.make-proof-ready\","
            "\"schema_version\":1} followed by one newline. The host uses that "
            "marker only to "
            "end this proof turn and resume the same Make Goal at high reasoning; "
            "it does not advance or waive the Make gate."
            % (_MAKE_PROOF_READY_NAME, checkpoint.checkpoint_sha256)
        )
    if (
        _phased_deep_capability_path(checkpoint)
        == DEEP_ECONOMICS_V7_CAPABILITY_PATH
    ):
        return prompt + (
        " This v7 proof turn is action-only. Read the mandatory root, Workshop "
        "skill, and current Make reference once in separate bounded reads. The "
        "broad CAD skill is deliberately not applicable until the proof marker "
        "exists; do not open it, enumerate skill trees, read optional references, "
        "invoke --help, or delegate product creation before then. Define exactly "
        "one module-scope def gen_step() returning the build123d shape. Before "
        "running CAD, spawn one blind critic with no Wish or concept and tell it "
        "to wait for the exact held/signature paths, then inspect only those "
        "images. Run generate, export, and render together in one foreground "
        "tool call using the three exact \"$WORKSHOP_PYTHON\" commands below. "
        "Do not set up a cache: the host already binds XDG_CACHE_HOME to a private "
        "writable run directory. The commands are \"$WORKSHOP_PYTHON\" "
        ".agents/skills/cad/scripts/gen <source.step.py> --write, "
        "\"$WORKSHOP_PYTHON\" .agents/skills/cad/scripts/export <source.step> "
        "--stl, and \"$WORKSHOP_PYTHON\" "
        ".agents/skills/cad/scripts/render_product <source.stl> -o "
        "<cad-project>/review/early-proof/held.png --motion-sheet "
        "<cad-project>/review/early-proof/signature.png "
        "--motion-angles=-12,0,12. Replace bracketed paths from STAGE.json. "
        "After the critic returns its unprompted object, form, control, action, "
        "and relationship read, compare that read yourself against every Wish "
        "and concept requirement; do not spend a second child turn on reveal. "
        "Repair and rerun the one batch at most once. Once exact proof source, "
        "results, held/signature images, and the blind review are durable under "
        "review/early-proof/, write %s as canonical JSON containing exactly "
        "{\"checkpoint_sha256\":\"%s\","
        "\"kind\":\"autonomous-workshop.make-proof-ready\","
        "\"schema_version\":1} followed by one newline. The host uses that "
        "marker only to end this proof turn and resume the same Make Goal at "
        "high reasoning; it does not advance or waive the Make gate."
        % (_MAKE_PROOF_READY_NAME, checkpoint.checkpoint_sha256)
        )
    if (
        _phased_deep_capability_path(checkpoint) in (
            DEEP_ECONOMICS_V9_CAPABILITY_PATH,
            DEEP_ECONOMICS_V8_CAPABILITY_PATH,
        )
    ):
        profile_name = (
            "v9"
            if _phased_deep_capability_path(checkpoint)
            == DEEP_ECONOMICS_V9_CAPABILITY_PATH
            else "v8"
        )
        return prompt + (
        f" This {profile_name} proof turn has one 16-minute medium runway. The production v7 "
        "trace proved that separate reads consume the whole phase, so do not "
        "read stable instructions in separate tool calls and do not call get_goal. "
        "Create or continue the current Make Goal immediately, then use one "
        "bounded batch to inspect only the root instructions, Workshop skill, "
        "current Make reference, STAGE.json, and sealed concept fields needed "
        "for source. The broad CAD skill is deliberately not applicable until "
        "the proof marker exists. Do not enumerate skills, open optional "
        "references, invoke --help, inspect an empty product tree, create empty "
        "directories as a separate action, or spawn an early critic. Author the "
        "proof source and its parent directories together in the very next file "
        "edit. Define exactly one module-scope def gen_step() returning the "
        "build123d shape. Then run generate, export, and render together in one "
        "foreground tool call using the exact three \"$WORKSHOP_PYTHON\" commands: "
        ".agents/skills/cad/scripts/gen <source.step.py> --write; "
        ".agents/skills/cad/scripts/export <source.step> --stl; and "
        ".agents/skills/cad/scripts/render_product <source.stl> -o "
        "<cad-project>/review/early-proof/held.png --motion-sheet "
        "<cad-project>/review/early-proof/signature.png "
        "--motion-angles=-12,0,12. Replace bracketed paths from STAGE.json. "
        "The host already binds a private writable XDG_CACHE_HOME. Inspect the "
        "exact images yourself immediately; this early direction check is not "
        "the final independent blind-review gate. If the form is generic, flat, "
        "box-like, or the interaction is ambiguous, make at most one focused "
        "source repair and rerun the same batch. Once source, STEP, STL, held, "
        "signature, and a compact root proof finding are durable under "
        "review/early-proof/, write %s as canonical JSON containing exactly "
        "{\"checkpoint_sha256\":\"%s\","
        "\"kind\":\"autonomous-workshop.make-proof-ready\","
        "\"schema_version\":1} followed by one newline. The host uses that "
        "marker only to resume the same Make Goal at high reasoning; the final "
        "independent critic and every Make gate remain mandatory."
        % (_MAKE_PROOF_READY_NAME, checkpoint.checkpoint_sha256)
        )
    profile_name = _phased_deep_profile_name(checkpoint)
    return prompt + (
        f" This {profile_name} proof turn has one 16-minute medium runway. Create or continue "
        "the Make Goal immediately without get_goal, then batch the mandatory "
        "root, Workshop, Make, STAGE, and sealed-concept reads once. Do not open "
        "the broad CAD skill, optional references, --help, an empty tree, or an "
        "early critic. In the next file edit create review/early-proof/proof.py "
        "plus state-0.step.py, state-1.step.py, and state-2.step.py. The helper "
        "must build three materially different exact product states from shared "
        "parameters; every state entry defines one module-scope gen_step(). "
        "Generate all three states with --write in one foreground call. Then run "
        "render_product on state-0.step for held.png with --state-sheet "
        "signature.png and three --state-source arguments naming state-0.step, "
        "state-1.step, and state-2.step. STEP is the only geometry format the "
        "toolchain writes; render_product tessellates it in memory and there is "
        "no mesh export. A viewpoint-only motion sheet is not state "
        "evidence. Inspect the held image and every actual-state frame yourself. "
        "Fail or make one focused source repair if the object is generic, flat, "
        "box-like, exposed, or if the promised action/subjects/relationship are "
        "not unmistakably different across frames. Persist finding.json with the "
        "root read of each frame. Once proof.py, all three state sources, the "
        "three STEP outputs, held.png, signature.png, and finding.json are durable, write "
        "%s as canonical JSON containing exactly {\"checkpoint_sha256\":\"%s\","
        "\"kind\":\"autonomous-workshop.make-proof-ready\",\"schema_version\":1} "
        "followed by one newline. The marker only resumes the same Goal; the final "
        "independent critic and every Make gate remain mandatory."
        % (_MAKE_PROOF_READY_NAME, checkpoint.checkpoint_sha256)
    )


def _deep_make_recovery_prompt(
    checkpoint: AgentRunCheckpoint,
    *,
    proof_boundary: bool = True,
) -> str:
    """Return the versioned proof-review instruction for Make recovery."""

    if not (
        checkpoint.stage == "make"
        and checkpoint.effort in ("forge", "quest")
        and (
            DEEP_ECONOMICS_CAPABILITY_PATH in checkpoint.input_sha256s
            or DEEP_ECONOMICS_V14_CAPABILITY_PATH in checkpoint.input_sha256s
            or DEEP_ECONOMICS_V13_CAPABILITY_PATH in checkpoint.input_sha256s
            or DEEP_ECONOMICS_V12_CAPABILITY_PATH in checkpoint.input_sha256s
            or DEEP_ECONOMICS_V11_CAPABILITY_PATH in checkpoint.input_sha256s
            or DEEP_ECONOMICS_V10_CAPABILITY_PATH in checkpoint.input_sha256s
            or DEEP_ECONOMICS_V9_CAPABILITY_PATH in checkpoint.input_sha256s
            or DEEP_ECONOMICS_V8_CAPABILITY_PATH in checkpoint.input_sha256s
            or DEEP_ECONOMICS_V7_CAPABILITY_PATH in checkpoint.input_sha256s
            or DEEP_ECONOMICS_V6_CAPABILITY_PATH in checkpoint.input_sha256s
            or DEEP_ECONOMICS_V5_CAPABILITY_PATH in checkpoint.input_sha256s
            or DEEP_ECONOMICS_V4_CAPABILITY_PATH in checkpoint.input_sha256s
        )
    ):
        return ""
    if (
        _phased_deep_capability_path(checkpoint) is not None
        and not proof_boundary
    ):
        if (
            _phased_deep_capability_path(checkpoint)
            in (
                DEEP_ECONOMICS_CAPABILITY_PATH,
                DEEP_ECONOMICS_V14_CAPABILITY_PATH,
                DEEP_ECONOMICS_V13_CAPABILITY_PATH,
                DEEP_ECONOMICS_V12_CAPABILITY_PATH,
                DEEP_ECONOMICS_V11_CAPABILITY_PATH,
                DEEP_ECONOMICS_V10_CAPABILITY_PATH,
            )
        ):
            profile_name = _phased_deep_profile_name(checkpoint)
            targeted_repair = ""
            profile_path = _phased_deep_capability_path(checkpoint)
            if profile_path == DEEP_ECONOMICS_V13_CAPABILITY_PATH:
                targeted_repair = (
                    " If the current print-preflight failure is wall thickness, "
                    "read that report's complete region table and only the "
                    "CAD reference references/print-optimisation.md before one "
                    "source repair. Repair all named regions together; use "
                    "constant-wall construction for a shell instead of blind "
                    "scalar changes or repeated full-preflight probes."
                )
            elif profile_path == DEEP_ECONOMICS_CAPABILITY_PATH:
                # v14 routed nothing here: it had no wall to measure.  The print
                # gates read the B-rep directly now, so the report is back and
                # so is the route into it.
                targeted_repair = (
                    " If a print gate failed, read the complete region table in "
                    "that part's measure/thickness-<role>.md or "
                    "measure/overhang-<role>.md and only the CAD reference "
                    "references/print-optimisation.md before one source repair. "
                    "Repair all named regions together; use constant-wall "
                    "construction for a shell instead of blind scalar changes "
                    "or repeated full-gate probes."
                )
            return (
                f" The {profile_name} proof marker remains valid. Continue final-product "
                "recovery from the exact source and generated bytes already on "
                "disk. Do not rewrite the marker, restart proof, call update_plan, "
                "search APIs, inspect tool source, or read unrelated optional references. "
                "If the complete product source is not yet durable, write it in "
                "the next action from proof.py. Then repair only concrete "
                "preflight/render/review failures and invoke the Make finalizer."
                + targeted_repair
            )
        return (
            " The phased-deep proof marker remains valid, so this is final-product "
            "recovery. Do not rewrite the marker, reread optional references, "
            "or restart the proof. Reuse the durable proof and complete only "
            "the remaining baseline, preflight, final renders and review, "
            "single integrated verification, and Make finalizer work."
        )
    prompt = (
        " Before expanding the final part tree, complete the frozen "
        "early-proof blind review: one independent native critic sees "
        "only the exact held/signature blockout images first, records "
        "its unprompted read, then receives the Wish and concept and "
        "checks every positive and negative held-form constraint. A "
        "generic, box-like, plaque-like, or exposed-mechanism reading "
        "fails the proof and must be repaired now. After a passing "
        "proof, persist the smallest complete product source "
        "immediately and keep all later work on that one baseline."
    )
    if _phased_deep_capability_path(checkpoint) is None:
        return prompt
    if (
        _phased_deep_capability_path(checkpoint)
        in (
            DEEP_ECONOMICS_CAPABILITY_PATH,
            DEEP_ECONOMICS_V14_CAPABILITY_PATH,
            DEEP_ECONOMICS_V13_CAPABILITY_PATH,
            DEEP_ECONOMICS_V12_CAPABILITY_PATH,
        )
    ):
        return (
            f" This {_phased_deep_profile_name(checkpoint)} proof recovery is a "
            "sealing handoff, not a design turn. "
            "Do not call update_plan or get_goal, research, delegate, create "
            "measurement meshes, generate variants, or edit proof geometry "
            "before sealing. In one bounded first action inspect only whether "
            "proof.py, the three state sources/STEP/STL files, held.png, "
            "signature.png, and finding.json exist. If they all exist, your "
            "next action must write the exact checkpoint marker. If only "
            "finding.json is missing, write it from the current exact renders, "
            "then write the marker. If generated evidence is missing or stale, "
            "regenerate the current source without editing it, render, write "
            "the finding, then the marker. Only a concrete deterministic "
            "generation or renderer error permits one focused source repair."
        )
    if (
        _phased_deep_capability_path(checkpoint)
        in (
            DEEP_ECONOMICS_V11_CAPABILITY_PATH,
            DEEP_ECONOMICS_V10_CAPABILITY_PATH,
        )
    ):
        profile_name = (
            "v11" if _phased_deep_capability_path(checkpoint)
            == DEEP_ECONOMICS_V11_CAPABILITY_PATH else "v10"
        )
        return (
            f" This {profile_name} proof recovery reuses every durable byte. Do not call "
            "get_goal, reread stable instructions, inspect an empty tree, spawn "
            "an early critic, or open optional references. Complete proof.py and "
            "the three state entry sources in the next edit, generate/export all "
            "three states in one foreground call, and use render_product "
            "--state-sheet with the three state STL inputs. Inspect all real "
            "state frames, persist finding.json, and write the exact checkpoint "
            "marker from the initial instruction. A viewpoint-only sheet cannot "
            "complete this boundary."
        )
    if (
        _phased_deep_capability_path(checkpoint)
        == DEEP_ECONOMICS_V7_CAPABILITY_PATH
    ):
        return prompt + (
            " This v7 recovery stays on the proof fast path: do not load the "
            "broad CAD skill or optional references, configure a cache, or "
            "rediscover commands. Reuse any existing source and exact outputs. "
            "If the three CAD outputs are incomplete, run the supplied generate, "
            "export, and render commands together in one foreground tool call. "
            "Start the blind critic before that batch if it is not already "
            "running, then persist its unprompted read, perform the revealed "
            "comparison yourself, and write the exact marker."
        )
    phased_deep_path = _phased_deep_capability_path(checkpoint)
    if phased_deep_path in (
        DEEP_ECONOMICS_V9_CAPABILITY_PATH,
        DEEP_ECONOMICS_V8_CAPABILITY_PATH,
    ):
        profile_name = (
            "v9" if phased_deep_path == DEEP_ECONOMICS_V9_CAPABILITY_PATH else "v8"
        )
        return prompt + (
            f" This {profile_name} recovery stays on one proof runway. Do not call get_goal, "
            "reread stable instructions separately, inspect an empty tree, spawn "
            "an early critic, or create empty directories alone. Batch any still "
            "necessary bounded reads once, then make the next action an authored "
            "proof source with its parent directories. Run the supplied generate, "
            "export, and render commands together in one foreground call, inspect "
            "the images yourself, persist the compact root finding, and write the "
            "exact marker. Reuse every existing byte."
        )
    return prompt + (
        " This proof boundary still has no valid phased-deep ready marker. Do not "
        "survey tools, invoke --help, reread instructions, or delegate. "
        "Write and run the smallest proof source now. After the proof and "
        "blind review files exist, write %s with the exact checkpoint-bound "
        "canonical JSON specified in the initial Make instruction."
        % _MAKE_PROOF_READY_NAME
    )


def _deep_invent_recovery_prompt(checkpoint: AgentRunCheckpoint) -> str:
    """Return the frozen phased-deep decisive Invent recovery instruction."""

    if not (
        checkpoint.stage == "invent"
        and checkpoint.effort in ("forge", "quest")
        and _phased_deep_capability_path(checkpoint) is not None
    ):
        return ""
    if (
        _phased_deep_capability_path(checkpoint) in (
            DEEP_ECONOMICS_CAPABILITY_PATH,
            DEEP_ECONOMICS_V14_CAPABILITY_PATH,
            DEEP_ECONOMICS_V13_CAPABILITY_PATH,
            DEEP_ECONOMICS_V12_CAPABILITY_PATH,
            DEEP_ECONOMICS_V11_CAPABILITY_PATH,
        )
    ):
        profile_name = _phased_deep_profile_name(checkpoint)
        return (
            f" This {profile_name} Invent recovery is a source handoff, not a creative "
            "continuation. Do not call update_plan or get_goal, read or edit "
            "an existing source, wait for children, research, compare, review, "
            "or refine before finalization. Your first action must check only "
            "whether work/invent-source.json exists. If it exists, your next "
            "action must invoke the exact Invent finalizer on that file. Repair "
            "only a concrete deterministic finalizer error, then invoke it "
            "again. If the source does not exist, make the first file edit the "
            "smallest contract-complete source from the strongest decision "
            "already in context, and make the next action the exact finalizer. "
            "The ten-minute boundary is repair reserve; agent-outcome.json is "
            "the only stopping condition."
        )
    return (
        " Do not restart roster comparison, research, exploration, or "
        "subagent work. If the routed Invent source already exists, validate "
        "that one source and invoke the Invent finalizer immediately. If it "
        "does not exist, select the strongest current concept, write one "
        "compact complete source, and finalize it. Optional refinement is "
        "strictly lower priority than sealing the current viable concept."
    )


def _make_proof_ready_path(paths: NativeRunPaths) -> Path:
    return paths.workspace / _MAKE_PROOF_READY_NAME


def _v10_make_proof_artifact_bindings(
    paths: NativeRunPaths,
    checkpoint: AgentRunCheckpoint,
) -> Optional[list[dict[str, str]]]:
    """Return exact durable real-state proof bindings for a v10+ marker."""

    product = (
        paths.workspace
        / "artifacts"
        / "make"
        / ("r%04d" % checkpoint.round_index)
        / "product"
    )
    candidates = [product / "review" / "early-proof"]
    cad = product / "cad"
    try:
        cad_identity = cad.lstat()
    except FileNotFoundError:
        pass
    except OSError:
        return None
    else:
        if cad.is_symlink() or not stat.S_ISDIR(cad_identity.st_mode):
            return None
        # ``cad`` may itself be the self-contained CAD project.  Keep the
        # nested-project scan below for products that collect several CAD
        # projects under that directory.
        candidates.append(cad / "review" / "early-proof")
        try:
            projects = tuple(cad.iterdir())
        except OSError:
            return None
        for project in projects:
            try:
                identity = project.lstat()
            except OSError:
                return None
            if project.is_symlink():
                return None
            if stat.S_ISDIR(identity.st_mode):
                candidates.append(project / "review" / "early-proof")
    existing = []
    for candidate in candidates:
        if not candidate.exists() and not candidate.is_symlink():
            continue
        try:
            existing.append(
                _existing_real_directory(candidate, label="Make proof directory")
            )
        except StateConflict:
            return None
    if len(existing) != 1:
        return None
    proof = existing[0]
    required = _MAKE_PROOF_ARTIFACT_NAMES
    contents: dict[str, bytes] = {}
    mtimes: dict[str, int] = {}
    for name in required:
        path = proof / name
        try:
            before = path.lstat()
            if path.is_symlink() or not stat.S_ISREG(before.st_mode):
                return None
            if not 1 <= before.st_size <= 64 * 1024 * 1024:
                return None
            content = path.read_bytes()
            after = path.lstat()
        except OSError:
            return None
        if (
            (before.st_dev, before.st_ino, before.st_mtime_ns, before.st_size)
            != (after.st_dev, after.st_ino, after.st_mtime_ns, after.st_size)
            or len(content) != before.st_size
        ):
            return None
        contents[name] = content
        mtimes[name] = before.st_mtime_ns
    state_hashes = {
        _sha256(contents["state-%d.step" % index]) for index in range(3)
    }
    if len(state_hashes) != 3:
        return None
    if _phased_deep_capability_path(checkpoint) in (
        DEEP_ECONOMICS_CAPABILITY_PATH,
        DEEP_ECONOMICS_V14_CAPABILITY_PATH,
        DEEP_ECONOMICS_V13_CAPABILITY_PATH,
        DEEP_ECONOMICS_V12_CAPABILITY_PATH,
    ):
        source_time = max(
            mtimes["proof.py"],
            *(mtimes["state-%d.step.py" % index] for index in range(3)),
        )
        generated = tuple("state-%d.step" % index for index in range(3))
        if any(mtimes[name] < source_time for name in generated):
            return None
        if mtimes["held.png"] < mtimes["state-0.step"]:
            return None
        if mtimes["signature.png"] < max(
            mtimes["state-%d.step" % index] for index in range(3)
        ):
            return None
        if mtimes["finding.json"] < max(
            mtimes["held.png"], mtimes["signature.png"]
        ):
            return None
    return [
        {
            "path": (proof / name).relative_to(paths.workspace).as_posix(),
            "sha256": _sha256(contents[name]),
        }
        for name in required
    ]


def _make_proof_acceptance_path(
    paths: NativeRunPaths,
    checkpoint: AgentRunCheckpoint,
    *,
    create_parent: bool = False,
) -> Path:
    parent = paths.host_state / _MAKE_PROOF_ACCEPTANCES_DIRECTORY
    try:
        identity = parent.lstat()
    except FileNotFoundError:
        if not create_parent:
            return parent / (checkpoint.checkpoint_sha256 + ".json")
        try:
            parent.mkdir(mode=0o700)
            identity = parent.lstat()
        except OSError as exc:
            raise StateConflict("Make proof acceptance directory is unavailable") from exc
    except OSError as exc:
        raise StateConflict("Make proof acceptance directory is unavailable") from exc
    if (
        parent.is_symlink()
        or not stat.S_ISDIR(identity.st_mode)
        or stat.S_IMODE(identity.st_mode) != 0o700
    ):
        raise StateConflict("Make proof acceptance directory must be private")
    return parent / (checkpoint.checkpoint_sha256 + ".json")


def _make_proof_acceptance_identity(
    checkpoint: AgentRunCheckpoint,
    marker_sha256: str,
    proof_artifacts: Sequence[Mapping[str, str]],
) -> dict[str, Any]:
    capability_path = _phased_deep_capability_path(checkpoint)
    if capability_path is None:
        raise StateConflict("Make proof acceptance requires a phased-deep capability")
    capability_sha256 = checkpoint.input_sha256s.get(capability_path)
    if (
        not isinstance(capability_sha256, str)
        or re.fullmatch(r"[0-9a-f]{64}", capability_sha256) is None
    ):
        raise StateConflict("Make proof acceptance capability binding is invalid")
    return {
        "schema_version": 1,
        "kind": _MAKE_PROOF_ACCEPTANCE_KIND,
        "product_id": checkpoint.product_id,
        "stage": "make",
        "round": checkpoint.round_index,
        "checkpoint_sha256": checkpoint.checkpoint_sha256,
        "capability_path": capability_path,
        "capability_sha256": capability_sha256,
        "marker_sha256": marker_sha256,
        "proof_artifacts": [dict(item) for item in proof_artifacts],
    }


def _read_make_proof_acceptance(
    paths: NativeRunPaths,
    checkpoint: AgentRunCheckpoint,
) -> bool:
    path = _make_proof_acceptance_path(paths, checkpoint)
    if not path.exists() and not path.is_symlink():
        return False
    value = _read_stable_private_json(
        path,
        label="Make proof acceptance",
        maximum_bytes=16 * 1024,
    )
    marker_sha256 = value.get("marker_sha256")
    proof_artifacts = value.get("proof_artifacts")
    requires_artifacts = _phased_deep_capability_path(checkpoint) in (
        DEEP_ECONOMICS_CAPABILITY_PATH,
        DEEP_ECONOMICS_V14_CAPABILITY_PATH,
        DEEP_ECONOMICS_V13_CAPABILITY_PATH,
        DEEP_ECONOMICS_V12_CAPABILITY_PATH,
        DEEP_ECONOMICS_V11_CAPABILITY_PATH,
        DEEP_ECONOMICS_V10_CAPABILITY_PATH,
    )
    valid_artifacts = (
        isinstance(proof_artifacts, list)
        and len(proof_artifacts) == (
            len(_MAKE_PROOF_ARTIFACT_NAMES) if requires_artifacts else 0
        )
        and all(
            isinstance(item, Mapping)
            and set(item) == {"path", "sha256"}
            and isinstance(item.get("path"), str)
            and item["path"].startswith("artifacts/make/")
            and "/review/early-proof/" in item["path"]
            and isinstance(item.get("sha256"), str)
            and re.fullmatch(r"[0-9a-f]{64}", item["sha256"]) is not None
            for item in proof_artifacts
        )
        and (
            not requires_artifacts
            or tuple(item["path"].rsplit("/", 1)[-1] for item in proof_artifacts)
            == _MAKE_PROOF_ARTIFACT_NAMES
        )
        and (
            not requires_artifacts
            or len({item["path"].rsplit("/", 1)[0] for item in proof_artifacts})
            == 1
        )
    )
    if (
        not isinstance(marker_sha256, str)
        or re.fullmatch(r"[0-9a-f]{64}", marker_sha256) is None
        or not valid_artifacts
        or value
        != _make_proof_acceptance_identity(
            checkpoint, marker_sha256, proof_artifacts
        )
        or path.read_bytes() != _canonical_json_bytes(dict(value)) + b"\n"
    ):
        raise StateConflict("Make proof acceptance binding is invalid")
    return True


def _consume_make_proof_marker(path: Path) -> None:
    try:
        before = path.lstat()
    except FileNotFoundError:
        return
    except OSError as exc:
        raise StateConflict("Make proof turn marker cannot be inspected") from exc
    if path.is_symlink() or not stat.S_ISREG(before.st_mode):
        raise StateConflict("Make proof turn marker must be a regular file")
    try:
        path.unlink()
    except OSError as exc:
        raise StateConflict("Make proof turn marker cannot be consumed") from exc


def _make_proof_ready(
    paths: NativeRunPaths,
    checkpoint: AgentRunCheckpoint,
) -> bool:
    """Accept the untrusted marker once and use host-private state thereafter."""

    if not (
        checkpoint.stage == "make"
        and checkpoint.effort in ("forge", "quest")
        and _phased_deep_capability_path(checkpoint) is not None
    ):
        return False
    path = _make_proof_ready_path(paths)
    if _read_make_proof_acceptance(paths, checkpoint):
        # A crash may leave the marker beside a durable receipt, and an agent
        # may recreate it later. Neither event reopens the proof boundary.
        _consume_make_proof_marker(path)
        return True
    try:
        before = path.lstat()
    except FileNotFoundError:
        return False
    except OSError as exc:
        raise StateConflict("Make proof turn marker cannot be inspected") from exc
    if path.is_symlink() or not stat.S_ISREG(before.st_mode):
        raise StateConflict("Make proof turn marker must be a regular file")
    try:
        content = path.read_bytes()
        after = path.lstat()
    except OSError as exc:
        raise StateConflict("Make proof turn marker cannot be read") from exc
    stable = (
        1 <= len(content) <= 1_024
        and (before.st_dev, before.st_ino, before.st_mtime_ns, before.st_size)
        == (after.st_dev, after.st_ino, after.st_mtime_ns, after.st_size)
    )
    expected = {
        "schema_version": 1,
        "kind": "autonomous-workshop.make-proof-ready",
        "checkpoint_sha256": checkpoint.checkpoint_sha256,
    }
    valid = False
    if stable:
        try:
            marker = _strict_json_bytes(content, label="Make proof turn marker")
        except ContractError:
            marker = None
        valid = (
            marker == expected
            and content == _canonical_json_bytes(expected) + b"\n"
        )
    if (
        valid
        and _phased_deep_capability_path(checkpoint) in (
            DEEP_ECONOMICS_CAPABILITY_PATH,
            DEEP_ECONOMICS_V14_CAPABILITY_PATH,
            DEEP_ECONOMICS_V13_CAPABILITY_PATH,
            DEEP_ECONOMICS_V12_CAPABILITY_PATH,
            DEEP_ECONOMICS_V11_CAPABILITY_PATH,
            DEEP_ECONOMICS_V10_CAPABILITY_PATH,
        )
    ):
        proof_artifacts = _v10_make_proof_artifact_bindings(paths, checkpoint)
        valid = proof_artifacts is not None
    else:
        proof_artifacts = []
    if valid:
        receipt = _make_proof_acceptance_identity(
            checkpoint, _sha256(content), proof_artifacts
        )
        receipt_path = _make_proof_acceptance_path(
            paths, checkpoint, create_parent=True
        )
        _write_private_json(receipt_path, receipt, mode=0o600)
        _consume_make_proof_marker(path)
        return True
    try:
        path.unlink()
    except OSError as exc:
        raise StateConflict("invalid Make proof turn marker cannot be removed") from exc
    return False


def _v13_operator_resume_recovery(
    paths: NativeRunPaths,
    checkpoint: AgentRunCheckpoint,
    *,
    first_method: str,
) -> bool:
    """Skip a replayed final-source phase on explicit v13+ Make resume."""

    return (
        first_method == "resume"
        and checkpoint.stage == "make"
        and (
            DEEP_ECONOMICS_CAPABILITY_PATH in checkpoint.input_sha256s
            or DEEP_ECONOMICS_V14_CAPABILITY_PATH in checkpoint.input_sha256s
            or DEEP_ECONOMICS_V13_CAPABILITY_PATH in checkpoint.input_sha256s
        )
        and _make_proof_ready(paths, checkpoint)
    )


def _unfinished_return_stop_armed(budget: Optional[Any]) -> bool:
    """Whether an empty native return actually ends the current invocation.

    The continuation prompt tells the agent what its next empty return will
    cost, so it has to read the same condition the loop enforces. Token-budget runs and legacy clock
    and turn-budget runs keep their unbounded continuation, and the
    prompt must not promise them a stop that never arrives.
    """

    return budget is None


def _launcher_call(
    launcher: NativeSessionLauncher,
    method: str,
    *,
    checkpoint: AgentRunCheckpoint,
    paths: NativeRunPaths,
    unfinished_returns: int = 0,
    unfinished_stop_armed: bool = False,
    recoverable_continuation: bool = False,
    make_proof_boundary: bool = False,
    inventor_selection_boundary: bool = False,
    activity_observer: Optional[Callable[[str], None]] = None,
) -> Any:
    runtime = manager_spec(checkpoint.manager_id)
    prompt = selection_prompt() if inventor_selection_boundary else native_stage_prompt(checkpoint.stage)
    reasoning_override = _read_reasoning_override(paths, checkpoint)
    if "revision-source.zip" in checkpoint.input_sha256s:
        from workshop.workflow.revision import REVISION_GUIDANCE
        prompt += "\n\n" + REVISION_GUIDANCE
    budget = _load_lifetime_budget(paths, checkpoint)
    if isinstance(budget, ProductTokenBudget):
        prompt += (
            "\n\nHost budget authority: the entire product has one persistent "
            "input-plus-output token budget including children and all resumes. "
            "It supersedes aggregate time and turn-count budgets. No scheduled "
            "twenty-minute split or wall-clock execution watchdog applies. "
            "There is no native-turn, proposal-retry, or lifecycle-round spending cap. "
            "All gates remain mandatory. Limit: %d; observed usage: %d. "
            "Reuse existing work and repair concrete remaining checks."
            % (budget.limit, budget.to_dict()["used_tokens"])
        )
    if isinstance(budget, LifetimeTurnBudget):
        prompt += (
            "\n\nHost budget authority: this run uses a persistent native-turn "
            "allowance, superseding any older aggregate wall-time budget text. "
            "One turn is one native start/resume, not one tool call. The current "
            "launch is already charged. Exact accounting: "
            + json.dumps(budget.to_dict(), sort_keys=True)
            + ". Your frozen per-turn timeout still applies. Reuse existing "
            "work; all finalizers, engineering and publication gates remain required."
        )
    phased_make = (
        checkpoint.stage == "make"
        and checkpoint.effort in ("forge", "quest")
        and _phased_deep_capability_path(checkpoint) is not None
    )
    if (
        not unfinished_returns
        and not recoverable_continuation
    ) or phased_make:
        prompt += _deep_make_critical_path_prompt(
            checkpoint,
            proof_boundary=make_proof_boundary,
        )
    if unfinished_returns and not inventor_selection_boundary:
        prompt += (
            "\n\nYour previous native turn returned without "
            "agent-outcome.json. The active Goal is not complete. Continue "
            "the same Goal from the exact current files and STAGE.json, run "
            "the required stage finalizer, and return only after it writes "
            "agent-outcome.json."
        )
        if unfinished_stop_armed:
            # An empty return says nothing about why. Tell the agent how many
            # it has spent and what the next one costs, so a genuinely blocked
            # Goal seals a truthful need instead of retrying the same repair
            # until a token cap ends the invocation.
            prompt += (
                "\n\nThis is empty return %d of the %d this invocation allows "
                "on one stage subject."
                % (unfinished_returns, _MAX_CONSECUTIVE_UNFINISHED_NATIVE_TURNS)
            )
            if (
                unfinished_returns
                >= _MAX_CONSECUTIVE_UNFINISHED_NATIVE_TURNS - 1
            ):
                prompt += (
                    " Your next return without agent-outcome.json ends this "
                    "invocation with the session checkpointed. If the "
                    "finalizer's success contract is genuinely out of reach, "
                    "do not repeat the attempt that already failed: seal a "
                    "truthful need instead with "
                    '`"$WORKSHOP_PYTHON" '
                    ".agents/skills/autonomous-workshop/scripts/"
                    "stage_proposal.py --run-root . need --stage %s --status "
                    "waiting|failed --reason \"<one concrete line>\"`. Use "
                    "`waiting` when a named external condition blocks the "
                    "Goal and `failed` when the work itself cannot pass its "
                    "gate. A recorded need is a real outcome the host can act "
                    "on; another empty return is not." % checkpoint.stage
                )
    if recoverable_continuation and not inventor_selection_boundary:
        prompt += (
            "\n\nThe immediately previous native turn ended at the host's "
            "timeout or provider-transport recovery boundary, or this explicit "
            "operator resume found a v13 final-Make recovery checkpoint. Continue the "
            "same active Goal from the exact existing files and STAGE.json; "
            "do not restart broad exploration. Inspect and reuse completed "
            "work before launching anything new. Keep the root Manager on "
            "the critical path and do not make finalization depend on a "
            "child agent. Run only the remaining essential deterministic "
            "checks, repair concrete failures, invoke the current stage "
            "finalizer as soon as its contract is satisfied, and return "
            "after it writes agent-outcome.json."
        )
        prompt += _deep_make_recovery_prompt(
            checkpoint,
            proof_boundary=make_proof_boundary,
        )
        prompt += _deep_invent_recovery_prompt(checkpoint)
    if "MAKE-OPTIONS.json" in checkpoint.input_sha256s:
        prompt += (
            "\n\nHost motion policy: reread the immutable run-root MAKE-OPTIONS.json. "
            "The operator can reselect check_motion on any resume; a resume that does not name it keeps it. "
            "This choice supersedes older mandatory-motion instructions and any "
            "previous choice remembered in this session. When false, skip motion "
            "sweeps, motion-only manifest authoring, animation generation/reconstruction "
            "and independent motion review; report motion as unverified. Do not run "
            "those checks manually or repeat a motion blocker. When true, apply the "
            "motion and animation requirements. Other checks still apply."
        )
    if checkpoint.stage == "make" and _inspection_correction_adopted(paths, checkpoint):
        prompt += (
            "\n\nHost geometry inspection correction: use the materialized CAD tools "
            "described in .agents/skills/cad/references/inspection-and-validation.md. "
            "Preserve the existing product sources and review evidence; finish the "
            "remaining geometry checks. An interrupted inspection has no verdict. "
            "The tools resume completed exact measurements. An exhausted or cancelled "
            "inspection produces an UNVERIFIED final report; finalize that disclosed "
            "prototype with GEOMETRY-NOTES.md instead of retrying the same stalled "
            "check. Measured failures still require repair. Do not claim print readiness."
        )
    if checkpoint.stage in ("playtest", "release") and _inspection_correction_adopted(paths, checkpoint):
        prompt += (
            "\n\nGeometry disclosure policy: a Made product marked geometry-unverified "
            "is an accepted prototype, with no geometry or print-ready claim. Preserve "
            "its exact GEOMETRY-NOTES.md and limitations in the final package and "
            "explain them in the final document. Do not restart its timed-out checks "
            "solely to turn this accepted limitation into a PASS. Other Playtest, "
            "review and publication requirements still apply."
        )
    if reasoning_override is not None:
        prompt += (
            "\n\nHost reasoning authority: the operator explicitly selected %s "
            "reasoning effort for this and subsequent Manager and child work. "
            "This overrides older reasoning guidance; preserve the original "
            "%s selection as provenance in MANAGER.json. Continue the same session and Goal."
            % (reasoning_override["changes"][-1]["effort"],
               reasoning_override["binding"]["initial_effort"])
        )
    arguments = {
        "product_id": checkpoint.product_id,
        "wish_sha256": checkpoint.wish_sha256,
        "constitution_sha256": materialized_agent_instructions_sha256(checkpoint),
        "run_root": paths.workspace,
        "host_state_root": paths.host_state,
        "prompt": prompt,
        "activity_observer": activity_observer,
        "finalization_marker": (
            paths.workspace / INVENTOR_SELECTION_MARKER_NAME
            if inventor_selection_boundary
            else (
                _make_proof_ready_path(paths)
                if make_proof_boundary
                else paths.workspace / _AGENT_OUTCOME_NAME
            )
        ),
    }
    try:
        return getattr(launcher, method)(**arguments)
    except (CodexRecoverableInvocationError, NativeManagerRecoverableError) as exc:
        raise _RecoverableNativeTurn(
            "native %s session did not complete: %s" % (runtime.display_name, exc)
        ) from None
    except NativeManagerUsageLimitError as exc:
        raise _NativeUsageLimitStop(
            "native %s session did not complete: %s" % (runtime.display_name, exc)
        ) from None
    except (CodexInvocationError, NativeManagerInvocationError) as exc:
        raise WorkshopError(
            "native %s session did not complete: %s" % (runtime.display_name, exc)
        ) from None


def _validated_activity_observer(
    observer: Optional[Callable[[str], None]],
) -> Optional[Callable[[str], None]]:
    if observer is not None and not callable(observer):
        raise ContractError("native run activity observer must be callable")
    return observer


def _validated_timing_observer(
    observer: Optional[WishRunTimingObserver],
) -> Optional[WishRunTimingObserver]:
    if observer is not None and not callable(observer):
        raise ContractError("Wish run timing observer must be callable")
    return observer


def _combined_activity_observer(
    tracker: _NativeProgressTracker,
    observer: Optional[Callable[[str], None]],
) -> Callable[[str], None]:
    """Persist and optionally surface only host-selected activity classes.

    The native launcher normally isolates this callback on its bounded progress
    queue. Keep the fan-out independently failure-safe as well so a future
    adapter or deterministic fake cannot turn presentation telemetry into
    lifecycle authority.
    """

    def observe(activity: str) -> None:
        if activity not in SAFE_NATIVE_ACTIVITY_CLASSES:
            return
        tracker.observe(activity)
        if observer is None:
            return
        try:
            observer(activity)
        except Exception:
            return

    return observe


def _record_wish_run_timing(event: WishRunTimingEvent) -> None:
    """Best-effort persistence of one Wish run timing event to host state.

    Mirrors the token record's telemetry posture: this is presentation
    telemetry, never lifecycle or gate authority, so every failure here
    -- an unresolvable or unwritable host-state path included -- is
    swallowed rather than raised.
    """

    try:
        host_state = native_run_paths(event.product_id).host_state
        record_wish_run_timing_event(host_state, event)
    except Exception:
        pass
    # The shared timing ledger (ADR 0106) gets the same terminal events; it
    # only records, and never fails the run.
    try:
        from workshop.runtime import timing_ledger

        timing_ledger.record_workshop_event(
            product_id=event.product_id, stage=event.stage, operation=event.operation,
            state=event.state, observed_at=event.observed_at, elapsed_ms=event.elapsed_ms)
    except Exception:
        pass


def _combined_timing_observer(
    observer: Optional[WishRunTimingObserver],
) -> WishRunTimingObserver:
    """Record every bracketed timing event, alongside any live consumer.

    The live progress reporter remains the only user-visible consumer; the
    recorder is a second, independently failure-safe consumer of the same
    event stream, so a fault in either can never affect the other or the Run.
    """

    def observe(event: WishRunTimingEvent) -> None:
        if observer is not None:
            try:
                observer(event)
            except Exception:
                pass
        _record_wish_run_timing(event)

    return observe


def _host_evidence_sha256(value: Mapping[str, Any]) -> str:
    return _sha256(_canonical_json_bytes(dict(value)))


def _advance_validated_wish(run: AgentRun) -> AgentRunCheckpoint:
    checkpoint = run.snapshot()
    if checkpoint.stage != "wish" or checkpoint.status != "active":
        raise TransitionError("native Wish checkpoint is not ready for validation")
    source = run.run_root / "WISH.json"
    content = source.read_bytes()
    if _sha256(content) != checkpoint.wish_sha256:
        raise StateConflict("materialized Wish differs from the run binding")
    relative = "artifacts/wish/wish.json"
    target = run.run_root / relative
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        descriptor = os.open(
            str(target), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600
        )
    except OSError as exc:
        raise StateConflict("validated Wish artifact already exists") from exc
    try:
        written = 0
        while written < len(content):
            written += os.write(descriptor, content[written:])
        os.fsync(descriptor)
    finally:
        os.close(descriptor)
    artifact = AgentArtifact(relative, checkpoint.wish_sha256)
    outcome = AgentOutcome(
        stage="wish",
        status="ready",
        artifacts=(artifact,),
        proposed_transition=_checkpoint_next_stage(checkpoint, "wish"),
    )
    evidence = {
        "schema_version": 1,
        "kind": "autonomous-workshop.wish-gate-evidence",
        "checkpoint_sha256": checkpoint.checkpoint_sha256,
        "wish_sha256": checkpoint.wish_sha256,
        "canonical": True,
        "product_id_bound": True,
    }
    gate = DeterministicGateReceipt(
        stage="wish",
        gate_id="wish.contract-v1",
        passed=True,
        subject_sha256=checkpoint.wish_sha256,
        outcome_sha256=outcome.sha256,
        evidence_sha256=_host_evidence_sha256(evidence),
    )
    gates = run.host_state_root / "gates"
    gates.mkdir(mode=0o700, exist_ok=True)
    _write_private_json(gates / "0000-wish.json", evidence)
    return run.apply_outcome(outcome, gate=gate)


def _authorization_path(paths: NativeRunPaths) -> Path:
    return paths.host_state / _AUTHORIZATION_NAME


def _record_authorization(
    paths: NativeRunPaths,
    *,
    product_id: str,
    publish_requested: bool,
    create: bool,
    github_publish_requested: bool = False,
    local_release_only: bool = False,
    override_local_release_only: Optional[bool] = None,
) -> Mapping[str, Any]:
    """Record what external effects this exact run is allowed to perform.

    ``publish_requested`` and ``github_publish_requested`` are monotonic
    grants: once given they are never withdrawn by a later resume.
    ``local_release_only`` is the restriction ``--no-publish`` freezes when the
    run is created.  A resume can still neither add nor drop it, so the flag
    remains a property of the run rather than of one invocation, and no agent
    turn can reach it.

    ``override_local_release_only`` is the one exception and exists only for
    ``workshop publish``: the operator who asked to keep a toy local is also
    the only party allowed to change their mind about it later.  It is
    rejected at creation, where ``local_release_only`` is the input, and the
    publish path restores the restriction if publication does not complete.
    """

    path = _authorization_path(paths)
    current = False
    current_github = False
    current_local = False
    if path.exists() or path.is_symlink():
        try:
            identity = path.lstat()
            content = path.read_bytes()
        except OSError as exc:
            raise StateConflict("run authorization is unavailable") from exc
        if (
            path.is_symlink()
            or not stat.S_ISREG(identity.st_mode)
            or stat.S_IMODE(identity.st_mode) != 0o600
        ):
            raise StateConflict("run authorization must be a private regular file")
        value = _strict_json_bytes(content, label="run authorization")
        legacy_expected = {
            "schema_version",
            "kind",
            "product_id",
            "publish_requested",
        }
        github_expected = legacy_expected | {"github_publish_requested"}
        # Schema 3 briefly carried a history-disclosure flag (never merged);
        # files written then still read, the flag is ignored and not rewritten.
        withdrawn_expected = github_expected | {"history_disclosure_requested"}
        local_expected = github_expected | {"local_release_only"}
        expected_by_schema = {
            1: legacy_expected,
            2: github_expected,
            3: withdrawn_expected,
            4: local_expected,
        }
        schema = value.get("schema_version")
        if (
            schema not in expected_by_schema
            or set(value) != expected_by_schema[schema]
            or value["kind"] != _AUTHORIZATION_KIND
            or value["product_id"] != product_id
            or type(value["publish_requested"]) is not bool
            or (schema >= 2 and type(value["github_publish_requested"]) is not bool)
            or (schema == 4 and type(value["local_release_only"]) is not bool)
        ):
            raise StateConflict("run authorization is invalid")
        current = value["publish_requested"]
        current_github = value["github_publish_requested"] if schema >= 2 else False
        current_local = value["local_release_only"] if schema == 4 else False
    elif not create:
        raise StateConflict("run authorization is missing")
    if override_local_release_only is not None:
        if create:
            raise ContractError(
                "a new run states its restriction through local_release_only"
            )
        selected_local = bool(override_local_release_only)
    else:
        selected_local = bool(local_release_only) if create else current_local
    value = {
        "schema_version": 2 if not selected_local else 4,
        "kind": _AUTHORIZATION_KIND,
        "product_id": product_id,
        "publish_requested": bool(current or publish_requested),
        "github_publish_requested": bool(
            current_github or github_publish_requested
        ),
    }
    if selected_local:
        value["local_release_only"] = True
    if (
        create
        or value["publish_requested"] != current
        or value["github_publish_requested"] != current_github
        or selected_local != current_local
    ):
        _write_private_json(path, value)
    return value


def _github_publication_requested(run: AgentRun) -> bool:
    authorization = _record_authorization(
        NativeRunPaths(run.run_root, run.host_state_root),
        product_id=run.snapshot().product_id,
        publish_requested=False,
        github_publish_requested=False,
        create=False,
    )
    return authorization["github_publish_requested"] is True


def _local_release_only_at(paths: NativeRunPaths, product_id: str) -> bool:
    """Return the run's frozen ``--no-publish`` restriction.

    A run started before this option existed has no such key and publishes as
    it always did.
    """

    authorization = _record_authorization(
        paths,
        product_id=product_id,
        publish_requested=False,
        github_publish_requested=False,
        create=False,
    )
    return authorization.get("local_release_only") is True


def _local_release_only(run: AgentRun) -> bool:
    return _local_release_only_at(
        NativeRunPaths(run.run_root, run.host_state_root),
        run.snapshot().product_id,
    )


def _ready_contract_artifact(
    proposal: AgentOutcomeProposal,
    *,
    stage: str,
    transitions: Sequence[str],
    path: str,
) -> AgentArtifact:
    outcome = proposal.outcome
    if (
        outcome.stage != stage
        or outcome.status != "ready"
        or outcome.proposed_transition not in tuple(transitions)
        or outcome.needs
        or len(outcome.artifacts) != 1
        or outcome.artifacts[0].path != path
    ):
        raise ContractError("%s outcome is not the canonical stage proposal" % stage)
    return outcome.artifacts[0]


def _manifest_agent_artifacts(
    prefix: str, manifest: Any
) -> tuple[AgentArtifact, ...]:
    return tuple(
        AgentArtifact("%s/%s" % (prefix, entry.path), entry.sha256)
        for entry in manifest.entries
    )


def _evaluate_make_invent_revision_stage(
    proposal: AgentOutcomeProposal,
    *,
    run: AgentRun,
    checkpoint: AgentRunCheckpoint,
    subject_sha256: str,
    context: Mapping[str, Any],
) -> tuple[StageGateDecision, tuple[AgentArtifact, ...]]:
    """Verify exact contradiction evidence without judging its authored prose."""

    if context.get("make_invent_revision_allowed") is not True:
        raise StateConflict(
            "Make Invent revision is absent from this run's frozen protocol"
        )
    if (not _checkpoint_uses_token_budget(checkpoint)
            and checkpoint.round_index >= checkpoint.max_rounds):
        raise TransitionError("Invent-Make-Playtest round budget is exhausted")
    contract_path = (
        "artifacts/make/r%04d/invent-revision-request.json"
        % checkpoint.round_index
    )
    source_path = (
        "artifacts/make/r%04d/invent-revision-source.json"
        % checkpoint.round_index
    )
    outcome = proposal.outcome
    if (
        outcome.stage != "make"
        or outcome.status != "ready"
        or outcome.proposed_transition != "invent"
        or outcome.needs
        or tuple(item.path for item in outcome.artifacts)
        != (contract_path, source_path)
    ):
        raise ContractError(
            "Make Invent revision must contain its exact request and authored source"
        )
    artifact = outcome.artifacts[0]
    request = _read_contract(
        run.run_root,
        artifact,
        NativeMakeInventRevision,
        label="Make Invent-revision request",
    )
    request.assert_context(
        context["assignment"],
        context["invented"],
        expected_round=checkpoint.round_index,
    )
    # Stash the sealed request so the gate hook can bank its feedback as Make
    # lessons once the decision is persisted.
    context["make_revision_request"] = request  # type: ignore[index]
    canonical = request.validate_evidence_tree(run.run_root)
    additional = _manifest_agent_artifacts(
        request.evidence_root, request.evidence_manifest
    )
    evidence = StageGateEvidence(
        stage="make",
        gate_id="make.invent-revision-v1",
        validator_version="1.0.0",
        passed=False,
        checkpoint_sha256=checkpoint.checkpoint_sha256,
        subject_sha256=subject_sha256,
        outcome_sha256=proposal.outcome.sha256,
        artifact_path=artifact.path,
        artifact_sha256=artifact.sha256,
        checks={
            "revision_request_sha256": request.revision_request_sha256,
            "feedback_sha256": request.feedback_sha256,
            "feedback_count": len(request.feedback),
            "evidence_artifact_sha256": canonical.artifact_sha256,
            "evidence_tree_rehashed": True,
            "upstream_bindings_valid": True,
            "round_budget_available": True,
        },
    )
    return StageGateDecision(evidence=evidence, transition="invent"), additional


_MAKE_PRODUCTION_PARTS_RULE = (
    "When assembled.step.json (the cadgen assembly-package) lists two or more "
    "occurrences, name every occurrence <part>_<colour> for the filament it "
    "prints in (arm_black, leg_dark_brown, canopy_misty_blue), using a colour "
    "the shop stocks: the owner's catalogue colour the Design Contract names "
    "(%s; never a nearest Bambu substitute for one), or a Bambu stock colour "
    "(%s). Write one production solid per occurrence as "
    "parts/<occurrence-name>.step inside the product root, one solid each, and "
    "seal a surface colour on every leaf part (part.color = Color(r, g, b) with "
    "channels 0..1 taken directly from the sRGB hex the shop should show). The "
    "host rejects a multi-part Make without all three; the shop renders and "
    "colours each part from these files and colours, and whoever loads the "
    "printer reads the spool off the filename. STEP is the only geometry format "
    "the toolchain writes; a part is print-ready only behind a passing "
    "verify_project --print-gates run at the nozzle the print will use."
) % (", ".join(CATALOGUE_COLOUR_NAMES), ", ".join(BAMBU_COLOUR_NAMES))


def _validate_made_production_parts(made: NativeMade, run_root: Path) -> int:
    """Require a named, coloured, sealed production STEP per multi-part occurrence.

    Three rules bind a package of two or more occurrences: every occurrence is
    named ``<part>_<colour>`` for a filament the shop stocks, has its solid at
    ``parts/<name>.step``, and carries a sealed surface colour.  The name is
    checked first because one rename moves the occurrence, its ``parts/`` file
    and its colour together, so hearing about a missing file first would send
    the agent to write a file it has to rename anyway.

    The cadgen assembly-package is agent-authored metadata; a document that is
    not one, or is malformed, is left to the Factory adapter's visible
    single-mesh fallback.  Only a valid multi-part package binds the rules.
    """

    entries = {entry.path for entry in made.product_manifest.entries}
    if ASSEMBLY_PACKAGE_PATH not in entries:
        return 0
    path = run_root.joinpath(*made.product_root.split("/"), ASSEMBLY_PACKAGE_PATH)
    try:
        content = path.read_bytes()
        document = json.loads(content.decode("utf-8"))
    except (OSError, UnicodeError, ValueError):
        return 0
    if not is_assembly_package(document):
        return 0
    try:
        package = read_assembly_package(content)
    except ContractError:
        return 0
    unnamed = occurrences_missing_colour_names(package)
    if unnamed:
        raise _MakeProposalRejected(
            failure_code="make-part-colour-names-invalid",
            feedback="%s Not named for a stocked colour: %s."
            % (
                _MAKE_PROPOSAL_REJECTION_FEEDBACK["make-part-colour-names-invalid"],
                ", ".join(unnamed),
            ),
        )
    missing = missing_production_parts(package, entries)
    if missing:
        raise _MakeProposalRejected(
            failure_code="make-production-parts-missing",
            feedback="%s Missing: %s."
            % (
                _MAKE_PROPOSAL_REJECTION_FEEDBACK["make-production-parts-missing"],
                ", ".join(missing),
            ),
        )
    if package.is_multipart:
        uncoloured = _uncoloured_occurrences(made, run_root, package)
        if uncoloured:
            raise _MakeProposalRejected(
                failure_code="make-part-colours-missing",
                feedback="%s Uncoloured: %s."
                % (
                    _MAKE_PROPOSAL_REJECTION_FEEDBACK["make-part-colours-missing"],
                    ", ".join(uncoloured),
                ),
            )
    return package.occurrence_count if package.is_multipart else 0


def _uncoloured_occurrences(made: NativeMade, run_root: Path, package: Any) -> tuple[str, ...]:
    """Occurrences with no sealed colour in the STEP or the assembly-package."""

    colours: dict[str, str] = dict(package.part_colors())
    step_path = run_root.joinpath(*made.product_root.split("/"), "assembled.step")
    try:
        for name, value in read_step_part_colors(step_path.read_bytes()).items():
            colours.setdefault(name, value.hex)
    except (OSError, ValueError):
        pass
    return tuple(
        occurrence.name
        for occurrence in package.occurrences
        if occurrence.name not in colours
    )


def _verify_made_blocked_reports(
    run: AgentRun, checkpoint: AgentRunCheckpoint, made: NativeMade
) -> list[dict[str, Any]]:
    """Every Blocked Report of the Made CAD project, refusing an open one
    (issue #88) and, in a guarded run, a ledger deleted or rewritten after
    Workshop or its make_round guard read it (issue #181)."""

    product = run.run_root.joinpath(*PurePosixPath(made.product_root).parts)
    return verify_no_open_blocked_reports(
        product.joinpath(*PurePosixPath(made.cad_project_path).parts),
        wish_sha256=checkpoint.wish_sha256,
        product=product,
        read_log=(
            run.host_state_root / MAKE_ROUND_GUARD_DIRECTORY / LEDGER_READ_LOG_NAME
            if checkpoint.make_round_guard_sha256 is not None
            else None
        ),
    )


def _evaluate_make_stage(
    proposal: AgentOutcomeProposal,
    *,
    run: AgentRun,
    checkpoint: AgentRunCheckpoint,
    subject_sha256: str,
    context: Mapping[str, Any],
) -> tuple[StageGateDecision, tuple[AgentArtifact, ...]]:
    if proposal.outcome.proposed_transition == "invent":
        return _evaluate_make_invent_revision_stage(
            proposal,
            run=run,
            checkpoint=checkpoint,
            subject_sha256=subject_sha256,
            context=context,
        )
    contract_path = "artifacts/make/r%04d/made.json" % checkpoint.round_index
    seeded_batch_gate = None
    if frozen_seed_batch(run.run_root) is not None:
        # ADR 0098: the batch is the gate on a seeded Make proposal. A
        # failure is a ContractError, rejected through the existing path,
        # with a fresh failure packet for the next STAGE.json.
        seeded_batch_gate = seeded_batch_host.gate_proposal(
            run.run_root,
            run.host_state_root,
            checkpoint.checkpoint_sha256,
            checkpoint.round_index,
        )
    transition = context.get("make_transition")
    if transition not in ("playtest", "release"):
        raise StateConflict("Make transition is not bound to the run protocol")
    try:
        if context.get("routed_make_creative") is True:
            outcome = proposal.outcome
            assignment_path = context["assignment_contract_path"]
            invented_path = context["invented_contract_path"]
            if (
                outcome.stage != "make"
                or outcome.status != "ready"
                or outcome.proposed_transition != transition
                or outcome.needs
                or tuple(item.path for item in outcome.artifacts)
                != (contract_path, assignment_path, invented_path)
            ):
                raise ContractError(
                    "Spark Make outcome must contain exact Made, assignment, and Invented contracts"
                )
            artifact, assignment_artifact, invented_artifact = outcome.artifacts
            assignment = _read_contract(
                run.run_root,
                assignment_artifact,
                NativeMatchAssignment,
                label="Spark native Match assignment",
            )
            assignment.assert_context(
                wish_sha256=checkpoint.wish_sha256,
                roster=context["roster"],
            )
            if selection_enabled(checkpoint):
                selected = context.get("workshop_selected_assignment")
                if selected is None or assignment.assignment_sha256 != selected.assignment_sha256:
                    raise ContractError("Make must use Workshop's accepted inventor selection")
            invented = _read_contract(
                run.run_root,
                invented_artifact,
                NativeInvented,
                label="Spark native Invented contract",
            )
            invented.assert_context(assignment)
            # Spark seals its concept inside Make; expose it the way Forge
            # and Quest do so the Make lessons hooks can name the product's
            # mechanisms and post its page.
            context["assignment"] = assignment  # type: ignore[index]
            context["invented"] = invented  # type: ignore[index]
        else:
            artifact = _ready_contract_artifact(
                proposal,
                stage="make",
                transitions=(transition,),
                path=contract_path,
            )
            assignment = context["assignment"]
            invented = context["invented"]
        made = _read_contract(
            run.run_root, artifact, NativeMade, label="native Made contract"
        )
        made.assert_context(
            assignment, invented, expected_round=checkpoint.round_index
        )
        canonical = made.validate_product_tree(run.run_root)
        _verify_make_round_workers(
            run.run_root,
            run.host_state_root,
            checkpoint.make_round_guard_sha256,
            made,
            # Component-first Spark Make builds every Component in a round.
            require_every_component=checkpoint.effort == "spark",
            bind_reviewers=checkpoint.component_reviewer_binding,
        )
        cad_project = (
            run.run_root
            .joinpath(*PurePosixPath(made.product_root).parts)
            .joinpath(*PurePosixPath(made.cad_project_path).parts)
        )
        blocked_reports = _verify_made_blocked_reports(run, checkpoint, made)
        # ADR 0085: every in-run Contract Amendment replays against the
        # sealed contract and carries its independent review.
        sealed_contract, sealed_references = _sealed_contract_inputs(
            run.run_root, checkpoint.wish_sha256
        )
        contract_amendments = verify_contract_amendments(
            cad_project,
            contract=sealed_contract,
            wish_sha256=checkpoint.wish_sha256,
            references=sealed_references,
            guides=_sealed_guide_inputs(run.run_root, checkpoint.wish_sha256),
            blocked_reports=blocked_reports,
            # Issue #100: the owner's amendments, as the host recorded them.
            owner_amendments=_verified_owner_contract_amendments(run),
            reviewer_check=(
                contract_reviewer_check(run.host_state_root)
                if checkpoint.component_reviewer_binding
                and checkpoint.make_round_guard_sha256 is not None
                else None
            ),
        )
        # Spark consumes Make's accepted output, not another engineering
        # acceptance pass. Keep only exact-byte and upstream identity checks.
        product_checks = {}
        if checkpoint.effort != "spark":
            build_groups = validate_build_groups(
                invented.concept, run.run_root / Path(*made.product_root.split("/"))
            )
            production_parts = _validate_made_production_parts(made, run.run_root)
            product_checks = {
                "build_groups": build_groups["groups"],
                "build_parts": build_groups["parts"],
                "production_parts": production_parts,
            }
        likeness_acceptances = _made_likeness_acceptances(made.product)
        if likeness_acceptances:
            product_checks["likeness_acceptances"] = likeness_acceptances
        component_acceptances = _made_component_acceptances(made.product)
        if component_acceptances:
            product_checks["component_acceptances"] = component_acceptances
        interfaces = _made_interfaces(made.product)
        if interfaces:
            product_checks["interfaces"] = interfaces
        reference_conflicts = _made_reference_conflicts(made.product)
        if reference_conflicts:
            product_checks["reference_conflicts"] = reference_conflicts
        guides = _made_guides(
            made.product, sealed_contract, _frozen_check_motion(run.run_root)
        )
        if guides:
            product_checks["guides"] = guides
        # ADR 0091: the installed print section and art are the sealed ones,
        # and the sheets laid out; the host rebuilds no geometry for it.
        print_sheets = verify_made_print_sheets(
            run.run_root, made, sealed_contract,
            _sealed_print_art(run.run_root, checkpoint.wish_sha256),
        )
        if print_sheets:
            product_checks["print_sheets"] = print_sheets
        # ADR 0092: a schema 7 kit's installed tree is the sealed one and its
        # final tree gates passed; the host rebuilds no geometry for it.
        kit_tree = verify_made_tree(
            run.run_root, made, sealed_contract,
            _sealed_kit_catalogue(run.run_root, checkpoint.wish_sha256),
        )
        if kit_tree is not None:
            product_checks["kit_tree"] = [kit_tree]
        # ADR 0092 decision 9: Make wrote the kit's Manual for the sealed
        # tree; the host rebuilds no geometry for it (ADR 0061).
        kit_manual = verify_made_manual(
            run.run_root, made, sealed_contract,
            _sealed_kit_catalogue(run.run_root, checkpoint.wish_sha256),
            approved=_sealed_seed_kit_manual(run.run_root),
        )
        if kit_manual is not None:
            product_checks["kit_manual"] = [kit_manual]
        # ADR 0104 decision 4: the kit's print layout, every Sheet and loose
        # copy and no Bought Part, is the primary Factory weighs.
        kit_print = verify_made_print_layout(
            run.run_root, made, sealed_contract,
            _sealed_kit_catalogue(run.run_root, checkpoint.wish_sha256),
        )
        if kit_print is not None:
            product_checks["kit_print"] = [kit_print]
        # ADR 0095: a powered contract's circuit is the one Make's power
        # report describes, and final verification passed check_power on it.
        power = verify_made_power(run.run_root, made, sealed_contract)
        if power is not None:
            product_checks["power"] = [power]
        # ADR 0095 (2026-11-01): the sealed circuit's Bought Parts are in the
        # model, its pictures are the ones drawn, and the README carries the
        # contract's assembly text; the host rebuilds no geometry for it.
        bought = verify_made_bought(
            run.run_root, made, sealed_contract,
            _sealed_kit_catalogue(run.run_root, checkpoint.wish_sha256),
        )
        if bought is not None:
            product_checks["bought_model"] = [bought]
        # ADR 0096: a seeded Make against its Approved Proof, by the host's
        # own proof_diff of the sealed and delivered STEP bytes.
        seed_components = _sealed_seed_components(run.run_root)
        if seed_components is not None:
            product_checks["seed_deviations"] = verify_made_seed(
                cad_project, run.run_root, seed_components,
                review_basis=frozen_seed_review(run.run_root),
                assembly_renders=_sealed_seed_assembly_renders(run.run_root),
                contract_images=_sealed_seed_contract_images(run.run_root),
            )
        if seeded_batch_gate is not None:
            # ADR 0098: the Make record shows that the host ran the batch,
            # and whether a native turn proposed this Make at all.
            product_checks["seeded_batch"] = [seeded_batch_gate]
        if blocked_reports:
            product_checks["blocked_reports"] = blocked_reports
        if contract_amendments:
            product_checks["contract_amendments"] = contract_amendments
        additional = _manifest_agent_artifacts(
            made.product_root, made.product_manifest
        )
    except (ArtifactError, ContractError) as error:
        # This boundary covers only bytes and bindings authored by the Make
        # proposal. StateConflict is a separate hierarchy and the trusted CAD
        # verifier is deliberately invoked below, outside this recovery path.
        raise _make_rejection_for_error(error, run.run_root) from error
    try:
        cad_evidence = None
        if checkpoint.effort != "spark":
            verifier_sha256 = checkpoint.input_sha256s.get(NATIVE_CAD_VERIFIER_PATH)
            if not isinstance(verifier_sha256, str):
                raise StateConflict("native run lacks its trusted CAD verifier binding")
            cad_evidence = verify_native_made_cad(
                made,
                run_root=run.run_root,
                host_state_root=run.host_state_root,
                expected_verifier_sha256=verifier_sha256,
                require_print_ready=transition == "release",
                **({"timeout_seconds": None} if _checkpoint_uses_token_budget(checkpoint) else {}),
            )
    except NativeMadeTreeGateError as error:
        # A tool can materialize cache directories after the run-local
        # finalizer inventories the tree but before the host reopens it. Keep
        # the exactness gate fail-closed, quarantine the stale proposal, and
        # return bounded repair feedback to this same Make checkpoint.
        raise _make_rejection_for_error(error, run.run_root) from error
    # Host renders are enrichment of a Make that already passed: the sealed
    # bytes are rendered by the trusted host so Release and the shop can show
    # the exact product. A missing or failing renderer records "unavailable"
    # and changes nothing about the gate decision.
    host_renders = (
        None if checkpoint.effort == "spark"
        else render_made_product(run.run_root, run.host_state_root, made)
    )
    evidence = StageGateEvidence(
        stage="make",
        gate_id=(
            "make.output-handoff-v1"
            if checkpoint.effort == "spark"
            else "make.sealed-revision-v1"
        ),
        validator_version="1.0.0",
        passed=True,
        checkpoint_sha256=checkpoint.checkpoint_sha256,
        subject_sha256=subject_sha256,
        outcome_sha256=proposal.outcome.sha256,
        artifact_path=artifact.path,
        artifact_sha256=artifact.sha256,
        checks={
            "round": checkpoint.round_index,
            "made_sha256": made.made_sha256,
            "product_artifact_sha256": canonical.artifact_sha256,
            "product_tree_rehashed": True,
            **product_checks,
            "upstream_bindings_valid": True,
            **(_host_cad_omission_checks() if cad_evidence is None else {
                "cad_receipt_sha256": cad_evidence.receipt_sha256,
                "cad_verifier_sha256": cad_evidence.verifier_sha256,
                "cad_verifier_mode": cad_evidence.verifier_mode,
                "cad_verification_tier": cad_evidence.verification_tier,
                "cad_thickness_gate_required": cad_evidence.thickness_gate_required,
                "cad_print_ready_eligible": cad_evidence.print_ready_eligible,
                "cad_verification_passed": cad_evidence.passed,
            }),
            "host_renders_status": "not-run" if host_renders is None else host_renders.status,
        },
    )
    return StageGateDecision(evidence=evidence, transition=transition), additional


def _read_stable_private_json(
    path: Path, *, label: str, maximum_bytes: Optional[int]
) -> Mapping[str, Any]:
    """Read one exact private snapshot; usage ledgers may grow with descendants."""

    def identity(info):
        return (info.st_dev, info.st_ino, info.st_mode, info.st_mtime_ns, info.st_size)

    try:
        before = path.lstat()
        if (
            not stat.S_ISREG(before.st_mode)
            or stat.S_IMODE(before.st_mode) != 0o600
            or before.st_size < 1
            or (maximum_bytes is not None and before.st_size > maximum_bytes)
        ):
            raise StateConflict("%s is not a stable private file" % label)
        descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
        with os.fdopen(descriptor, "rb") as stream:
            if identity(os.fstat(stream.fileno())) != identity(before):
                raise StateConflict("%s is not a stable private file" % label)
            content = stream.read(before.st_size + 1)
            opened_after = os.fstat(stream.fileno())
        after = path.lstat()
    except OSError as exc:
        raise StateConflict("%s is unavailable" % label) from exc
    if (
        len(content) != before.st_size
        or identity(before) != identity(opened_after)
        or identity(before) != identity(after)
    ):
        raise StateConflict("%s is not a stable private file" % label)
    try:
        return _strict_json_bytes(content, label=label)
    except ContractError as exc:
        raise StateConflict("%s is invalid" % label) from exc


def _native_token_aggregate(
    paths: NativeRunPaths, checkpoint: AgentRunCheckpoint
) -> dict[str, dict[str, Any]]:
    path = paths.host_state / _NATIVE_TOKEN_USAGE_NAME
    if not path.exists() and not path.is_symlink():
        return {}
    value = _read_stable_private_json(
        path,
        label="native token usage",
        maximum_bytes=128 * 1024,
    )
    if (
        set(value)
        != {"schema_version", "kind", "product_id", "wish_sha256", "stages"}
        or value.get("schema_version") not in (1, 2, 3)
        or value.get("kind") != _NATIVE_TOKEN_USAGE_KIND
        or value.get("product_id") != checkpoint.product_id
        or value.get("wish_sha256") != checkpoint.wish_sha256
        or not isinstance(value.get("stages"), Mapping)
        or not set(value["stages"]).issubset(_NATIVE_TOKEN_STAGES)
    ):
        raise StateConflict("native token usage binding is invalid")
    stages: dict[str, Any] = {}
    for stage_name, stage in value["stages"].items():
        if not isinstance(stage, Mapping):
            raise StateConflict("native token stage aggregate is invalid")
        if value["schema_version"] == 1:
            if (
                set(stage) != {"turns", "measured_turns", "tokens"}
                or type(stage.get("turns")) is not int
                or type(stage.get("measured_turns")) is not int
                or not 0 <= stage["measured_turns"] <= stage["turns"] <= 100_000
                or type(stage.get("tokens")) is not int
                or not 0 <= stage["tokens"] <= 10**18
            ):
                raise StateConflict("native token stage aggregate is invalid")
            # Schema v1 collapsed input and output. Preserve its turn coverage,
            # but never guess how the historical total should be split.
            measured_turns = 0
            input_tokens = 0
            output_tokens = 0
            breakdown_turns = 0
            breakdown_input_tokens = 0
            cached_input_tokens = 0
            cache_write_input_tokens = 0
            breakdown_output_tokens = 0
            reasoning_output_tokens = 0
        elif value["schema_version"] == 2:
            if (
                set(stage)
                != {"turns", "measured_turns", "input_tokens", "output_tokens"}
                or type(stage.get("turns")) is not int
                or type(stage.get("measured_turns")) is not int
                or not 0 <= stage["measured_turns"] <= stage["turns"] <= 100_000
                or any(
                    type(stage.get(name)) is not int
                    or not 0 <= stage[name] <= 10**18
                    for name in ("input_tokens", "output_tokens")
                )
            ):
                raise StateConflict("native token stage aggregate is invalid")
            measured_turns = stage["measured_turns"]
            input_tokens = stage["input_tokens"]
            output_tokens = stage["output_tokens"]
            breakdown_turns = 0
            breakdown_input_tokens = 0
            cached_input_tokens = 0
            cache_write_input_tokens = 0
            breakdown_output_tokens = 0
            reasoning_output_tokens = 0
        else:
            if (
                set(stage)
                != {
                    "turns",
                    "measured_turns",
                    "breakdown_turns",
                    "input_tokens",
                    "breakdown_input_tokens",
                    "cached_input_tokens",
                    "cache_write_input_tokens",
                    "output_tokens",
                    "breakdown_output_tokens",
                    "reasoning_output_tokens",
                }
                or any(
                    type(stage.get(name)) is not int
                    for name in (
                        "turns",
                        "measured_turns",
                        "breakdown_turns",
                        "input_tokens",
                        "breakdown_input_tokens",
                        "cached_input_tokens",
                        "cache_write_input_tokens",
                        "output_tokens",
                        "breakdown_output_tokens",
                        "reasoning_output_tokens",
                    )
                )
                or not 0
                <= stage["breakdown_turns"]
                <= stage["measured_turns"]
                <= stage["turns"]
                <= 100_000
                or any(
                    not 0 <= stage[name] <= 10**18
                    for name in (
                        "input_tokens",
                        "breakdown_input_tokens",
                        "cached_input_tokens",
                        "cache_write_input_tokens",
                        "output_tokens",
                        "breakdown_output_tokens",
                        "reasoning_output_tokens",
                    )
                )
                or stage["breakdown_input_tokens"] > stage["input_tokens"]
                or stage["cached_input_tokens"]
                > stage["breakdown_input_tokens"]
                or stage["cache_write_input_tokens"]
                > stage["breakdown_input_tokens"]
                or stage["breakdown_output_tokens"] > stage["output_tokens"]
                or stage["reasoning_output_tokens"]
                > stage["breakdown_output_tokens"]
            ):
                raise StateConflict("native token stage aggregate is invalid")
            measured_turns = stage["measured_turns"]
            breakdown_turns = stage["breakdown_turns"]
            input_tokens = stage["input_tokens"]
            breakdown_input_tokens = stage["breakdown_input_tokens"]
            cached_input_tokens = stage["cached_input_tokens"]
            cache_write_input_tokens = stage["cache_write_input_tokens"]
            output_tokens = stage["output_tokens"]
            breakdown_output_tokens = stage["breakdown_output_tokens"]
            reasoning_output_tokens = stage["reasoning_output_tokens"]
        stages[stage_name] = {
            "turns": stage["turns"],
            "measured_turns": measured_turns,
            "breakdown_turns": breakdown_turns,
            "input_tokens": input_tokens,
            "breakdown_input_tokens": breakdown_input_tokens,
            "cached_input_tokens": cached_input_tokens,
            "cache_write_input_tokens": cache_write_input_tokens,
            "output_tokens": output_tokens,
            "breakdown_output_tokens": breakdown_output_tokens,
            "reasoning_output_tokens": reasoning_output_tokens,
        }
    return stages


def _native_session_token_usage(session: Any) -> dict[str, Any]:
    """Read the Manager-neutral per-turn usage fields off one launcher outcome."""

    return {name: getattr(session, name, None) for name in NATIVE_TOKEN_USAGE_FIELDS}


def _record_native_token_usage(
    paths: NativeRunPaths,
    checkpoint: AgentRunCheckpoint,
    usage: Any,
) -> None:
    """Add one turn to the small best-effort stage aggregate."""

    if checkpoint.stage not in _NATIVE_TOKEN_STAGES:
        return
    measured = None
    breakdown = None
    if (
        isinstance(usage, tuple)
        and len(usage) == 2
        and all(type(count) is int and 0 <= count <= 10**18 for count in usage)
    ):
        measured = usage
    elif isinstance(usage, Mapping):
        base = (usage.get("input_tokens"), usage.get("output_tokens"))
        if all(
            type(count) is int and 0 <= count <= 10**18 for count in base
        ):
            measured = base
            detail = (
                usage.get("cached_input_tokens"),
                usage.get("cache_write_input_tokens"),
                usage.get("reasoning_output_tokens"),
            )
            if (
                all(
                    type(count) is int and 0 <= count <= 10**18
                    for count in detail
                )
                and detail[0] <= base[0]
                and detail[1] <= base[0]
                and detail[2] <= base[1]
            ):
                breakdown = (base[0], detail[0], detail[1], base[1], detail[2])
    stages = _native_token_aggregate(paths, checkpoint)
    previous = stages.get(checkpoint.stage)
    stages[checkpoint.stage] = {
        "turns": 1 if previous is None else previous["turns"] + 1,
        "measured_turns": (
            (0 if previous is None else previous["measured_turns"])
            + (1 if measured is not None else 0)
        ),
        "breakdown_turns": (
            (0 if previous is None else previous["breakdown_turns"])
            + (1 if breakdown is not None else 0)
        ),
        "input_tokens": (0 if previous is None else previous["input_tokens"])
        + (0 if measured is None else measured[0]),
        "breakdown_input_tokens": (
            0 if previous is None else previous["breakdown_input_tokens"]
        )
        + (0 if breakdown is None else breakdown[0]),
        "cached_input_tokens": (
            0 if previous is None else previous["cached_input_tokens"]
        )
        + (0 if breakdown is None else breakdown[1]),
        "cache_write_input_tokens": (
            0 if previous is None else previous["cache_write_input_tokens"]
        )
        + (0 if breakdown is None else breakdown[2]),
        "output_tokens": (0 if previous is None else previous["output_tokens"])
        + (0 if measured is None else measured[1]),
        "breakdown_output_tokens": (
            0 if previous is None else previous["breakdown_output_tokens"]
        )
        + (0 if breakdown is None else breakdown[3]),
        "reasoning_output_tokens": (
            0 if previous is None else previous["reasoning_output_tokens"]
        )
        + (0 if breakdown is None else breakdown[4]),
    }
    _write_private_json(
        paths.host_state / _NATIVE_TOKEN_USAGE_NAME,
        {
            "schema_version": 3,
            "kind": _NATIVE_TOKEN_USAGE_KIND,
            "product_id": checkpoint.product_id,
            "wish_sha256": checkpoint.wish_sha256,
            "stages": stages,
        },
    )


def _unavailable_native_token_summary() -> dict[str, Any]:
    return {
        "schema_version": 3,
        "kind": _NATIVE_TOKEN_SUMMARY_KIND,
        "status": "unavailable",
        "reason": "Native token usage was not reported for this run.",
    }


def _native_token_summary(
    paths: NativeRunPaths, checkpoint: AgentRunCheckpoint
) -> dict[str, Any]:
    try:
        observed_stages = _native_token_aggregate(paths, checkpoint)
    except (OSError, WorkshopError):
        return _unavailable_native_token_summary()
    if not observed_stages:
        return _unavailable_native_token_summary()

    input_tokens = 0
    output_tokens = 0
    breakdown_input_tokens = 0
    cached_input_tokens = 0
    cache_write_input_tokens = 0
    breakdown_output_tokens = 0
    reasoning_output_tokens = 0
    recorded_turns = 0
    measured_turns = 0
    breakdown_turns = 0
    stages: dict[str, Any] = {}
    for stage_name in _NATIVE_TOKEN_STAGES:
        observed = observed_stages.get(stage_name)
        turns = 0 if observed is None else observed["turns"]
        measured = 0 if observed is None else observed["measured_turns"]
        stage_breakdown_turns = (
            0 if observed is None else observed["breakdown_turns"]
        )
        stage_input_tokens = 0 if observed is None else observed["input_tokens"]
        stage_output_tokens = 0 if observed is None else observed["output_tokens"]
        stage_breakdown_input = (
            0 if observed is None else observed["breakdown_input_tokens"]
        )
        stage_cached_input = (
            0 if observed is None else observed["cached_input_tokens"]
        )
        stage_cache_write_input = (
            0 if observed is None else observed["cache_write_input_tokens"]
        )
        stage_breakdown_output = (
            0 if observed is None else observed["breakdown_output_tokens"]
        )
        stage_reasoning_output = (
            0 if observed is None else observed["reasoning_output_tokens"]
        )
        recorded_turns += turns
        measured_turns += measured
        breakdown_turns += stage_breakdown_turns
        input_tokens += stage_input_tokens
        output_tokens += stage_output_tokens
        breakdown_input_tokens += stage_breakdown_input
        cached_input_tokens += stage_cached_input
        cache_write_input_tokens += stage_cache_write_input
        breakdown_output_tokens += stage_breakdown_output
        reasoning_output_tokens += stage_reasoning_output
        status = "pending"
        if checkpoint.effort is not None and stage_name == "match":
            status = "folded"
        elif checkpoint.effort == "spark" and stage_name == "invent":
            status = "skipped"
        elif checkpoint.effort in ("spark", "forge") and stage_name == "playtest":
            status = "not-run"
        elif turns:
            status = "measured" if measured == turns else "partial"
        stages[stage_name] = {
            "status": status,
            "turns": turns,
            "measured_turns": measured,
            "unmeasured_turns": turns - measured,
            "input_tokens": stage_input_tokens,
            "output_tokens": stage_output_tokens,
            "economics": {
                "status": (
                    status
                    if turns == 0
                    else (
                        "unavailable"
                        if stage_breakdown_turns == 0
                        else (
                            "measured"
                            if stage_breakdown_turns == turns
                            else "partial"
                        )
                    )
                ),
                "turns": {
                    "total": turns,
                    "measured": stage_breakdown_turns,
                    "unmeasured": turns - stage_breakdown_turns,
                },
                "input_tokens": stage_breakdown_input,
                "cached_input_tokens": stage_cached_input,
                "uncached_input_tokens": (
                    stage_breakdown_input - stage_cached_input
                ),
                "cache_write_input_tokens": stage_cache_write_input,
                "output_tokens": stage_breakdown_output,
                "reasoning_output_tokens": stage_reasoning_output,
                "non_reasoning_output_tokens": (
                    stage_breakdown_output - stage_reasoning_output
                ),
            },
        }
    try:
        durable_turns = native_progress_turn_floor(
            paths.host_state / NATIVE_PROGRESS_FILENAME
        )
    except (OSError, WorkshopError):
        durable_turns = recorded_turns
    missing_turns = max(0, durable_turns - recorded_turns)
    unmeasured_turns = recorded_turns - measured_turns + missing_turns
    economics_total_turns = recorded_turns + missing_turns
    economics_unmeasured_turns = economics_total_turns - breakdown_turns
    return {
        "schema_version": 3,
        "kind": _NATIVE_TOKEN_SUMMARY_KIND,
        "status": (
            "unavailable"
            if measured_turns == 0
            else ("partial" if unmeasured_turns else "measured")
        ),
        "turns": {
            "total": recorded_turns + missing_turns,
            "measured": measured_turns,
            "unmeasured": unmeasured_turns,
        },
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "economics": {
            "status": (
                "unavailable"
                if breakdown_turns == 0
                else (
                    "partial" if economics_unmeasured_turns else "measured"
                )
            ),
            "turns": {
                "total": economics_total_turns,
                "measured": breakdown_turns,
                "unmeasured": economics_unmeasured_turns,
            },
            "input_tokens": breakdown_input_tokens,
            "cached_input_tokens": cached_input_tokens,
            "uncached_input_tokens": breakdown_input_tokens
            - cached_input_tokens,
            "cache_write_input_tokens": cache_write_input_tokens,
            "output_tokens": breakdown_output_tokens,
            "reasoning_output_tokens": reasoning_output_tokens,
            "non_reasoning_output_tokens": breakdown_output_tokens
            - reasoning_output_tokens,
        },
        "stages": stages,
    }


def _evaluate_playtest_stage(
    proposal: AgentOutcomeProposal,
    *,
    run: AgentRun,
    checkpoint: AgentRunCheckpoint,
    subject_sha256: str,
    context: Mapping[str, Any],
) -> tuple[StageGateDecision, tuple[AgentArtifact, ...]]:
    contract_path = (
        "artifacts/playtest/r%04d/playtested.json" % checkpoint.round_index
    )
    artifact = _ready_contract_artifact(
        proposal,
        stage="playtest",
        transitions=("release", "make", "invent"),
        path=contract_path,
    )
    playtested = _read_contract(
        run.run_root,
        artifact,
        NativePlaytested,
        label="native Playtested contract",
    )
    made = context["made"]
    blueprint = context["blueprint"]
    playtested.assert_context(made, blueprint)
    canonical = playtested.validate_evidence_tree(run.run_root, made)
    if checkpoint.effort is not None:
        inventory = {
            entry.path: entry.sha256
            for entry in playtested.evidence_manifest.entries
        }
        for check in playtested.checks:
            relative = "%s/configs/%s.json" % (
                playtested.evidence_root,
                check.check_id,
            )
            config, content = read_bounded_json_artifact(
                run.run_root,
                relative,
                label="routed Playtest %s config" % check.check_id,
            )
            expected_digest = inventory.get("configs/%s.json" % check.check_id)
            binding_keys = tuple(
                key
                for key in ("artifact_sha256", "product_artifact_sha256")
                if key in config
            )
            artifact_bindings = {
                config[key] for key in binding_keys if isinstance(config[key], str)
            }
            if (
                expected_digest != check.config_sha256
                or _sha256(content) != expected_digest
                or config.get("schema_version") != 1
                or config.get("check_id") != check.check_id
                or (
                    "seed" in config
                    and type(config["seed"]) is not int
                )
                or len(artifact_bindings) != len(binding_keys)
                or artifact_bindings
                != {made.product_manifest.artifact_sha256}
            ):
                raise ContractError(
                    "routed Playtest config is not bound to the current Made revision: %s"
                    % check.check_id
                )
    verifier_sha256 = checkpoint.input_sha256s.get(NATIVE_CAD_VERIFIER_PATH)
    if not isinstance(verifier_sha256, str):
        raise StateConflict("native run lacks its trusted CAD verifier binding")
    cad_evidence = verify_native_made_cad(
        made,
        run_root=run.run_root,
        host_state_root=run.host_state_root,
        expected_verifier_sha256=verifier_sha256,
        evidence_stage="playtest",
        require_print_ready=playtested.verdict == "pass",
        **({"timeout_seconds": None} if _checkpoint_uses_token_budget(checkpoint) else {}),
    )
    vault = context.get("design_vault")
    leads = (
        vault.leads_for_concept(context["invented"].concept) if vault is not None else []
    )
    answered = playtested.assert_vault_leads_answered(leads)
    mechanisms = (
        sorted(
            node
            for node in vault.resolve_concept_mechanisms(context["invented"].concept).values()
            if node is not None
        )
        if vault is not None
        else []
    )
    context["sealed_playtest"] = {
        "playtested": playtested,
        "leads": leads,
        "mechanisms": mechanisms,
        "concept": context["invented"].concept,
        "verdict": playtested.verdict,
        "scores": None,
    }
    scores: dict[str, Any] = {"score_reads": None, "score_median": None, "score_spread": None}
    if vault is not None:
        summary = playtested.assert_scored(
            blueprint.score_dimensions(),
            floor=blueprint.score_floor(),
            minimum_reads=blueprint.score_minimum_reads(),
        )
        scores = {
            "score_reads": summary["reads"],
            "score_median": summary["median"],
            "score_spread": summary["spread"],
        }
        context["sealed_playtest"]["scores"] = summary["median"]
    passed = playtested.verdict == "pass"
    transition = playtested.proposed_transition
    if proposal.outcome.proposed_transition != transition:
        raise ContractError("Playtest transition differs from its evidence verdict")
    additional = _manifest_agent_artifacts(
        playtested.evidence_root, playtested.evidence_manifest
    )
    evidence = StageGateEvidence(
        stage="playtest",
        gate_id="playtest.release-v1",
        validator_version="1.0.0",
        passed=passed,
        checkpoint_sha256=checkpoint.checkpoint_sha256,
        subject_sha256=subject_sha256,
        outcome_sha256=proposal.outcome.sha256,
        artifact_path=artifact.path,
        artifact_sha256=artifact.sha256,
        checks={
            "playtested_sha256": playtested.playtested_sha256,
            "product_artifact_sha256": made.product_manifest.artifact_sha256,
            "evidence_artifact_sha256": canonical.evidence.evidence_artifact_sha256,
            "required_playtest_checks_covered": True,
            "routed_config_made_bindings": checkpoint.effort is not None,
            "cad_receipt_sha256": cad_evidence.receipt_sha256,
            "cad_verifier_mode": cad_evidence.verifier_mode,
            "cad_verification_tier": cad_evidence.verification_tier,
            "cad_thickness_gate_required": cad_evidence.thickness_gate_required,
            "cad_print_ready_eligible": cad_evidence.print_ready_eligible,
            "cad_legacy_full_tier_compatibility": (
                getattr(cad_evidence, "legacy_full_tier_compatibility", False)
            ),
            "cad_verification_passed": cad_evidence.passed,
            "verdict": playtested.verdict,
            "round": checkpoint.round_index,
            "failing_checks": sum(1 for check in playtested.checks if not check.passed),
            "actionable_feedback": sum(
                1 for item in playtested.feedback if item.severity in ("improve", "block")
            ),
            "vault_leads_answered": answered["answered"],
            "vault_leads_confirmed": answered["confirmed"],
            "vault_leads": [
                {"id": lead["id"], "kind": lead["kind"], "nodes": list(lead["nodes"])}
                for lead in leads
            ],
            "mechanisms": mechanisms,
            **scores,
        },
    )
    return StageGateDecision(evidence=evidence, transition=transition), additional


def _factory_credentials(inventor_id: Optional[str] = None) -> Any:
    """Resolve the publishing account this Inventor releases as."""

    credential_environment = factory_service_credential_environment(
        factory_credential_environment(inventor_id=inventor_id)
    )
    return factory_credentials_from_environment(credential_environment)


def _release_effect_path(run: AgentRun) -> Path:
    return run.host_state_root / "release-effect.json"


def _release_effect_wait_path(run: AgentRun) -> Path:
    return run.host_state_root / _RELEASE_EFFECT_WAIT_NAME


def _read_release_effect_wait(
    run: AgentRun, checkpoint: AgentRunCheckpoint
) -> Optional[Mapping[str, Any]]:
    """Read one required-publication wait bound to the current checkpoint."""

    path = _release_effect_wait_path(run)
    if not path.exists() and not path.is_symlink():
        return None
    try:
        identity = path.lstat()
        content = path.read_bytes()
    except OSError as exc:
        raise StateConflict("Release effect wait is unavailable") from exc
    if (
        path.is_symlink()
        or not stat.S_ISREG(identity.st_mode)
        or stat.S_IMODE(identity.st_mode) != 0o600
    ):
        raise StateConflict("Release effect wait must be a private file")
    try:
        value = _strict_json_bytes(content, label="Release effect wait")
    except ContractError as exc:
        raise StateConflict("Release effect wait is invalid") from exc
    legacy_expected = {
        "schema_version",
        "kind",
        "product_id",
        "stage",
        "waiting_checkpoint_sha256",
        "proposal_checkpoint_sha256",
        "proposal_subject_sha256",
        "proposal_outcome_sha256",
        "inventor_id",
        "need",
    }
    current_expected = legacy_expected | {"outcome"}
    hash_fields = (
        "waiting_checkpoint_sha256",
        "proposal_checkpoint_sha256",
        "proposal_subject_sha256",
        "proposal_outcome_sha256",
    )
    if (
        set(value) not in (legacy_expected, current_expected)
        or value["schema_version"] not in (1, 2)
        or (value["schema_version"] == 1 and set(value) != legacy_expected)
        or (value["schema_version"] == 2 and set(value) != current_expected)
        or value["kind"] != "autonomous-workshop.release-effect-wait"
        or value["product_id"] != checkpoint.product_id
        or value["stage"] != "release"
        or checkpoint.stage != "release"
        or checkpoint.status != "waiting"
        or value["waiting_checkpoint_sha256"] != checkpoint.checkpoint_sha256
        or not isinstance(value["inventor_id"], str)
        or re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", value["inventor_id"])
        is None
        or value["need"] not in (
            _FACTORY_CREDENTIALS_NEED,
            _FACTORY_PUBLICATION_NEED,
        )
        or any(
            not isinstance(value[name], str)
            or re.fullmatch(r"[0-9a-f]{64}", value[name]) is None
            for name in hash_fields
        )
    ):
        raise StateConflict("Release effect wait belongs to different state")
    if value["schema_version"] == 2:
        try:
            pending = AgentOutcome.from_mapping(value["outcome"])
        except ContractError as exc:
            raise StateConflict("Release effect wait outcome is invalid") from exc
        if (
            pending.stage != "release"
            or pending.status != "ready"
            or pending.sha256 != value["proposal_outcome_sha256"]
        ):
            raise StateConflict("Release effect wait outcome is not exact")
    return value


def _write_release_effect_wait(
    run: AgentRun,
    checkpoint: AgentRunCheckpoint,
    *,
    proposal: AgentOutcomeProposal,
    inventor_id: str,
    need: str,
) -> None:
    """Bind a resumable Release wait to the exact unaccepted proposal."""

    if (
        checkpoint.stage != "release"
        or checkpoint.status != "waiting"
        or need not in (_FACTORY_CREDENTIALS_NEED, _FACTORY_PUBLICATION_NEED)
    ):
        raise TransitionError("Release effect wait requires a waiting Release")
    _write_private_json(
        _release_effect_wait_path(run),
        {
            "schema_version": 2,
            "kind": "autonomous-workshop.release-effect-wait",
            "product_id": checkpoint.product_id,
            "stage": "release",
            "waiting_checkpoint_sha256": checkpoint.checkpoint_sha256,
            "proposal_checkpoint_sha256": proposal.checkpoint_sha256,
            "proposal_subject_sha256": proposal.subject_sha256,
            "proposal_outcome_sha256": proposal.outcome.sha256,
            "outcome": proposal.outcome.to_dict(),
            "inventor_id": inventor_id,
            "need": need,
        },
    )


def _remove_release_effect_wait(run: AgentRun) -> None:
    path = _release_effect_wait_path(run)
    if not path.exists() and not path.is_symlink():
        return
    try:
        identity = path.lstat()
    except OSError as exc:
        raise StateConflict("Release effect wait is unavailable") from exc
    if path.is_symlink() or not stat.S_ISREG(identity.st_mode):
        raise StateConflict("Release effect wait must be a regular file")
    try:
        path.unlink()
    except OSError as exc:
        raise StateConflict("Release effect wait could not be removed") from exc


def _read_release_effect(run: AgentRun, release: NativeRelease) -> Optional[Receipt]:
    path = _release_effect_path(run)
    if not path.exists() and not path.is_symlink():
        return None
    try:
        identity = path.lstat()
        content = path.read_bytes()
    except OSError as exc:
        raise StateConflict("Release effect checkpoint is unavailable") from exc
    if (
        path.is_symlink()
        or not stat.S_ISREG(identity.st_mode)
        or stat.S_IMODE(identity.st_mode) != 0o600
    ):
        raise StateConflict("Release effect checkpoint must be a private file")
    value = _strict_json_bytes(content, label="Release effect checkpoint")
    if release.schema_version == 4:
        try:
            receipt = Receipt.from_dict(value["receipt"])
        except (KeyError, TypeError, ValueError, ContractError) as exc:
            raise StateConflict("Make-output effect receipt is invalid") from exc
        if value != _make_output_effect_record(run, release, receipt):
            raise StateConflict("Make-output effect checkpoint belongs to different bytes")
        return receipt
    common = {
        "schema_version",
        "kind",
        "product_id",
        "native_release_sha256",
        "product_artifact_sha256",
        "package_artifact_sha256",
        "product_page_sha256",
        "manual_sha256",
        "publication_status",
        "receipt",
    }
    expected = (
        common | {"factory_content_sha256", "factory_content_mapping"}
        if release.schema_version == 1
        else common | {"manual_path"}
    )
    package_entries = {
        entry.path: entry for entry in release.package_manifest.entries
    }
    manual_entry = package_entries.get(release.manual_path)
    if (
        set(value) != expected
        or value["schema_version"] != (2 if release.schema_version == 1 else 3)
        or value["kind"] != "autonomous-workshop.release-effect"
        or value["product_id"] != run.snapshot().product_id
        or value["native_release_sha256"] != release.release_sha256
        or value["product_artifact_sha256"] != release.product_artifact_sha256
        or value["package_artifact_sha256"]
        != release.package_manifest.artifact_sha256
        or value["product_page_sha256"] != release.product_json_sha256
        or manual_entry is None
        or value["manual_sha256"] != manual_entry.sha256
        or value["publication_status"] not in ("draft", "public")
    ):
        raise StateConflict("Release effect checkpoint belongs to different bytes")
    if release.schema_version == 1:
        if (
            not isinstance(value["factory_content_sha256"], str)
            or re.fullmatch(r"[0-9a-f]{64}", value["factory_content_sha256"])
            is None
            or value["factory_content_mapping"] != FACTORY_CONTENT_MAPPING
        ):
            raise StateConflict("Release effect checkpoint belongs to different bytes")
    elif value["manual_path"] != release.manual_path:
        raise StateConflict("Release effect checkpoint belongs to a different manual path")
    try:
        receipt = Receipt.from_dict(value["receipt"])
    except (TypeError, ValueError, ContractError) as exc:
        raise StateConflict("Release effect receipt is invalid") from exc
    receipt.assert_artifact(release.product_artifact_sha256)
    if receipt.details.get("release_sha256") != release.package_manifest.artifact_sha256:
        raise StateConflict("Release effect receipt belongs to a different package")
    expected_content: dict[str, Any] = {
        "product_page_sha256": value["product_page_sha256"],
        "manual_sha256": value["manual_sha256"],
    }
    if release.schema_version == 1:
        expected_content.update(
            {
                "factory_content_sha256": value["factory_content_sha256"],
                "factory_content_mapping": value["factory_content_mapping"],
            }
        )
    else:
        expected_content["manual_path"] = value["manual_path"]
    if any(
        receipt.details.get(name) != expected_value
        for name, expected_value in expected_content.items()
    ):
        raise StateConflict(
            "Release effect receipt lacks the exact page and manual bindings"
        )
    if value["publication_status"] == "public" and not receipt.is_verified_public:
        raise StateConflict("Release effect public status is not verified")
    if value["publication_status"] == "draft" and not receipt.is_verified_draft:
        raise StateConflict("Release effect draft status is not verified")
    return receipt


def _write_release_effect(
    run: AgentRun, release: NativeRelease, receipt: Receipt
) -> None:
    if release.schema_version == 4:
        _write_private_json(_release_effect_path(run), _make_output_effect_record(run, release, receipt))
        return
    status = "public" if receipt.is_verified_public else "draft"
    entries = {entry.path: entry for entry in release.package_manifest.entries}
    manual_entry = entries.get(release.manual_path)
    details = receipt.details
    if (
        manual_entry is None
        or details.get("product_page_sha256") != release.product_json_sha256
        or details.get("manual_sha256") != manual_entry.sha256
    ):
        raise StateConflict(
            "Factory Receipt lacks the exact Release facts and manual bindings"
        )
    effect = {
        "schema_version": 2 if release.schema_version == 1 else 3,
        "kind": "autonomous-workshop.release-effect",
        "product_id": run.snapshot().product_id,
        "native_release_sha256": release.release_sha256,
        "product_artifact_sha256": release.product_artifact_sha256,
        "package_artifact_sha256": release.package_manifest.artifact_sha256,
        "product_page_sha256": release.product_json_sha256,
        "manual_sha256": manual_entry.sha256,
        "publication_status": status,
        "receipt": receipt.to_dict(),
    }
    if release.schema_version == 1:
        factory_content_sha256 = details.get("factory_content_sha256")
        if (
            not isinstance(factory_content_sha256, str)
            or re.fullmatch(r"[0-9a-f]{64}", factory_content_sha256) is None
            or details.get("factory_content_mapping") != FACTORY_CONTENT_MAPPING
        ):
            raise StateConflict(
                "Factory Receipt lacks the exact legacy rich-content bindings"
            )
        effect.update(
            {
                "factory_content_sha256": factory_content_sha256,
                "factory_content_mapping": FACTORY_CONTENT_MAPPING,
            }
        )
    else:
        if details.get("manual_path") != release.manual_path:
            raise StateConflict("Factory Receipt belongs to a different manual path")
        effect["manual_path"] = release.manual_path
    _write_private_json(_release_effect_path(run), effect)


def _assert_required_public_readback(
    release: NativeRelease, receipt: Receipt
) -> None:
    """Require the public receipt needed to complete this Release protocol."""

    if not receipt.is_verified_public:
        raise StateConflict("Release lacks authenticated public Factory readback")
    if release.schema_version == 4:
        _assert_make_output_receipt(release, receipt)
        return
    if release.schema_version not in (2, 3):
        return
    manual_entry = next(
        (
            entry
            for entry in release.package_manifest.entries
            if entry.path == release.manual_path
        ),
        None,
    )
    manual_url = receipt.details.get("manual_url")
    if (
        manual_entry is None
        or not isinstance(manual_url, str)
        or not manual_url.startswith("https://")
        or receipt.details.get("manual_path") != release.manual_path
        or receipt.details.get("manual_sha256") != manual_entry.sha256
        or receipt.details.get("manual_readback_sha256") != manual_entry.sha256
    ):
        raise StateConflict(
            "Release lacks exact public MANUAL.pdf hash readback"
        )


def _assert_make_output_receipt(release: NativeRelease, receipt: Receipt) -> None:
    """Prove the exact uploaded carrier, without inventing a manual receipt."""

    receipt.assert_artifact(release.product_artifact_sha256)
    details = receipt.details
    expected = {
        "release_sha256": release.package_manifest.artifact_sha256,
        "product_page_sha256": release.product_json_sha256,
        "publication_mode": "make-output-v1",
        "publication_anchor_path": "workshop-release-page.json",
        "publication_anchor_sha256": release.product_json_sha256,
        "publication_anchor_readback_sha256": release.product_json_sha256,
    }
    anchor_url = details.get("publication_anchor_url")
    if (
        any(details.get(key) != value for key, value in expected.items())
        or not isinstance(anchor_url, str)
        or not anchor_url.startswith("https://")
        or not receipt.project_url
        or anchor_url != receipt.project_url.rstrip("/") + "/workshop-release-page.json"
        or not (receipt.is_verified_draft or receipt.is_verified_public)
    ):
        raise StateConflict("Release lacks exact Make-output publication readback")


def _make_output_effect_record(
    run: AgentRun, release: NativeRelease, receipt: Receipt
) -> Mapping[str, Any]:
    _assert_make_output_receipt(release, receipt)
    return {
        "schema_version": 4,
        "kind": "autonomous-workshop.release-effect",
        "product_id": run.snapshot().product_id,
        "native_release_sha256": release.release_sha256,
        "product_artifact_sha256": release.product_artifact_sha256,
        "package_artifact_sha256": release.package_manifest.artifact_sha256,
        "product_page_sha256": release.product_json_sha256,
        "publication_status": "public" if receipt.is_verified_public else "draft",
        "receipt": receipt.to_dict(),
    }


def _verified_release(
    run: AgentRun,
    release: NativeRelease,
    *,
    made: NativeMade,
    playtested: Optional[NativePlaytested],
    assignment: NativeMatchAssignment,
    blueprint: ToyBlueprint,
    inventor_binding: Any,
) -> _VerifiedRelease:
    """Seal the exact local package without consulting an external service."""

    package = release.validate_package_tree(run.run_root, made, playtested)
    release_contract = _materialized_release_contract(run.snapshot())
    if release_contract.get("manual_design_evidence_path") is not None:
        validate_bound_manual_design_evidence(
            package.root,
            package_manifest=release.package_manifest,
            manual_path=release.manual_path,
            made=made,
            render_sources=verified_render_sources(
                run.run_root, made, load_host_renders(run.host_state_root, made)
            ),
        )
    product_release = ProductRelease.from_root(
        package.root,
        release.product_artifact_sha256,
        package.manual_path,
        release.to_dict()["product"]["claims"],
    )
    return _VerifiedRelease(
        release=release,
        package=package,
        product_release=product_release,
        made=made,
        inventor_id=assignment.selected_inventor_id,
        assignment=assignment,
        blueprint=blueprint,
        inventor_binding=inventor_binding,
    )


def _publication_release_context(
    run: AgentRun, verified: _VerifiedRelease, *, public_title: Optional[str] = None
) -> ReleaseContext:
    """Build Factory-only context after the native credential-free turn."""

    taste = parse_taste_bytes(
        verified.inventor_binding.taste_bytes,
        path=(
            run.run_root
            / ".codex"
            / "embedded"
            / verified.assignment.selected_inventor_id
            / "TASTE.md"
        ),
    )
    wish = _load_wish(run.run_root)
    return ReleaseContext(
        wish=wish,
        taste=taste,
        blueprint=verified.blueprint,
        made=verified.package.made,
        playtested=verified.package.playtested,
        workspace=run.run_root,
        cover_render=verified_render_bytes(
            run.run_root,
            verified.made,
            load_host_renders(run.host_state_root, verified.made),
            "hero",
        ),
        token_usage=_publication_token_usage(run),
        public_title=public_title,
        printed_primary=_accepted_printed_primary(run),
    )


def _accepted_printed_primary(run: AgentRun) -> Optional[Mapping[str, Any]]:
    """The printed-only primary the latest Make acceptance sealed (ADR 0095,
    2026-11-07, or a kit's print layout, ADR 0104), or None for a run that
    sealed none."""

    for check in _latest_make_check(run.host_state_root, "bought_model"):
        if isinstance(check, Mapping) and check.get("printed_primary") is not None:
            return check["printed_primary"]
    # ADR 0104 decision 4: a kit's print layout, checked the same way.
    for check in _latest_make_check(run.host_state_root, "kit_print"):
        if isinstance(check, Mapping):
            return check
    return None


def _publication_token_usage(run: AgentRun) -> Optional[Mapping[str, Any]]:
    """Report the product's lifetime token budget to Factory, never enforce it.

    The cumulative total is sent exactly as the budget holds it, so Factory
    can snapshot it per release and derive its own increase. A budget that
    cannot be read is simply not reported: this is statistics riding the
    import, and it must never be able to fail a publication.
    """

    try:
        budget = _load_lifetime_budget(
            NativeRunPaths(run.run_root, run.host_state_root), run.snapshot()
        )
    except Exception:
        return None
    if not isinstance(budget, ProductTokenBudget):
        return None
    try:
        return budget.to_dict()
    except Exception:
        return None


def _existing_release_for_promotion(
    run: AgentRun, checkpoint: AgentRunCheckpoint
) -> _VerifiedRelease:
    """Revalidate exact authored Release bytes for publication or migration."""

    if checkpoint.stage not in ("release", "deliver") or checkpoint.status not in (
        "active",
        "waiting",
        "complete",
    ):
        raise TransitionError("public publication requires a verified Release")
    effort = _checkpoint_effort(checkpoint)
    direct_release = _checkpoint_uses_direct_release(checkpoint)
    required_stages = (
        effort.enabled_stages
        if effort is not None
        else (
            ("match", "invent", "make", "release")
            if direct_release
            else ("match", "invent", "make", "playtest", "release")
        )
    )
    if any(stage in checkpoint.invalidated_stages for stage in required_stages):
        raise StateConflict("public promotion cannot use invalidated stage evidence")
    roster = _inventor_roster(checkpoint)
    if effort is not None:
        (
            assignment,
            invented,
            unused_assignment_artifact,
            unused_invented_artifact,
            inventor_binding,
        ) = _routed_creative_context(run, checkpoint, roster)
        del unused_assignment_artifact, unused_invented_artifact
    else:
        assignment = _read_contract(
            run.run_root,
            _stage_primary(checkpoint, "match"),
            NativeMatchAssignment,
            label="native Match assignment",
        )
        assignment.assert_context(
            wish_sha256=checkpoint.wish_sha256, roster=roster
        )
        inventor_binding = _selected_inventor_binding(
            run.run_root, checkpoint, assignment
        )
        invented = _read_contract(
            run.run_root,
            _stage_primary(checkpoint, "invent"),
            NativeInvented,
            label="native Invented contract",
        )
        invented.assert_context(assignment)
    made = _read_contract(
        run.run_root,
        _stage_primary(checkpoint, "make"),
        NativeMade,
        label="native Made contract",
    )
    made.assert_context(assignment, invented, expected_round=checkpoint.round_index)
    blueprint = ToyBlueprint()
    playtested: Optional[NativePlaytested]
    if direct_release:
        playtested = None
    else:
        playtested = _read_contract(
            run.run_root,
            _stage_primary(checkpoint, "playtest"),
            NativePlaytested,
            label="native Playtested contract",
        )
        playtested.assert_context(made, blueprint)
        if playtested.verdict != "pass":
            raise StateConflict("public promotion requires a passing Playtest")
    release = _read_contract(
        run.run_root,
        _stage_primary(checkpoint, "release"),
        NativeRelease,
        label="native Release contract",
    )
    release.assert_context(made, playtested)
    return _verified_release(
        run,
        release,
        made=made,
        playtested=playtested,
        assignment=assignment,
        blueprint=blueprint,
        inventor_binding=inventor_binding,
    )


def _attempt_release_publication(
    run: AgentRun,
    verified: _VerifiedRelease,
    *,
    public_title: Optional[str] = None,
) -> tuple[Receipt, bool]:
    """Create and publish exact Factory state through its durable effect ledger.

    Local bytes are validated before this helper, but the Release gate remains
    open until authenticated public readback succeeds. The Factory adapters
    retain ambiguous outcomes in their ledger and reconcile them before any
    later send.

    This is the single choke point for the Factory effect, so a run carrying
    ``--no-publish`` is refused here as well as at the gate. No agent turn, no
    resume and no legacy Deliver promotion can reach past it. The only way a
    kept-local toy ever publishes is ``workshop publish``, which drops the
    restriction as a deliberate operator act before calling in here, and puts
    it back if this does not finish.
    """

    if _local_release_only(run):
        raise StateConflict(
            "this run was created with --no-publish and cannot publish"
        )
    try:
        receipt = _read_release_effect(run, verified.release)
        if public_title is not None and receipt is not None and not receipt.is_verified_public:
            # An earlier publish attempt (without --title, or with a
            # different one) already created a Factory draft under a
            # different name. Reusing it here would silently publish under
            # the stale title instead of the one just requested, so this is
            # refused rather than guessed at. Finish or discard that attempt
            # first, then retry with --title.
            raise StateConflict(
                "an unpublished Factory draft from an earlier publish attempt "
                "already exists for this toy; finish or resume that publish "
                "before retrying with a different --title"
            )
        if receipt is not None and receipt.is_verified_public:
            _assert_required_public_readback(verified.release, receipt)
            _try_record_public_example_projection(
                run,
                release=verified.release,
                made=verified.made,
                inventor_id=verified.inventor_id,
                receipt=receipt,
                public_title=public_title,
            )
            return receipt, False
        try:
            credentials = _factory_credentials(verified.inventor_id)
        except ContractError:
            raise _FactoryCredentialsUnavailable(verified.inventor_id) from None
        ledger = EffectLedger(run.host_state_root / "factory-effects.sqlite3")
        if receipt is None:
            transport_overrides = _factory_transport_overrides()
            writer = FactoryReleaseWriter(
                ledger,
                verified.inventor_id,
                credentials,
                **transport_overrides,
            )
            receipt = writer(
                _publication_release_context(run, verified, public_title=public_title),
                verified.package.root,
                verified.package.manifest,
            )
            _write_release_effect(run, verified.release, receipt)
        if receipt.is_verified_draft:
            receipt = FactoryPublicTransition(
                ledger,
                FactoryAgentSession(credentials, **_factory_transport_overrides()),
            ).publish(receipt)
            _write_release_effect(run, verified.release, receipt)
        if not receipt.is_verified_public:
            raise StateConflict(
                "Factory publication lacks verified public readback"
            )
        _assert_required_public_readback(verified.release, receipt)
        _try_record_public_example_projection(
            run,
            release=verified.release,
            made=verified.made,
            inventor_id=verified.inventor_id,
            receipt=receipt,
            public_title=public_title,
        )
        return receipt, True
    except _FactoryCredentialsUnavailable:
        raise
    except FactoryCredentialRejected:
        raise _FactoryCredentialsUnavailable(verified.inventor_id) from None
    except FactoryPublicationPending as exc:
        raise _PublicationOutcomePending() from exc
    except (AmbiguousEffectError, FactoryAuthenticationError) as exc:
        raise _RequiredPublicationUnavailable() from exc


def _accept_local_release(
    run: AgentRun,
    release: NativeRelease,
    *,
    context: Mapping[str, Any],
) -> _VerifiedRelease:
    """Validate the credential-free bytes before required publication."""

    return _verified_release(
        run,
        release,
        made=context["made"],
        playtested=context["playtested"],
        assignment=context["assignment"],
        blueprint=context["blueprint"],
        inventor_binding=context["inventor_binding"],
    )


def _host_cad_omission_checks() -> dict[str, Any]:
    return {
        "host_cad_verification_status": "not-run",
        "host_cad_verification_reason": "Spark accepts Make output without a duplicate host rebuild",
        "cad_verification_passed": None,
        "cad_print_ready_eligible": None,
    }


def _prepare_spark_publication(
    run: AgentRun, checkpoint: AgentRunCheckpoint, made: NativeMade
) -> NativeRelease:
    """Preserve exact existing releases, or retain an uneffected partial draft.

    Legacy authoring files are never overwritten. Only an unsealed canonical
    contract with no effect, wait, or proposal authority may be moved aside;
    the new carrier lives in its own directory beside those retained files.
    """

    def prepare() -> NativeRelease:
        owners = _verified_owner_contract_amendments(run)
        return prepare_make_output_release(
            run.run_root,
            made,
            design_notes=_make_output_design_notes(
                run.run_root, checkpoint.wish_sha256, owners
            ),
            print_overrides=_make_output_print_overrides(
                run.run_root, checkpoint.wish_sha256, owners
            ),
        )

    path = run.run_root / "artifacts/release/release.json"
    has_contract = path.exists() or path.is_symlink()
    original_error = None
    if has_contract:
        try:
            release = read_native_release(run.run_root)
            release.assert_context(made, None)
            observed = build_artifact_manifest(
                run.run_root / release.package_root,
                created_at=release.package_manifest.created_at,
            )
            if observed != release.package_manifest:
                raise ArtifactError("unsealed Release package inventory is incomplete")
            return release
        except (ArtifactError, ContractError) as error:
            original_error = error
    if (
        checkpoint.stage != "release" or checkpoint.effort != "spark"
        or checkpoint.stage_artifacts.get("release")
        or _agent_outcome_exists(run.run_root)
        or _release_effect_path(run).exists() or _release_effect_path(run).is_symlink()
        or _release_effect_wait_path(run).exists() or _release_effect_wait_path(run).is_symlink()
    ):
        raise StateConflict("existing Release requires exact reconciliation before replacement") from original_error
    ledger = run.host_state_root / "factory-effects.sqlite3"
    if ledger.exists() or ledger.is_symlink():
        for kind in ("factory-import", "factory-import-version", "factory-content", "factory-part-colors", "factory-publish"):
            if EffectLedger.inspect_latest(ledger, checkpoint.product_id, kind) is not None:
                raise StateConflict("existing Factory intent forbids replacing Release bytes") from original_error
    if not has_contract:
        return prepare()
    try:
        descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
    except OSError as error:
        raise StateConflict("unsealed Release cannot be opened without following links") from error
    try:
        before = os.fstat(descriptor)
        if not stat.S_ISREG(before.st_mode) or before.st_size > MAX_NATIVE_RELEASE_CONTRACT_BYTES:
            raise StateConflict("unsealed Release contract must be a regular file")
        with os.fdopen(descriptor, "rb", closefd=False) as stream:
            content = stream.read(MAX_NATIVE_RELEASE_CONTRACT_BYTES + 1)
        after = os.fstat(descriptor)
    finally:
        os.close(descriptor)
    fingerprint = lambda value: (value.st_dev, value.st_ino, value.st_size, value.st_mtime_ns)
    if fingerprint(before) != fingerprint(after) or fingerprint(after) != fingerprint(path.lstat()):
        raise StateConflict("unsealed Release changed while being retained")
    digest = _sha256(content)
    retained = run.host_state_root / "retained-release-proposals"
    retained.mkdir(mode=0o700, exist_ok=True)
    if not stat.S_ISDIR(retained.lstat().st_mode):
        raise StateConflict("retained Release directory must not be a link")
    destination = retained / (digest + ".json")
    if destination.exists() or destination.is_symlink():
        if not stat.S_ISREG(destination.lstat().st_mode) or destination.read_bytes() != content:
            raise StateConflict("retained Release archive has conflicting bytes")
    else:
        _atomic_private_write(destination, content, mode=0o600)
    if fingerprint(path.lstat()) != fingerprint(after) or path.read_bytes() != content:
        raise StateConflict("unsealed Release changed before archival completed")
    path.unlink()
    return prepare()


def _verify_release_print_ready_cad(
    run: AgentRun,
    checkpoint: AgentRunCheckpoint,
    made: NativeMade,
) -> Any:
    """Spark preserves Make bytes; other routes retain independent verification.

    Release asks for print-ready CAD evidence again.  The mesh, overhang and
    wall-thickness gates read the B-rep directly now, so the full tier is
    reachable without a mesh deliverable, and a route whose terminal artifact
    is a ready-to-print handoff has to reach it.  Spark returns before this:
    ADR 0061 gives it Make's own verification and no host rebuild.
    """

    if checkpoint.effort == "spark":
        made.validate_product_tree(run.run_root)
        return None

    verifier_sha256 = checkpoint.input_sha256s.get(NATIVE_CAD_VERIFIER_PATH)
    if not isinstance(verifier_sha256, str):
        raise StateConflict("native run lacks its trusted CAD verifier binding")
    evidence = verify_native_made_cad(
        made,
        run_root=run.run_root,
        host_state_root=run.host_state_root,
        expected_verifier_sha256=verifier_sha256,
        evidence_stage="release",
        require_print_ready=True,
        **({"timeout_seconds": None} if _checkpoint_uses_token_budget(checkpoint) else {}),
    )
    if (
        not getattr(evidence, "unverified_handoff", False)
        and (not evidence.passed or not evidence.thickness_gate_required
             or not evidence.print_ready_eligible)
    ):
        raise StateConflict(
            "Release requires passing full-tier, print-gated CAD evidence"
        )
    return evidence


def _evaluate_release_stage(
    proposal: AgentOutcomeProposal,
    *,
    run: AgentRun,
    checkpoint: AgentRunCheckpoint,
    subject_sha256: str,
    context: Mapping[str, Any],
    timing_observer: Optional[WishRunTimingObserver] = None,
) -> tuple[StageGateDecision, tuple[AgentArtifact, ...]]:
    terminal_transition = context.get("terminal_transition")
    if terminal_transition not in ("complete", "deliver"):
        raise StateConflict("native run lacks its frozen Release transition")
    artifact = _ready_contract_artifact(
        proposal,
        stage="release",
        transitions=(terminal_transition,),
        path="artifacts/release/release.json",
    )
    release = _read_contract(
        run.run_root, artifact, NativeRelease, label="native Release contract"
    )
    expected_release = context.get("release_contract")
    if (
        not isinstance(expected_release, Mapping)
        or (
            not (checkpoint.effort == "spark" and release.schema_version in (3, 4))
            and (
                release.schema_version != expected_release.get("native_release_schema_version")
                or release.manual_path != expected_release.get("manual_path")
            )
        )
    ):
        raise StateConflict(
            "native Release contract differs from the run's materialized "
            "Release protocol"
        )
    release.assert_context(context["made"], context["playtested"])
    verified = _accept_local_release(run, release, context=context)
    if release.schema_version != 4 and (
        release.schema_version not in (2, 3)
        or release.manual_path != NATIVE_RELEASE_MANUAL_PATH
    ):
        raise _LegacyReleaseUpgradeRequired(_LEGACY_RELEASE_UPGRADE_NEED)
    cad_evidence = _verify_release_print_ready_cad(
        run, checkpoint, context["made"]
    )
    local_only = _local_release_only(run)
    if local_only:
        # A --no-publish run performs no external effect at all: no Factory
        # project, no ledger entry, no credential read. The sealed Release is
        # projected locally instead, and the gate records that honestly.
        publication = None
        _try_record_public_example_projection(
            run,
            release=verified.release,
            made=verified.made,
            inventor_id=verified.inventor_id,
        )
    else:
        with wish_run_timing_span(
            timing_observer,
            product_id=checkpoint.product_id,
            stage=checkpoint.stage,
            operation="effect.factory",
        ):
            publication, unused_changed = _attempt_release_publication(run, verified)
        del unused_changed
        if not publication.is_verified_public:
            raise StateConflict("Release requires authenticated public readback")
    try:
        verification = (
            None
            if context["playtested"] is None
            else try_materialize_digital_verification(
                run.run_root,
                release,
                context["made"],
                context["playtested"],
            )
        )
    except Exception:
        # Public verification is optional enrichment. It must never become a
        # second Release or Factory gate, including if the helper itself
        # regresses rather than returning its documented ``None``.
        verification = None
    additional = _manifest_agent_artifacts(
        release.package_root, release.package_manifest
    )
    verification_checks: dict[str, Any] = {
        "product_verification_status": (
            "recorded" if verification is not None else "not-recorded"
        )
    }
    if verification is not None:
        verification_checks.update(
            {
                "product_verification_level": verification.level,
                "product_verification_sha256": verification.sha256,
            }
        )
    evidence = StageGateEvidence(
        stage="release",
        gate_id=(
            "release.local-unreleased-output-v1"
            if local_only
            else (
                "release.published-output-v1"
                if checkpoint.effort == "spark"
                else "release.public-print-package-v3"
            )
        ),
        validator_version="3.0.0",
        passed=True,
        checkpoint_sha256=checkpoint.checkpoint_sha256,
        subject_sha256=subject_sha256,
        outcome_sha256=proposal.outcome.sha256,
        artifact_path=artifact.path,
        artifact_sha256=artifact.sha256,
        checks={
            "native_release_sha256": release.release_sha256,
            "product_release_sha256": (
                verified.product_release.manifest.artifact_sha256
            ),
            "product_artifact_sha256": release.product_artifact_sha256,
            "manual_path": release.manual_path,
            "native_release_schema_version": release.schema_version,
            "playtest_status": (
                DIRECT_RELEASE_PLAYTEST_STATUS
                if context["playtested"] is None
                else "passed"
            ),
            "package_tree_rehashed": True,
            "manual_review_status": (
                "not-run"
                if checkpoint.effort == "spark"
                else (
                    "evidence-validated"
                    if expected_release.get("manual_design_evidence_path")
                    else "not-required"
                )
            ),
            **(_host_cad_omission_checks() if cad_evidence is None else {
                "cad_receipt_sha256": cad_evidence.receipt_sha256,
                "cad_verifier_sha256": cad_evidence.verifier_sha256,
                "cad_verifier_mode": cad_evidence.verifier_mode,
                "cad_verification_tier": cad_evidence.verification_tier,
                "cad_thickness_gate_required": cad_evidence.thickness_gate_required,
                "cad_print_ready_eligible": cad_evidence.print_ready_eligible,
            }),
            "publication_status": (
                UNRELEASED_PUBLICATION_STATUS if local_only else "public"
            ),
            "factory_readback_verified": not local_only,
            "page_url": (
                None if local_only else publication.details.get("page_url")
            ),
            "manual_url": (
                None if local_only else publication.details.get("manual_url")
            ),
            "manual_readback_sha256": (
                None
                if local_only
                else publication.details.get("manual_readback_sha256")
            ),
            **verification_checks,
        },
    )
    return (
        StageGateDecision(evidence=evidence, transition=terminal_transition),
        additional,
    )


def _persist_gate_decision(
    run: AgentRun, checkpoint: AgentRunCheckpoint, decision: StageGateDecision
) -> None:
    gates = run.host_state_root / "gates"
    gates.mkdir(mode=0o700, exist_ok=True)
    filename = "%04d-%s.json" % (checkpoint.revision, checkpoint.stage)
    _write_private_json(gates / filename, decision.to_dict())


def _agent_outcome_exists(run_root: Path) -> bool:
    path = run_root / _AGENT_OUTCOME_NAME
    if not path.exists() and not path.is_symlink():
        return False
    try:
        identity = path.lstat()
    except OSError as exc:
        raise StateConflict("agent outcome is unavailable") from exc
    if path.is_symlink() or not stat.S_ISREG(identity.st_mode):
        raise StateConflict("agent outcome must be a regular file")
    return True


def _process_agent_outcome(
    run: AgentRun,
    checkpoint: AgentRunCheckpoint,
    *,
    subject_sha256: str,
    context: Mapping[str, Any],
    pending_proposal: Optional[AgentOutcomeProposal] = None,
    timing_observer: Optional[WishRunTimingObserver] = None,
) -> AgentRunCheckpoint:
    with wish_run_timing_span(
        timing_observer,
        product_id=checkpoint.product_id,
        stage=checkpoint.stage,
        operation="outcome.process",
    ):
        return _process_agent_outcome_inner(
            run,
            checkpoint,
            subject_sha256=subject_sha256,
            context=context,
            pending_proposal=pending_proposal,
            timing_observer=timing_observer,
        )


def _process_agent_outcome_inner(
    run: AgentRun,
    checkpoint: AgentRunCheckpoint,
    *,
    subject_sha256: str,
    context: Mapping[str, Any],
    pending_proposal: Optional[AgentOutcomeProposal],
    timing_observer: Optional[WishRunTimingObserver],
) -> AgentRunCheckpoint:
    if pending_proposal is None:
        proposal = read_agent_outcome_proposal(
            run.run_root,
            expected_checkpoint_sha256=checkpoint.checkpoint_sha256,
            expected_subject_sha256=subject_sha256,
        )
    else:
        proposal = pending_proposal
        if (
            proposal.checkpoint_sha256 != checkpoint.checkpoint_sha256
            or proposal.subject_sha256 != subject_sha256
        ):
            raise StateConflict("pending Release proposal belongs to different state")
    run.validate_outcome(proposal.outcome)
    if proposal.outcome.status != "ready":
        updated = run.apply_outcome(proposal.outcome)
        _remove_agent_outcome(run.run_root)
        return updated

    additional: tuple[AgentArtifact, ...] = ()
    if checkpoint.stage == "match":
        with wish_run_timing_span(
            timing_observer,
            product_id=checkpoint.product_id,
            stage=checkpoint.stage,
            operation="gate.evaluate",
        ):
            decision = evaluate_match_stage(
                proposal,
                run_root=run.run_root,
                expected_checkpoint_sha256=checkpoint.checkpoint_sha256,
                wish_sha256=checkpoint.wish_sha256,
                roster=context["roster"],
            )
    elif checkpoint.stage == "invent":
        with wish_run_timing_span(
            timing_observer,
            product_id=checkpoint.product_id,
            stage=checkpoint.stage,
            operation="gate.evaluate",
        ):
            if context.get("routed_invent") is True:
                decision = evaluate_routed_invent_stage(
                    proposal,
                    run_root=run.run_root,
                    expected_checkpoint_sha256=checkpoint.checkpoint_sha256,
                    expected_subject_sha256=subject_sha256,
                    wish_sha256=checkpoint.wish_sha256,
                    roster=context["roster"],
                    assignment_artifact_path=context[
                        "assignment_contract_path"
                    ],
                    invented_artifact_path=context["invent_contract_path"],
                    vault=context.get("design_vault"),
                )
            else:
                decision = evaluate_invent_stage(
                    proposal,
                    run_root=run.run_root,
                    expected_checkpoint_sha256=checkpoint.checkpoint_sha256,
                    expected_subject_sha256=subject_sha256,
                    expected_artifact_path=context["invent_contract_path"],
                    assignment=context["assignment"],
                    vault=context.get("design_vault"),
                )
    elif checkpoint.stage == "make":
        try:
            with wish_run_timing_span(
                timing_observer,
                product_id=checkpoint.product_id,
                stage=checkpoint.stage,
                operation="gate.evaluate",
            ):
                decision, additional = _evaluate_make_stage(
                    proposal,
                    run=run,
                    checkpoint=checkpoint,
                    subject_sha256=subject_sha256,
                    context=context,
                )
        except seeded_batch_host.SeededBatchProposalResealed:
            # The gate's checks passed and the host resealed the tree they
            # rewrote: evaluate the fresh proposal, which it accepts unrun.
            return _process_agent_outcome_inner(
                run,
                checkpoint,
                subject_sha256=subject_sha256,
                context=context,
                pending_proposal=None,
                timing_observer=timing_observer,
            )
        except NativeCadGateError as rejection:
            persisted = _persist_cad_gate_rejection(
                run, checkpoint, proposal, rejection
            )
            _remove_agent_outcome(run.run_root)
            # The gate receipt is durable; bank what it proves before the
            # next turn repairs it, so the lesson survives a run that never
            # converges.
            _record_make_evidence(
                run,
                checkpoint,
                context,
                failures=[_cad_gate_failure(rejection, checkpoint)],
                verdict="make-cad-gate-failed",
                name="cad-gate-%04d" % checkpoint.revision,
            )
            return _cad_gate_budget_outcome(
                run, checkpoint, proposal, persisted
            )
        except _MakeProposalRejected as rejection:
            persisted = _persist_make_proposal_rejection(
                run, checkpoint, proposal, rejection
            )
            _remove_rejected_agent_outcome(run, persisted)
            _record_make_evidence(
                run,
                checkpoint,
                context,
                failures=[
                    {
                        "code": rejection.failure_code,
                        "finding": rejection.feedback,
                        "evidence_class": "deterministic-host-gate",
                        "severity": "block",
                    }
                ],
                verdict="make-rejected",
                name="rejected-%04d" % checkpoint.revision,
            )
            return checkpoint
    elif checkpoint.stage == "playtest":
        try:
            with wish_run_timing_span(
                timing_observer,
                product_id=checkpoint.product_id,
                stage=checkpoint.stage,
                operation="gate.evaluate",
            ):
                decision, additional = _evaluate_playtest_stage(
                    proposal,
                    run=run,
                    checkpoint=checkpoint,
                    subject_sha256=subject_sha256,
                    context=context,
                )
        except NativeCadGateError as rejection:
            persisted = _persist_cad_gate_rejection(
                run, checkpoint, proposal, rejection
            )
            _remove_agent_outcome(run.run_root)
            return _cad_gate_budget_outcome(
                run, checkpoint, proposal, persisted
            )
        except (ArtifactError, ContractError) as error:
            if isinstance(error, StateConflict):
                raise
            rejection = _playtest_rejection_for_error(error)
            persisted = _persist_playtest_proposal_rejection(
                run, checkpoint, proposal, rejection
            )
            _remove_rejected_agent_outcome(run, persisted)
            return checkpoint
    elif checkpoint.stage == "release":
        try:
            with wish_run_timing_span(
                timing_observer,
                product_id=checkpoint.product_id,
                stage=checkpoint.stage,
                operation="gate.evaluate",
            ):
                decision, additional = _evaluate_release_stage(
                    proposal,
                    run=run,
                    checkpoint=checkpoint,
                    subject_sha256=subject_sha256,
                    context=context,
                    timing_observer=timing_observer,
                )
        except _LegacyReleaseUpgradeRequired:
            failed = AgentOutcome(
                stage="release",
                status="failed",
                artifacts=proposal.outcome.artifacts,
                needs=(_LEGACY_RELEASE_UPGRADE_NEED,),
            )
            updated = run.apply_outcome(failed)
            _remove_agent_outcome(run.run_root)
            return updated
        except NativeCadGateError as rejection:
            # Playtest normally prevents a non-print-ready revision from ever
            # entering Release. A fresh Release replay can still uncover a
            # transient timeout. Persist every exact rejection and discard the
            # finalized proposal. Only a timeout may retry unchanged Release
            # bytes; deterministic failures cannot be repaired in Release and
            # therefore fail closed instead of consuming the native turn
            # budget in a replay loop.
            _persist_cad_gate_rejection(run, checkpoint, proposal, rejection)
            _remove_agent_outcome(run.run_root)
            if rejection.failure_code != "verifier-timeout":
                return run.apply_outcome(
                    AgentOutcome(
                        stage="release",
                        status="failed",
                        artifacts=proposal.outcome.artifacts,
                        needs=(
                            "Release's final CAD guard rejected the sealed Make "
                            "revision (%s); start a repaired Make revision in a "
                            "new run rather than weakening or editing Release."
                            % rejection.failure_code,
                        ),
                    )
                )
            return checkpoint
        except _FactoryCredentialsUnavailable as unavailable:
            need = _FACTORY_CREDENTIALS_NEED
            waiting = AgentOutcome(
                stage="release",
                status="waiting",
                artifacts=proposal.outcome.artifacts,
                needs=(need,),
            )
            updated = run.apply_outcome(waiting)
            _remove_agent_outcome(run.run_root)
            _write_release_effect_wait(
                run,
                updated,
                proposal=proposal,
                inventor_id=unavailable.inventor_id,
                need=need,
            )
            return updated
        except _RequiredPublicationUnavailable:
            need = _FACTORY_PUBLICATION_NEED
            waiting = AgentOutcome(
                stage="release",
                status="waiting",
                artifacts=proposal.outcome.artifacts,
                needs=(need,),
            )
            updated = run.apply_outcome(waiting)
            _remove_agent_outcome(run.run_root)
            _write_release_effect_wait(
                run,
                updated,
                proposal=proposal,
                inventor_id=context["assignment"].selected_inventor_id,
                need=need,
            )
            return updated
    else:  # pragma: no cover - guarded by packet preparation
        raise TransitionError("native stage cannot consume an agent proposal")

    _persist_gate_decision(run, checkpoint, decision)
    if checkpoint.stage == "make":
        # Bank the Make outcome BEFORE the transition is applied, as Playtest
        # does: a refused transition still leaves the sealed evidence behind.
        request = context.get("make_revision_request")
        if decision.transition == "invent" and request is not None:
            _record_make_evidence(
                run,
                checkpoint,
                context,
                failures=[
                    {
                        "code": item.code,
                        "finding": item.finding,
                        "change": item.change,
                        "evidence_class": "codex-authored-revision-request",
                        "severity": "block",
                    }
                    for item in request.feedback
                ],
                verdict="make-revision-to-invent",
                name="revision-%04d" % checkpoint.revision,
            )
        elif decision.receipt.passed:
            _record_make_evidence(
                run,
                checkpoint,
                context,
                failures=[],
                verdict="make-passed",
                name="passed-%04d" % checkpoint.revision,
            )
    if checkpoint.stage == "playtest":
        # Bank what Playtest found BEFORE the transition is applied: a refused
        # transition (2026-08-29: "round budget is exhausted" on the last
        # round) used to discard the sealed lead answers the vault exists to
        # remember. The gate decision is already persisted, so the rows are
        # backed by the same evidence either way.
        _record_playtest_evidence(run, checkpoint, context)
    updated = run.apply_outcome(
        proposal.outcome,
        gate=decision.receipt,
        gate_subject_sha256=subject_sha256,
        additional_artifacts=additional,
    )
    _remove_agent_outcome(run.run_root)
    if checkpoint.stage == "release" and updated.stage == "deliver":
        # A frozen historical finalizer proposed ``deliver``. Publication has
        # already passed the new Release gate, so migrate without creating or
        # claiming a physical effect.
        updated = run.complete_legacy_release()
    return updated


def _rebind_existing_progress(
    paths: NativeRunPaths,
    previous: AgentRunCheckpoint,
    updated: AgentRunCheckpoint,
    *,
    activity: Optional[str] = None,
) -> None:
    tracker = _NativeProgressTracker.existing(paths, previous)
    tracker.rebind(updated, activity=activity)


_NATIVE_SESSION_STOP_NAME = "native-session-stop.json"
_NATIVE_SESSION_STOP_KIND = "autonomous-workshop.native-session-stop"
# The only causes a session stop record may name; neither carries provider text.
_NATIVE_SESSION_STOP_CAUSES = ("usage-limit", "session-ended")
_USAGE_LIMIT_NEED = (
    "The native session stopped at the provider account's usage limit; resume "
    "this run with `workshop resume` after that limit resets."
)


def _clear_native_session_stop(paths: NativeRunPaths) -> None:
    try:
        (paths.host_state / _NATIVE_SESSION_STOP_NAME).unlink()
    except FileNotFoundError:
        pass


def _record_native_session_stop(
    run: AgentRun, paths: NativeRunPaths, *, cause: str
) -> None:
    """Record that this invocation ended while its checkpoint is still active.

    The record binds the exact current checkpoint, so any later checkpoint
    (a resume's adoption, a stage transition) makes it stale. It is
    telemetry for ``workshop status`` (issue #94) and never gate evidence.
    """

    if cause not in _NATIVE_SESSION_STOP_CAUSES:
        raise ContractError("native session stop cause is not recognized")
    checkpoint = run.snapshot()
    if checkpoint.status != "active":
        _clear_native_session_stop(paths)
        return
    _write_private_json(paths.host_state / _NATIVE_SESSION_STOP_NAME, {
        "schema_version": 1,
        "kind": _NATIVE_SESSION_STOP_KIND,
        "product_id": checkpoint.product_id,
        "wish_sha256": checkpoint.wish_sha256,
        "checkpoint_sha256": checkpoint.checkpoint_sha256,
        "cause": cause,
    })


def _current_native_session_stop(
    checkpoint: AgentRunCheckpoint, paths: Optional[NativeRunPaths]
) -> Optional[str]:
    """The recorded cause when this exact active checkpoint has no live session."""

    if paths is None or checkpoint.status != "active":
        return None
    path = paths.host_state / _NATIVE_SESSION_STOP_NAME
    if not path.exists():
        return None
    try:
        record = _read_stable_private_json(
            path, label="native session stop", maximum_bytes=4096
        )
    except WorkshopError:
        return None
    if not (
        record.get("schema_version") == 1
        and record.get("kind") == _NATIVE_SESSION_STOP_KIND
        and record.get("product_id") == checkpoint.product_id
        and record.get("wish_sha256") == checkpoint.wish_sha256
        and record.get("checkpoint_sha256") == checkpoint.checkpoint_sha256
        and record.get("cause") in _NATIVE_SESSION_STOP_CAUSES
    ):
        return None
    return record["cause"]


def _seeded_batch_before_turn(run: AgentRun, checkpoint: AgentRunCheckpoint, *, runner: Any = None) -> bool:
    """ADR 0098: run a seeded run's checks as one host batch before the first
    native Make turn of a checkpoint. True when the batch ran (the caller
    loops again): on a pass the finalizer's proposal is waiting for the
    ordinary gate, and no native turn starts; on a check failure the next
    STAGE.json carries the packet and the native repair turn starts. False
    for every run without a frozen batch and once the batch ran for this
    checkpoint. A harness failure raises, stopping the run."""

    if checkpoint.stage != "make" or checkpoint.effort != "spark":
        return False
    if not seeded_batch_host.batch_due(run.run_root, run.host_state_root, checkpoint.checkpoint_sha256):
        return False
    _remove_agent_outcome(run.run_root)
    seeded_batch_host.run_for_checkpoint(
        run.run_root,
        run.host_state_root,
        checkpoint.checkpoint_sha256,
        checkpoint.round_index,
        runner=runner,
    )
    return True


def _run_native_session(
    run: AgentRun,
    paths: NativeRunPaths,
    *,
    launcher: Optional[NativeSessionLauncher],
    activity_observer: Optional[Callable[[str], None]] = None,
    timing_observer: Optional[WishRunTimingObserver] = None,
) -> tuple[AgentRunCheckpoint, Optional[CodexNativeSessionOutcome], int, str]:
    """Advance native stages; record a visible stop if this invocation ends early.

    The invocation holds the mutation lock, so a previous stop record is
    cleared before any native work. When the invocation then raises while
    the checkpoint is still ``active``, no native session remains live:
    the host records the content-free cause so ``workshop status`` reports
    the run as stopped instead of ``active`` (issue #94).
    """

    _clear_native_session_stop(paths)
    try:
        return _run_native_session_turns(
            run,
            paths,
            launcher=launcher,
            activity_observer=activity_observer,
            timing_observer=timing_observer,
        )
    except BaseException as exc:
        cause = (
            "usage-limit"
            if isinstance(exc, _NativeUsageLimitStop)
            else "session-ended"
        )
        try:
            _record_native_session_stop(run, paths, cause=cause)
        except Exception:
            pass  # Telemetry only; the original failure still propagates.
        raise


def _run_native_session_turns(
    run: AgentRun,
    paths: NativeRunPaths,
    *,
    launcher: Optional[NativeSessionLauncher],
    activity_observer: Optional[Callable[[str], None]] = None,
    timing_observer: Optional[WishRunTimingObserver] = None,
) -> tuple[AgentRunCheckpoint, Optional[CodexNativeSessionOutcome], int, str]:
    """Advance through native stages until complete, wait, or failure."""

    last_session: Optional[CodexNativeSessionOutcome] = None
    turns = 0
    first_method = (
        "resume"
        if _session_status(paths, run.snapshot().manager_id) == "checkpointed"
        else "start"
    )
    action = "resumed" if first_method == "resume" else "started"
    unfinished_returns = 0
    consecutive_unfinished_turns = 0
    consecutive_recoverable_turns = 0
    initial_checkpoint = run.snapshot()
    recoverable_continuation = _v13_operator_resume_recovery(
        paths,
        initial_checkpoint,
        first_method=first_method,
    )
    budget = _load_lifetime_budget(
        paths, initial_checkpoint, initialize=first_method == "start"
    )
    if budget is None:
        budget = _command_budget() if _uses_command_budget(run.snapshot()) else None
    native_turn_limit = (
        MAX_BUDGETED_TURNS if budget is not None else _native_turn_limit(run.snapshot())
    )
    unfinished_stop_armed = _unfinished_return_stop_armed(budget)
    initial_make_boundaries: set[str] = set()
    while isinstance(budget, ProductTokenBudget) or turns < native_turn_limit:
        checkpoint = run.snapshot()
        reasoning_override = _read_reasoning_override(paths, checkpoint)
        if isinstance(budget, ProductTokenBudget):
            _reconcile_token_accounting_need(paths, checkpoint, budget)
        if checkpoint.status in ("waiting", "failed", "complete"):
            return checkpoint, last_session, turns, action
        if checkpoint.stage == "deliver":
            raise TransitionError(
                "legacy Deliver checkpoint must be reconciled before native work"
            )
        if checkpoint.stage == "make":
            # A crash may land after the private rejection head is durable but
            # before its exact unaccepted workspace marker is removed. Reap
            # only that byte-identical marker before deriving the new subject.
            _reconcile_rejected_agent_outcome(run, checkpoint)
        with wish_run_timing_span(
            timing_observer,
            product_id=checkpoint.product_id,
            stage=checkpoint.stage,
            operation="stage.prepare",
        ):
            subject, stage_packet, context = _prepare_stage_input(
                run, checkpoint
            )
        inventor_selection_boundary = (
            stage_packet["inputs"].get("workshop_selection", {}).get("status") == "pending"
        )

        if (
            checkpoint.stage == "release"
            and checkpoint.effort == "spark"
            and not _agent_outcome_exists(run.run_root)
        ):
            # Publishing is a host-owned transport effect, not another native
            # creative stage. Reuse an existing sealed proposal on resume;
            # otherwise package Make's exact output without new assets.
            release_path = run.run_root / "artifacts/release/release.json"
            release = _prepare_spark_publication(run, checkpoint, context["made"])
            release.assert_context(context["made"], context["playtested"])
            proposal = AgentOutcomeProposal(
                checkpoint_sha256=checkpoint.checkpoint_sha256,
                subject_sha256=subject,
                outcome=AgentOutcome(
                    stage="release", status="ready",
                    artifacts=(AgentArtifact("artifacts/release/release.json", _sha256(release_path.read_bytes())),),
                    proposed_transition=context["terminal_transition"],
                ),
            )
            _atomic_private_write(
                run.run_root / _AGENT_OUTCOME_NAME,
                _canonical_json_bytes(proposal.to_dict()) + b"\n",
                mode=0o600,
            )

        if _agent_outcome_exists(run.run_root):
            if inventor_selection_boundary:
                _quarantine_preselection_outcome(run, checkpoint)
                continue
            recovered_progress = _NativeProgressTracker.existing(paths, checkpoint)
            recovered_progress.observe("finalizing")
            try:
                updated = _process_agent_outcome(
                    run,
                    checkpoint,
                    subject_sha256=subject,
                    context=context,
                    timing_observer=timing_observer,
                )
            except WorkshopError:
                recovered_progress.observe("failed")
                raise
            else:
                unfinished_returns = 0
                consecutive_unfinished_turns = 0
                consecutive_recoverable_turns = 0
                recoverable_continuation = False
                _rebind_existing_progress(
                    paths, checkpoint, updated, activity="completed"
                )
                if updated.status in ("waiting", "failed", "complete"):
                    return updated, last_session, turns, action
                continue

        if _seeded_batch_before_turn(run, checkpoint):
            continue
        _remove_agent_outcome(run.run_root)
        method = (
            "resume"
            if _session_status(paths, checkpoint.manager_id) == "checkpointed"
            else "start"
        )
        if budget is not None:
            # Check the clocks before anything records an attempt, so a turn
            # that never runs is never counted as one.
            spent_clock = budget.exhausted(checkpoint.stage)
            if spent_clock is not None:
                raise WorkshopError(
                    budget.exhausted_message(
                        checkpoint.stage, spent_clock, checkpoint.product_id
                    )
                )
        progress = _NativeProgressTracker.begin(paths, checkpoint)
        turn_activity_observer = _combined_activity_observer(
            progress,
            activity_observer,
        )
        launcher_failure: Optional[WorkshopError] = None
        turn_launcher = launcher
        make_proof_boundary = False
        if turn_launcher is None:
            if (
                checkpoint.stage == "make"
                and checkpoint.effort in ("forge", "quest")
                and _phased_deep_capability_path(checkpoint) is not None
            ):
                initial_make_proof_boundary = not _make_proof_ready(
                    paths, checkpoint
                )
                make_proof_boundary = initial_make_proof_boundary
            else:
                initial_make_proof_boundary = (
                    checkpoint.stage == "make"
                    and checkpoint.checkpoint_sha256 not in initial_make_boundaries
                )
            turn_launcher = _native_launcher(
                checkpoint,
                initial_make_proof_boundary=initial_make_proof_boundary,
                recoverable_continuation=recoverable_continuation,
            )
            if initial_make_proof_boundary and not make_proof_boundary:
                initial_make_boundaries.add(checkpoint.checkpoint_sha256)
        if budget is not None:
            if isinstance(budget, ProductTokenBudget) and isinstance(turn_launcher, _CODEX_LAUNCHER_TYPE):
                turn_launcher = _token_budget_launcher(
                    paths, checkpoint, turn_launcher, budget, reasoning_override,
                )
            elif (
                isinstance(budget, ProductTokenBudget)
                and checkpoint.manager_id == CLAUDE_MANAGER_ID
                and getattr(turn_launcher, "manager_id", None) == CLAUDE_MANAGER_ID
            ):
                _meter_claude_turn(paths, checkpoint, turn_launcher, budget)
            else:
                turn_launcher = _budgeted_turn_launcher(
                checkpoint,
                turn_launcher,
                budget.turn_timeout_seconds(checkpoint.stage),
                )
        turn_mark = None if budget is None else budget.started()
        reserved_seconds = None
        if isinstance(budget, LifetimeBudget):
            launcher_ceiling = getattr(turn_launcher, "timeout_seconds", MAX_TURN_SECONDS)
            reserved_seconds = 0 if isinstance(budget, ProductTokenBudget) else (
                # An untimed launcher has no boundary to reserve against, so the
                # step clock alone decides what this turn may hold.
                budget.turn_timeout_seconds(checkpoint.stage)
                if launcher_ceiling is None
                else min(budget.turn_timeout_seconds(checkpoint.stage), launcher_ceiling)
            )
            budget.reserve(checkpoint.stage, reserved_seconds)
            _save_lifetime_budget(paths, checkpoint, budget)
        try:
            with wish_run_timing_span(
                timing_observer,
                product_id=checkpoint.product_id,
                stage=checkpoint.stage,
                operation="session.%s" % method,
            ):
                last_session = _launcher_call(
                    turn_launcher,
                    method,
                    checkpoint=checkpoint,
                    paths=paths,
                    unfinished_returns=unfinished_returns,
                    unfinished_stop_armed=unfinished_stop_armed,
                    recoverable_continuation=recoverable_continuation,
                    make_proof_boundary=make_proof_boundary,
                    inventor_selection_boundary=inventor_selection_boundary,
                    activity_observer=turn_activity_observer,
                )
        except WorkshopError as exc:
            # The finalizer is an exact filesystem protocol, independent of the
            # Codex event-stream terminal signal.  A provider timeout or a
            # lingering/failed launcher may happen after the current proposal
            # was atomically written.  Count that launched turn and allow only
            # the normal checkpoint-bound reader and host gate below to decide
            # whether its exact bytes can advance.  No message or launcher
            # status is treated as gate evidence.
            launcher_failure = exc
            progress.observe("failed")
        except (KeyboardInterrupt, SystemExit):
            # The launcher has already terminated and reaped its dedicated
            # process session. Preserve truthful host telemetry before the
            # operator interruption propagates; a later explicit resume owns
            # any continuation.
            progress.observe("failed")
            raise
        else:
            progress.observe("finalizing")
        finally:
            if isinstance(budget, LifetimeBudget) and reserved_seconds is not None:
                budget.settle(checkpoint.stage, reserved_seconds, max(0, budget.started() - turn_mark))
                _save_lifetime_budget(paths, checkpoint, budget)
        try:
            _record_native_token_usage(
                paths,
                checkpoint,
                (
                    _native_session_token_usage(last_session)
                    if launcher_failure is None
                    else None
                ),
            )
        except (OSError, WorkshopError):
            # Token telemetry is best-effort and never a lifecycle gate.
            pass
        turns += 1
        if isinstance(budget, ProductTokenBudget):
            _reconcile_token_accounting_need(paths, checkpoint, budget)
        if budget is not None and turn_mark is not None and not isinstance(budget, LifetimeBudget):
            budget.spend_since(checkpoint.stage, turn_mark)
        if inventor_selection_boundary:
            if _agent_outcome_exists(run.run_root):
                _quarantine_preselection_outcome(run, checkpoint)
            selected, unused_feedback = _workshop_inventor_selection(run, checkpoint, context["roster"])
            if selected is not None:
                unfinished_returns = 0
                recoverable_continuation = False
                consecutive_unfinished_turns = 0
                consecutive_recoverable_turns = 0
                continue
        if not _agent_outcome_exists(run.run_root):
            # A normal native turn may end before the active Goal reaches its
            # finalizer. Continue the exact checkpointed session under the same
            # immutable stage subject and shared turn budget. This is not gate
            # evidence and creates no attempt; it merely avoids requiring an
            # operator to issue `workshop resume` between ordinary agent turns.
            if (
                launcher_failure is None
                and _session_status(paths, checkpoint.manager_id) == "checkpointed"
            ):
                consecutive_recoverable_turns = 0
                recoverable_continuation = False
                consecutive_unfinished_turns += 1
                if unfinished_stop_armed and (
                    consecutive_unfinished_turns
                    >= _MAX_CONSECUTIVE_UNFINISHED_NATIVE_TURNS
                ):
                    progress.observe("failed")
                    raise WorkshopError(
                        "native %s session returned without agent-outcome.json "
                        "for %d consecutive turns; the exact session remains "
                        "checkpointed and resumable with `workshop resume %s`"
                        % (
                            manager_spec(checkpoint.manager_id).display_name,
                            _MAX_CONSECUTIVE_UNFINISHED_NATIVE_TURNS,
                            checkpoint.product_id,
                        )
                    )
                unfinished_returns = consecutive_unfinished_turns
                continue
            consecutive_unfinished_turns = 0
            progress.observe("failed")
            if isinstance(launcher_failure, _RecoverableNativeTurn):
                # A timeout or recognized provider disconnect is safe to
                # continue only when the host has already persisted the exact
                # native session identity.  The unchanged STAGE.json subject,
                # one mutation lock, and the normal turn budget remain in
                # force.  An interruption before thread binding fails closed
                # rather than creating a second root session automatically.
                if _session_status(paths, checkpoint.manager_id) == "checkpointed":
                    consecutive_recoverable_turns += 1
                    if budget is None and (
                        consecutive_recoverable_turns
                        >= _MAX_CONSECUTIVE_RECOVERABLE_NATIVE_TURNS
                    ):
                        raise WorkshopError(
                            "native %s session did not complete for %d "
                            "consecutive recoverable turns; the exact session "
                            "remains checkpointed and resumable with "
                            "`workshop resume %s`"
                            % (
                                manager_spec(
                                    checkpoint.manager_id
                                ).display_name,
                                _MAX_CONSECUTIVE_RECOVERABLE_NATIVE_TURNS,
                                checkpoint.product_id,
                            )
                        )
                    if isinstance(budget, ProductTokenBudget) or turns < native_turn_limit:
                        time.sleep(
                            _recoverable_native_turn_backoff_seconds(
                                checkpoint,
                                min(turns, _MAX_NATIVE_TURNS - 1),
                            )
                        )
                    recoverable_continuation = True
                    continue
            if launcher_failure is not None:
                raise launcher_failure
            raise WorkshopError(
                "native %s session returned without agent-outcome.json"
                % manager_spec(checkpoint.manager_id).display_name
            )
        try:
            updated = _process_agent_outcome(
                run,
                checkpoint,
                subject_sha256=subject,
                context=context,
                timing_observer=timing_observer,
            )
        except WorkshopError:
            progress.observe("failed")
            raise
        unfinished_returns = 0
        consecutive_unfinished_turns = 0
        consecutive_recoverable_turns = 0
        recoverable_continuation = False
        progress.rebind(updated, activity="completed")
        if updated.status in ("waiting", "failed", "complete"):
            return updated, last_session, turns, action
    if budget is not None:
        # The clocks, not this backstop, normally end a budgeted command; say
        # what actually happened rather than blaming a clock with time left.
        snapshot = run.snapshot()
        raise WorkshopError(
            "native %s session took %d turns without finishing a stage; the "
            "exact session remains checkpointed and resumable with "
            "`workshop resume %s`"
            % (
                manager_spec(snapshot.manager_id).display_name,
                native_turn_limit,
                snapshot.product_id,
            )
        )
    raise WorkshopError("native product run exhausted its bounded native-turn budget")


def _session_status(
    paths: NativeRunPaths,
    manager_id: str = DEFAULT_MANAGER_ID,
) -> str:
    runtime = manager_spec(manager_id)
    checkpoint = paths.host_state / runtime.session_checkpoint_name
    if not checkpoint.exists() and not checkpoint.is_symlink():
        return "not-started"
    try:
        identity = checkpoint.lstat()
    except OSError as exc:
        raise StateConflict(
            "native %s session checkpoint is unavailable" % runtime.display_name
        ) from exc
    if (
        checkpoint.is_symlink()
        or not stat.S_ISREG(identity.st_mode)
        or stat.S_IMODE(identity.st_mode) != 0o600
    ):
        raise StateConflict(
            "native %s session checkpoint is not a private file" % runtime.display_name
        )
    return "checkpointed"


def _native_progress_receipt(
    paths: Optional[NativeRunPaths],
    checkpoint: AgentRunCheckpoint,
    *,
    fallback_turns: int,
) -> tuple[Mapping[str, Any], int]:
    """Return only exact-bound metadata; invalid telemetry is simply hidden."""

    if paths is None:
        return {"status": "unavailable"}, fallback_turns
    progress = trusted_native_progress(
        paths.host_state / NATIVE_PROGRESS_FILENAME,
        product_id=checkpoint.product_id,
        wish_sha256=checkpoint.wish_sha256,
        checkpoint_sha256=checkpoint.checkpoint_sha256,
        checkpoint_stage=checkpoint.stage,
    )
    if progress is None:
        return {"status": "unavailable"}, fallback_turns
    try:
        return progress.public_view(), progress.native_turns
    except WorkshopError:
        return {"status": "unavailable"}, fallback_turns


def _draft_publication_intent_state(
    paths: NativeRunPaths, receipt: Receipt
) -> Optional[str]:
    """Return an exact draft's durable publish state without mutating its ledger."""

    ledger_path = paths.host_state / "factory-effects.sqlite3"
    if not ledger_path.exists() and not ledger_path.is_symlink():
        return None
    product_id = receipt.details.get("product_id")
    if not isinstance(product_id, str) or not product_id:
        raise StateConflict("Factory draft receipt lacks its Workshop product id")
    intent = EffectLedger.inspect_latest(
        ledger_path,
        product_id,
        "factory-publish",
    )
    if intent is None:
        return None
    details = receipt.details
    if (
        intent.pack_sha256 != receipt.payload_sha256
        or intent.product_artifact_sha256 != receipt.artifact_sha256
        or intent.release_sha256 != details.get("release_sha256")
        or intent.playtest_evidence_sha256
        != details.get("playtest_evidence_sha256")
        or intent.handoff_artifact_sha256
        != details.get("handoff_artifact_sha256")
        or intent.request.get("product_page_sha256")
        != details.get("product_page_sha256")
        or intent.request.get("manual_sha256") != details.get("manual_sha256")
        or intent.request.get("publication_mode") != details.get("publication_mode")
        or intent.request.get("publication_anchor_sha256") != details.get("publication_anchor_sha256")
    ):
        raise StateConflict(
            "Factory publication intent belongs to different Release bytes"
        )
    return intent.state


_INSPECTION_PROGRESS_SNAPSHOT_FILENAME = "inspection-progress-snapshot.json"


def _inspection_cache_measurement_count(paths: NativeRunPaths) -> int:
    """Count durable geometry-inspection measurements on disk (ADR 0050 #47).

    The count itself carries no geometry content; it is only ever compared to
    an earlier count to notice that an inspection is still converging.
    """

    cache_dir = paths.workspace / "product" / "cad" / "__cadgen__" / "inspection-v2"
    try:
        entries = list(cache_dir.iterdir())
    except OSError:
        return 0
    return sum(1 for entry in entries if entry.suffix == ".json" and entry.is_file())


def _read_inspection_progress_snapshot(
    paths: NativeRunPaths, product_id: str
) -> Optional[int]:
    path = paths.host_state / _INSPECTION_PROGRESS_SNAPSHOT_FILENAME
    try:
        snapshot = _read_stable_private_json(
            path, label="inspection progress snapshot", maximum_bytes=4096
        )
    except WorkshopError:
        return None
    if snapshot.get("product_id") != product_id:
        return None
    count = snapshot.get("count")
    return count if isinstance(count, int) and count >= 0 else None


def _write_inspection_progress_snapshot(
    paths: NativeRunPaths, product_id: str, count: int
) -> None:
    _write_private_json(
        paths.host_state / _INSPECTION_PROGRESS_SNAPSHOT_FILENAME,
        {"product_id": product_id, "count": count},
    )


def _diagnosed_provider_failure_category(
    checkpoint: AgentRunCheckpoint, paths: NativeRunPaths
) -> Optional[str]:
    """The ADR 0050 diagnosis category of this run's last provider failure, if any."""

    try:
        diagnosis = _read_stable_private_json(
            paths.host_state / CODEX_FAILURE_DIAGNOSTIC_FILENAME,
            label="codex turn failure diagnostic",
            maximum_bytes=MAX_CODEX_FAILURE_DIAGNOSTIC_BYTES,
        )
    except WorkshopError:
        return None
    if not (
        diagnosis.get("schema_version") == 2
        and diagnosis.get("kind") == CODEX_FAILURE_DIAGNOSTIC_KIND
        and diagnosis.get("product_id") == checkpoint.product_id
        and diagnosis.get("wish_sha256") == checkpoint.wish_sha256
    ):
        return None
    detail = diagnosis.get("diagnostic")
    terminal_error = detail.get("terminal_error") if isinstance(detail, Mapping) else None
    category = (
        terminal_error.get("category") if isinstance(terminal_error, Mapping) else None
    )
    return category if isinstance(category, str) else None


def _budget_stop_is_current(lifetime_budget: Optional[Mapping[str, Any]]) -> bool:
    """Whether the recorded budget stop still binds after any later cap raise.

    The host keeps ``token-budget-stop.json`` after a resume raises the cap,
    so a "limit reached" record is current only while observed usage is at
    or over the current limit (issue #94). An accounting stop, or one whose
    usage cannot be compared, stays current.
    """

    if lifetime_budget is None or not lifetime_budget.get("last_stop_reason"):
        return False
    if lifetime_budget["last_stop_reason"] != "product token limit reached":
        return True
    used = lifetime_budget.get("used_tokens")
    limit = lifetime_budget.get("limit_tokens")
    if type(used) is not int or type(limit) is not int:
        return True
    return used >= limit


def _native_stop_category(
    checkpoint: AgentRunCheckpoint,
    *,
    paths: Optional[NativeRunPaths],
    action: str,
    lifetime_budget: Optional[Mapping[str, Any]],
) -> str:
    """Bounded, content-free cause for why a non-complete run is not running.

    This is telemetry derived from the host's own existing diagnosis (ADR
    0050), budget and gate state. It carries no provider text, and per ADR
    0050 it cannot advance a stage, alter a gate or authorize an effect.
    """

    if checkpoint.status == "failed":
        # The only sites that ever set checkpoint.status = "failed" are
        # deterministic host-gate exhaustion (the isolated CAD gate's
        # consecutive-rejection limit, and the legacy-release upgrade and
        # final CAD guard gates in Release).
        return "gate-refusal"
    budget_current = _budget_stop_is_current(lifetime_budget)
    if (
        budget_current
        and lifetime_budget.get("last_stop_reason") == "product token limit reached"
    ):
        # A reached cap blocks every resume until it is raised, whatever
        # else also stopped the last invocation.
        return "budget"
    session_stop = _current_native_session_stop(checkpoint, paths)
    if session_stop == "usage-limit":
        # This exact checkpoint's last invocation ended at the provider's
        # account usage limit; that newer cause outranks an older record.
        return "usage-limit"
    if budget_current:
        return "budget"
    if paths is None:
        return "unclassified"
    diagnosed = _diagnosed_provider_failure_category(checkpoint, paths)
    if diagnosed == "provider-transport":
        return "transport"
    if diagnosed == "rate-limit" and session_stop is not None:
        # Codex's ADR 0050 diagnosis survives later turns, so it names the
        # stop only when this exact checkpoint's invocation has ended.
        return "usage-limit"
    previous_count = _read_inspection_progress_snapshot(paths, checkpoint.product_id)
    current_count = _inspection_cache_measurement_count(paths)
    if action not in ("inspected", "inspected-terminal"):
        # A plain status read stays read-only; only a resume that actually
        # ran (or attempted to run) a session advances the snapshot.
        _write_inspection_progress_snapshot(
            paths, checkpoint.product_id, current_count
        )
    if previous_count is not None and current_count > previous_count:
        return "inspection-in-progress"
    return "unclassified"


def _native_receipt(
    checkpoint: AgentRunCheckpoint,
    *,
    paths: Optional[NativeRunPaths] = None,
    session: Optional[CodexNativeSessionOutcome] = None,
    action: str,
    turns: int = 0,
) -> dict[str, Any]:
    progress, durable_turns = _native_progress_receipt(
        paths, checkpoint, fallback_turns=turns
    )
    publication: dict[str, Any] = {
        "status": "not-created",
        "requested": True,
        "required": True,
        "reason": (
            "Release is incomplete until Factory publication has authenticated "
            "public readback. Credentials remain outside the native session."
        ),
    }
    needs: list[str] = list(checkpoint.needs)
    rounds = _playtest_score_history(paths.host_state) if paths is not None else []
    likeness_acceptances = (
        _likeness_acceptance_history(paths.host_state) if paths is not None else []
    )
    component_acceptances = (
        _component_acceptance_history(paths.host_state) if paths is not None else []
    )
    interfaces = _interface_history(paths.host_state) if paths is not None else []
    reference_conflicts = (
        _reference_conflict_history(paths.host_state) if paths is not None else []
    )
    guides = _guide_history(paths.host_state) if paths is not None else []
    print_sheets = _print_sheet_history(paths.host_state) if paths is not None else []
    kit_tree = _kit_tree_history(paths.host_state) if paths is not None else []
    kit_manual = _kit_manual_history(paths.host_state) if paths is not None else []
    power = _power_history(paths.host_state) if paths is not None else []
    bought_model = _bought_model_history(paths.host_state) if paths is not None else []
    contract_amendments = (
        _contract_amendment_history(paths.host_state) if paths is not None else []
    )
    # ADR 0085: the in-run Contract Amendments follow the camera amendments,
    # and the owner's amendments on resume (issue #100) follow those.
    if paths is not None:
        contract_amendments = contract_amendments + _run_contract_amendments(
            paths, checkpoint.wish_sha256
        ) + _owner_contract_amendments(paths.host_state)
    # Issue #88: every Blocked Report, read from the run's own ledgers so a
    # run that stopped before Make acceptance still lists them.
    blocked_reports = run_blocked_reports(paths.workspace) if paths is not None else []
    local_release_run = False
    if paths is not None:
        try:
            local_release_run = _local_release_only_at(
                paths, checkpoint.product_id
            )
        except WorkshopError:
            local_release_run = False
    if local_release_run:
        # A --no-publish run never creates a Factory effect, so there is no
        # receipt, ledger or retry condition to report. Say exactly that
        # instead of describing an absent publication as incomplete.
        publication = {
            "status": UNRELEASED_PUBLICATION_STATUS,
            "requested": False,
            "required": False,
            "verified": False,
            "reason": (
                "This run was started with --no-publish. Its Release is sealed "
                "locally as an unreleased toy and no Factory effect exists. "
                "Run 'workshop publish' on it to list these exact bytes."
            ),
        }
        if checkpoint.stage == "release" and checkpoint.status == "complete":
            # Name where the archive landed: for this run it is the whole
            # deliverable and the next correction's input. A projection that
            # never completed is reported, not raised; the sealed Release is
            # unaffected either way.
            try:
                effect_run = _open_budgeted_agent_run(paths)
                verified = _existing_release_for_promotion(effect_run, checkpoint)
                projection = _read_public_example_projection(
                    effect_run, verified.release
                )
            except WorkshopError:
                pass
            else:
                publication["public_example"] = dict(projection)
        ledger = paths.host_state / "factory-effects.sqlite3"
        if ledger.exists() or ledger.is_symlink():
            # `workshop publish` restores the restriction when it does not
            # finish, but a sent publication is an effect all the same.
            try:
                intent = EffectLedger.inspect_latest(
                    ledger, checkpoint.product_id, "factory-publish"
                )
            except WorkshopError:
                intent = None
            if intent is not None and intent.state in ("sending", "unknown"):
                publication = {
                    "status": "unknown",
                    "requested": True,
                    "required": False,
                    "verified": False,
                    "reason": _FACTORY_PUBLICATION_PENDING_REASON,
                }
    elif paths is not None:
        if checkpoint.stage == "release" and checkpoint.status == "waiting":
            wait_run = _open_budgeted_agent_run(paths)
            effect_wait = _read_release_effect_wait(wait_run, checkpoint)
            if effect_wait is not None:
                if effect_wait["need"] not in needs:
                    needs.append(effect_wait["need"])
                publication["reason"] = effect_wait["need"]
        effect = paths.host_state / "release-effect.json"
        if (
            (effect.exists() or effect.is_symlink())
            and checkpoint.stage == "release"
            and checkpoint.status == "waiting"
        ):
            # The locally valid proposal has not passed its Release gate yet,
            # so its release artifact is intentionally not an accepted stage
            # binding. The durable Factory ledger will reconcile on resume.
            publication.update(
                {
                    "status": "unknown",
                    "verified": False,
                }
            )
        elif effect.exists() or effect.is_symlink():
            effect_run = _open_budgeted_agent_run(paths)
            observed_checkpoint = effect_run.snapshot()
            if observed_checkpoint.checkpoint_sha256 != checkpoint.checkpoint_sha256:
                raise StateConflict("Release status raced a checkpoint update")
            verified = _existing_release_for_promotion(
                effect_run, observed_checkpoint
            )
            try:
                receipt = _read_release_effect(effect_run, verified.release)
            except WorkshopError:
                publication = {
                    "status": "unavailable",
                    "requested": True,
                    "required": True,
                    "verified": False,
                    "reason": (
                        "Required Factory publication state could not be verified; "
                        "Release remains incomplete."
                    ),
                }
            else:
                if receipt is None:  # pragma: no cover - effect path exists above
                    raise StateConflict("Release effect checkpoint is unavailable")
                publication = {
                    "status": (
                        "public" if receipt.is_verified_public else "draft"
                    ),
                    "requested": True,
                    "required": True,
                    "page_url": receipt.details.get("page_url"),
                    "manual_url": receipt.details.get("manual_url"),
                    "publication_mode": receipt.details.get("publication_mode"),
                    "publication_anchor_url": receipt.details.get("publication_anchor_url"),
                    "publication_anchor_readback_sha256": receipt.details.get("publication_anchor_readback_sha256"),
                    "cover_url": receipt.details.get("cover_url"),
                    "handoff_transport": receipt.details.get("handoff_transport"),
                    "occurrence_count": receipt.details.get("occurrence_count"),
                    "part_colors": receipt.details.get("part_colors"),
                    "cover_render_sha256": receipt.details.get("cover_render_sha256"),
                    "verified": True,
                }
                if receipt.is_verified_public:
                    publication["public_example"] = dict(
                        _read_public_example_projection(
                            effect_run, verified.release
                        )
                    )
                elif receipt.is_verified_draft:
                    try:
                        publish_state = _draft_publication_intent_state(
                            paths, receipt
                        )
                    except WorkshopError:
                        publication = {
                            "status": "unavailable",
                            "requested": True,
                            "required": True,
                            "verified": False,
                            "reason": (
                                "Required Factory publication state could not "
                                "be verified; Release remains incomplete."
                            ),
                        }
                    else:
                        if publish_state in ("sending", "unknown"):
                            publication = {
                                "status": "unknown",
                                "requested": True,
                                "required": True,
                                "verified": False,
                                "reason": _FACTORY_PUBLICATION_PENDING_REASON,
                            }
        else:
            ledger = paths.host_state / "factory-effects.sqlite3"
            if ledger.exists() or ledger.is_symlink():
                # A durable effect intent without a verified receipt may have
                # reached Factory. Report uncertainty and let the adapter's
                # authenticated reconciliation decide; never call absence
                # "not-created" or imply that a retry is safe.
                publication = {
                    "status": "unknown",
                    "requested": True,
                    "required": True,
                    "verified": False,
                    "reason": (
                        "Factory effect state requires authenticated "
                        "reconciliation and will not be blindly retried."
                    ),
                }
            elif (
                checkpoint.stage == "deliver"
                and checkpoint.status in ("active", "waiting", "complete")
            ):
                # Credential discovery is a local, read-only host operation.
                # Revalidate the exact accepted Release to recover its selected
                # Inventor, then report a useful retry condition without
                # creating an effect intent or weakening local Release.
                effect_run = _open_budgeted_agent_run(paths)
                verified = _existing_release_for_promotion(effect_run, checkpoint)
                try:
                    _factory_credentials(verified.inventor_id)
                except ContractError:
                    publication["reason"] = _FACTORY_CREDENTIALS_NEED
                    if _FACTORY_CREDENTIALS_NEED not in needs:
                        needs.append(_FACTORY_CREDENTIALS_NEED)
                else:
                    publication["reason"] = (
                        "No verified public Factory receipt exists; resume this "
                        "run to reconcile or retry required publication."
                    )
    visible_stage = "release" if checkpoint.stage == "deliver" else checkpoint.stage
    visible_status = checkpoint.status
    if checkpoint.stage == "deliver":
        # Historical Deliver checkpoints stay readable, but neither a public
        # page nor an old fulfillment status proves today's PDF + print-ready
        # terminal Release contract. An eligible run is migrated explicitly
        # during resume; until then it is never reported as complete.
        visible_status = "waiting"
        if _LEGACY_RELEASE_UPGRADE_NEED not in needs:
            needs.append(_LEGACY_RELEASE_UPGRADE_NEED)
    lifetime_budget = None
    if paths is not None and any(p in checkpoint.input_sha256s for p in (LIFETIME_BUDGETS_CAPABILITY_PATH, TURN_BUDGETS_CAPABILITY_PATH, TOKEN_BUDGET_CAPABILITY_PATH)):
        try:
            loaded_budget = _load_lifetime_budget(paths, checkpoint)
            lifetime_budget = (
                {"status": "available", "scope": "product-tokens" if isinstance(loaded_budget, ProductTokenBudget) else "lifetime-native-turns" if isinstance(loaded_budget, LifetimeTurnBudget) else "lifetime-native-execution", **loaded_budget.to_dict()}
                if loaded_budget is not None else None
            )
            stop_path = paths.host_state / "token-budget-stop.json"
            if isinstance(loaded_budget, ProductTokenBudget) and stop_path.exists():
                stop = _read_stable_private_json(stop_path, label="token budget stop", maximum_bytes=4096)
                if stop.get("product_id") != checkpoint.product_id or stop.get("reason") not in (
                    "product token limit reached", "native token usage unavailable or inconsistent"
                ):
                    raise StateConflict("invalid token budget stop record")
                lifetime_budget["last_stop_reason"] = stop["reason"]
        except WorkshopError:
            lifetime_budget = {"status": "unavailable", "scope": "lifetime-native-execution"}
    if (
        visible_status == "active"
        and _current_native_session_stop(checkpoint, paths) is not None
    ):
        # The last invocation for this exact checkpoint ended without a live
        # native session; the run waits for an operator resume (issue #94).
        visible_status = "waiting"
    stop_category = (
        _native_stop_category(
            checkpoint, paths=paths, action=action, lifetime_budget=lifetime_budget
        )
        if visible_status != "complete"
        else None
    )
    if stop_category == "usage-limit" and _USAGE_LIMIT_NEED not in needs:
        needs.append(_USAGE_LIMIT_NEED)
    receipt: dict[str, Any] = {
        "schema_version": 1,
        "kind": "native-agent-run",
        "rounds": rounds,
        "likeness_acceptances": likeness_acceptances,
        "component_acceptances": component_acceptances,
        "interfaces": interfaces,
        "reference_conflicts": reference_conflicts,
        "contract_amendments": contract_amendments,
        "blocked_reports": blocked_reports,
        "product_id": checkpoint.product_id,
        "status": visible_status,
        "stage": visible_stage,
        "revision": checkpoint.revision,
        "round": checkpoint.round_index,
        "max_rounds": checkpoint.max_rounds,
        "wish_sha256": checkpoint.wish_sha256,
        "checkpoint_sha256": checkpoint.checkpoint_sha256,
        "agent_instructions_sha256": materialized_agent_instructions_sha256(
            checkpoint
        ),
        "invalidated_stages": list(checkpoint.invalidated_stages),
        "action": action,
        "native_turns": durable_turns,
        "progress": progress,
        "publication": publication,
        **({"budget": lifetime_budget} if lifetime_budget is not None else {}),
        **({"stop_category": stop_category} if stop_category is not None else {}),
        "tokens": (
            _native_token_summary(paths, checkpoint)
            if paths is not None
            else {
                "schema_version": 2,
                "kind": "autonomous-workshop.native-token-summary",
                "status": "unavailable",
                "reason": "Host token state was not provided.",
            }
        ),
    }
    if guides:
        # ADR 0089: the Guide Image account, only in a run that sealed one.
        receipt["guides"] = guides
    if print_sheets:
        # ADR 0091: the Print Sheets Make delivered, only for a toy with any.
        receipt["print_sheets"] = print_sheets
    if kit_tree:
        # ADR 0092: the kit's Assembly Tree gates, only for a schema 7 toy.
        receipt["kit_tree"] = kit_tree[0]
    if kit_manual:
        # ADR 0092 decision 9: the kit's Manual, only for a schema 7 toy.
        receipt["kit_manual"] = kit_manual[0]
    if power:
        # ADR 0095: the powered toy's circuit and its power report.
        receipt["power"] = power[0]
    if bought_model:
        # ADR 0095 (2026-11-01): the Bought Parts drawn into the model and
        # the electrical pictures, only for a run whose catalogue models them.
        receipt["bought_model"] = bought_model[0]
    seed = _sealed_seed(paths.workspace, checkpoint.wish_sha256) if paths is not None else None
    if seed is not None:
        # ADR 0096: the Approved Proof this run was seeded from, and every
        # Component the accepted Make delivered other than the approved one.
        receipt["seed"] = seed
        receipt["seed_deviations"] = _seed_deviation_history(paths.host_state)
        seeded_batch_runs = _seeded_batch_history(paths.host_state)
        if seeded_batch_runs:
            # ADR 0098: the host ran this seeded Make's checks as one batch.
            receipt["seeded_batch"] = seeded_batch_runs[0]
    if paths is not None:
        refusals = _boundary_refusals(paths.host_state)
        if refusals:
            # ADR 0096 pilot (B7, B8): what the guard refused at the run
            # boundary, reported rather than left in host state.
            receipt["boundary_refusals"] = {"count": len(refusals), "recent": refusals[-5:]}
    if checkpoint.effort is not None:
        receipt["workflow"] = checkpoint.effort
    receipt["agent"] = checkpoint.manager_id
    if checkpoint.manager_model is not None:
        receipt["model"] = checkpoint.manager_model
    if checkpoint.manager_reasoning_effort is not None:
        receipt["effort"] = checkpoint.manager_reasoning_effort
    if paths is not None:
        reasoning_override = _read_reasoning_override(paths, checkpoint)
        if reasoning_override is not None:
            receipt["initial_effort"] = reasoning_override["binding"]["initial_effort"]
            receipt["effort"] = reasoning_override["changes"][-1]["effort"]
    if needs:
        receipt["needs"] = list(needs)
    if session is not None:
        receipt["session"] = session.to_dict()
    return receipt


def _prune_empty_make_product_directories(
    run_root: Path, checkpoint: AgentRunCheckpoint
) -> None:
    """Remove only byte-free Make residue while no native session is running.

    Older materialized finalizers require every empty directory to be removed
    but may run in a sandbox that permits file unlink and denies directory
    unlink.  The trusted host owns the run lock here, follows no links, and
    never removes files or the product root itself.
    """

    if checkpoint.stage != "make" or checkpoint.round_index < 1:
        return
    root = Path(run_root)
    product_root = (
        root
        / "artifacts"
        / "make"
        / ("r%04d" % checkpoint.round_index)
        / "product"
    )
    try:
        root_identity = root.lstat()
        product_identity = product_root.lstat()
    except FileNotFoundError:
        return
    except OSError as exc:
        raise StateConflict("Make product tree is unavailable for host cleanup") from exc
    if (
        not root.is_absolute()
        or root.is_symlink()
        or not stat.S_ISDIR(root_identity.st_mode)
        or product_root.is_symlink()
        or not stat.S_ISDIR(product_identity.st_mode)
    ):
        raise StateConflict("Make product tree is unsafe for host cleanup")
    try:
        if product_root.resolve(strict=True) != product_root:
            raise StateConflict("Make product tree is unsafe for host cleanup")
    except OSError as exc:
        raise StateConflict("Make product tree is unavailable for host cleanup") from exc

    for directory, _, _ in os.walk(
        str(product_root), topdown=False, followlinks=False
    ):
        candidate = Path(directory)
        if candidate == product_root:
            continue
        try:
            identity = candidate.lstat()
        except FileNotFoundError:
            continue
        except OSError as exc:
            raise StateConflict(
                "Make product tree changed during host cleanup"
            ) from exc
        if candidate.is_symlink() or not stat.S_ISDIR(identity.st_mode):
            continue
        try:
            candidate.rmdir()
        except OSError:
            # Non-empty, protected, or concurrently changed directories stay
            # untouched for the finalizer and exact-file gate to inspect.
            continue


def _reject_grid_keepalive_wish_start() -> None:
    service_name = os.environ.get("XPC_SERVICE_NAME", "")
    if service_name.startswith("grid.serve."):
        raise StateConflict(
            "refusing to create a new Wish from Grid's persistent-service "
            "launcher %r; Workshop Wish commands are finite jobs, so run this "
            "command with Grid's bounded one-shot runner instead of service start"
            % service_name
        )


def _seed_start_inputs(
    wish: Wish,
    seed_source: Optional[Path],
    selected_effort: Any,
    revision_snapshot: Optional[bytes],
) -> tuple[Optional[dict], Optional[dict]]:
    """``(frozen seed, seed files)`` for a run seeded from an Approved Proof
    (ADR 0096), or ``(None, None)``. The host validates the directory itself
    against the sealed contract and the Wish's recorded seed; the CLI's
    earlier check is a courtesy, never the authority."""

    from workshop.wish.seed import contract_geometry_ids, seed_contract_sha256, seed_files, validate_seed

    context = wish.context
    recorded = context.get("seed")
    contract = context.get("design_contract")
    if seed_source is None:
        if recorded is not None:
            raise ContractError("the Wish records a seed but no --seed-source was given")
        if isinstance(contract, Mapping) and contract.get("shape") == "approved-proof":
            raise ContractError("a schema 11 contract seals only with --seed-source")
        return None, None
    if not isinstance(contract, Mapping):
        raise ContractError("--seed-source needs a Design Contract")
    if selected_effort is not None and selected_effort.name != "spark":
        raise ContractError("--seed-source runs only the spark workflow")
    if not isinstance(recorded, Mapping) or set(recorded) != {
        "approval_sha256", "manifest_sha256", "contract_sha256", "approved_by", "date",
    }:
        raise ContractError("the Wish does not record the seed it is started from")
    if revision_snapshot is None and seed_contract_sha256(wish.objective) != recorded["contract_sha256"]:
        raise ContractError("the seed was approved for another contract than the sealed objective")
    # ADR 0098 (owner decision 2): only a new launch reaches here. A seed
    # sealed without its check inputs is refused, naming them and the
    # re-seal path; a resume never revalidates the seed directory.
    seed = validate_seed(Path(seed_source), contract_geometry_ids(contract), recorded["contract_sha256"],
                         contract)
    if seed.frozen() != {key: recorded[key] for key in ("approval_sha256", "manifest_sha256")}:
        raise ContractError("the seed directory is not the one the Wish records")
    if (seed.approved_by, seed.date) != (recorded["approved_by"], recorded["date"]):
        raise ContractError("the seed directory is not the one the Wish records")
    # The seeded batch tool this run's checks run with, frozen with the seed.
    # ADR 0102: and a visible seed deviation is reviewed against the
    # Approved Proof's render, never against a Reference Image.
    frozen = {**seed.frozen(), "batch": {"tool_sha256": seeded_batch_module_sha256()},
              "review": SEED_REVIEW_APPROVED_PROOF}
    return frozen, seed_files(seed, Path(seed_source))


def start_native_run(
    wish: Wish,
    *,
    effort: Optional[str] = None,
    manager_id: Optional[str] = None,
    manager_model: Optional[str] = None,
    manager_reasoning_effort: Optional[str] = None,
    publish_requested: Optional[bool] = None,
    github_publish_requested: bool = False,
    local_release_only: bool = False,
    max_rounds: int = 4,
    max_tokens: int = DEFAULT_PRODUCT_TOKENS,
    turn_seconds: Optional[int] = None,
    turn_untimed: bool = False,
    check_motion: bool = False,
    carry_unchanged: bool = False,
    wish_reference_files: Optional[Mapping[str, bytes]] = None,
    revision_snapshot: Optional[bytes] = None,
    activity_observer: Optional[Callable[[str], None]] = None,
    timing_observer: Optional[WishRunTimingObserver] = None,
    seed_source: Optional[Path] = None,
) -> Mapping[str, Any]:
    """Persist one Wish and immediately start its whole-run native session.

    ``effort`` freezes one selectable route for a new run. ``None`` retains the
    schema-v3 lifecycle only for source-compatible programmatic callers; the
    public CLI always passes its named default.

    ``manager_id``, ``manager_model``, and ``manager_reasoning_effort`` freeze
    the native Manager runtime. ``None`` selects each Manager's current default.

    An ``inventor_id`` in the immutable Wish context pins that exact Inventor
    by narrowing the materialized native roster to it. Without one, the full
    eligible roster is materialized and the native Manager chooses the match.

    ``publish_requested`` is a source-compatibility shim for callers of the
    former optional-publication API. Release publication is now mandatory, so
    either legacy boolean has the same terminal behavior and the CLI no longer
    exposes the choice.

    ``github_publish_requested`` grants prospective authority to commit and
    push the sanitized public snapshot after verified Factory readback. It is
    false by default and frozen for the run.

    ``local_release_only`` withholds every Factory effect from this run. Make
    and Release still run and seal exactly as usual, but Release performs no
    authenticated publication and projects the toy directory with
    ``unreleased`` publication status instead. It is frozen when the run is
    created: a resume can neither add it nor drop it, so a run can never
    publish a toy the operator asked to keep local. ``workshop fix`` accepts
    such a toy as a correction source, which is what makes a chain of
    single-change corrections publishable only at its end.

    ``max_rounds`` freezes the Invent-Make-Playtest round budget (1-100). Every
    Make revision request and every Playtest ``improve`` verdict spends one
    round, so a mechanism-heavy Wish may need more than the default four.

    ``turn_seconds`` and ``turn_untimed`` freeze one operator-selected native
    turn boundary that replaces every stage-shaped default and host-side clamp.
    ``turn_untimed`` removes the Workshop wall clock for this run; the selected
    Manager must still bound the turn some other way, which today means a Codex
    token budget. Neither option changes any gate, review, or round allowance.

    ``check_motion`` freezes the optional motion sweeps and animation review.
    It defaults to false; each operator resume reselects it, also defaulting off.

    ``wish_reference_files`` maps every reference image the Wish declares to
    its exact bytes; the run materializes them read-only under
    ``wish-references/`` and re-verifies them at every checkpoint. A Wish that
    declares references without their bytes, or bytes without a declaration,
    is rejected before any workspace exists.

    ``revision_snapshot`` carries a manifest-verified public archive baseline,
    bound to Wish context and materialized as immutable input plus an editable
    clone. It never restores the source run's session or effect state.

    Both observers receive only bounded, content-free progress. They are
    optional presentation telemetry and cannot change the run result.
    """

    _reject_grid_keepalive_wish_start()
    validate_limit(max_tokens)
    if type(check_motion) is not bool:
        raise ContractError("motion check option must be boolean")
    if type(carry_unchanged) is not bool:
        raise ContractError("carry unchanged option must be boolean")
    if carry_unchanged and revision_snapshot is None:
        raise ContractError("carrying unchanged parts forward needs a correction source")

    selected_effort = workshop_effort(effort) if effort is not None else None
    seed, seed_inputs = _seed_start_inputs(wish, seed_source, selected_effort, revision_snapshot)
    selected_runtime = manager_runtime_selection(
        DEFAULT_MANAGER_ID if manager_id is None else manager_id,
        model=manager_model,
        reasoning_effort=manager_reasoning_effort,
    )
    selected_manager = selected_runtime.spec
    if selected_manager.manager_id not in TOKEN_BUDGET_MANAGER_IDS and max_tokens != DEFAULT_PRODUCT_TOKENS:
        raise ContractError("custom token budgets are supported only for Codex and Claude Code")
    if publish_requested is not None and type(publish_requested) is not bool:
        raise ContractError("legacy publication option must be boolean")
    if type(github_publish_requested) is not bool:
        raise ContractError("GitHub publication option must be boolean")
    if type(local_release_only) is not bool:
        raise ContractError("local release option must be boolean")
    if local_release_only and github_publish_requested:
        raise ContractError(
            "an unreleased run has no public archive to commit and push"
        )
    if type(max_rounds) is not int or not 1 <= max_rounds <= 100:
        raise ContractError("round budget must be an integer between 1 and 100")
    if wish_reference_files is not None and not isinstance(wish_reference_files, Mapping):
        raise ContractError("Wish reference files must map reference names to bytes")
    if type(turn_untimed) is not bool:
        raise ContractError("untimed turn option must be boolean")
    if turn_untimed and turn_seconds is not None:
        raise ContractError("choose an exact turn boundary or an untimed turn, not both")
    if turn_seconds is not None and (
        type(turn_seconds) is not int
        or not MIN_AGENT_TURN_SECONDS <= turn_seconds <= MAX_NATIVE_TURN_SECONDS
    ):
        raise ContractError(
            "native turn boundary must be from %d to %d seconds"
            % (MIN_AGENT_TURN_SECONDS, MAX_NATIVE_TURN_SECONDS)
        )

    activity_observer = _validated_activity_observer(activity_observer)
    timing_observer = _combined_timing_observer(
        _validated_timing_observer(timing_observer)
    )
    with wish_run_timing_span(
        timing_observer,
        product_id=wish.product_id,
        stage="wish",
        operation="run.initialize",
    ):
        assets = product_run_agent_assets()
        wish_bytes = canonical_wish_bytes(wish)
        domain_skill_roots = product_run_domain_skill_roots(
            invent_route=selected_effort is None or selected_effort.includes("invent")
        )
        inventor_source_root = _product_run_inventor_source_root(assets)
        required_inventor_id = wish.context.get("inventor_id")
        paths = native_run_paths(wish.product_id, create=True)
        try:
            run = AgentRun.create(
                paths.workspace,
                paths.host_state,
                product_id=wish.product_id,
                wish_bytes=wish_bytes,
                wish_reference_files=wish_reference_files,
                revision_snapshot=revision_snapshot,
                product_run_constitution_source=assets.constitution,
                skill_root=assets.skill_root,
                domain_skill_roots=domain_skill_roots,
                inventor_source_root=inventor_source_root,
                required_inventor_id=required_inventor_id,
                max_rounds=max_rounds,
                effort=(selected_effort.name if selected_effort is not None else None),
                manager_id=selected_manager.manager_id,
                manager_model=selected_runtime.model,
                manager_reasoning_effort=selected_runtime.reasoning_effort,
                turn_seconds=turn_seconds,
                turn_untimed=turn_untimed,
                check_motion=check_motion,
                carry_unchanged=carry_unchanged,
                seed=seed,
                seed_files=seed_inputs,
                make_role_agents=make_role_agent_files(),
                # ADR 0080: only runtimes whose hooks name the calling
                # subagent can admit Component rounds by role.
                make_round_guard=selected_manager.manager_id in MAKE_ROUND_GUARD_MANAGER_IDS,
            )
        except Exception:
            # If setup fails early, release only this exact empty reservation.
            # A partial workspace or host state is deliberately preserved.
            try:
                paths.workspace.parent.rmdir()
            except OSError:
                pass
            raise
    with _native_run_mutation_lock(paths):
        _record_authorization(
            paths,
            product_id=wish.product_id,
            publish_requested=True,
            github_publish_requested=github_publish_requested,
            local_release_only=local_release_only,
            create=True,
        )
        checkpoint = _advance_validated_wish(run)
        if TOKEN_BUDGET_CAPABILITY_PATH in checkpoint.input_sha256s and checkpoint.manager_id in TOKEN_BUDGET_MANAGER_IDS:
            _save_lifetime_budget(paths, checkpoint, ProductTokenBudget(max_tokens))
        launcher = (
            None
            if _uses_dynamic_deep_profile(checkpoint)
            or _uses_command_budget(checkpoint)
            else _native_launcher(checkpoint)
        )
        checkpoint, session, turns, action = _run_native_session(
            run,
            paths,
            launcher=launcher,
            activity_observer=activity_observer,
            timing_observer=timing_observer,
        )
        return {
            **_native_receipt(
                checkpoint,
                paths=paths,
                session=session,
                action=action,
                turns=turns,
            ),
            "wish": wish.to_dict(),
        }


def _resume_native_run_locked(
    product_id: str,
    *,
    run: AgentRun,
    checkpoint: AgentRunCheckpoint,
    paths: NativeRunPaths,
    activity_observer: Optional[Callable[[str], None]] = None,
    timing_observer: Optional[WishRunTimingObserver] = None,
) -> Mapping[str, Any]:
    """Mutate one native run while its process lock is held."""

    _record_authorization(
        paths,
        product_id=product_id,
        publish_requested=True,
        create=False,
    )
    promotion_action: Optional[str] = None
    if (
        checkpoint.stage == "deliver"
        and checkpoint.status in ("active", "waiting", "complete")
    ):
        verified = _existing_release_for_promotion(run, checkpoint)
        if (
            verified.release.schema_version not in (2, 3)
            or verified.release.manual_path != NATIVE_RELEASE_MANUAL_PATH
        ):
            return _native_receipt(
                checkpoint,
                paths=paths,
                action="legacy-release-needs-upgrade",
            )
        try:
            _verify_release_print_ready_cad(run, checkpoint, verified.made)
        except NativeCadGateError:
            return _native_receipt(
                checkpoint,
                paths=paths,
                action="legacy-release-cad-rejected",
            )
        try:
            with wish_run_timing_span(
                timing_observer,
                product_id=checkpoint.product_id,
                stage=checkpoint.stage,
                operation="effect.factory",
            ):
                unused_receipt, promoted = _attempt_release_publication(
                    run, verified
                )
                del unused_receipt
        except _FactoryCredentialsUnavailable:
            promotion_action = "publication-not-created"
        except _RequiredPublicationUnavailable:
            promotion_action = "publication-unverified"
        else:
            promotion_action = (
                "published-existing-release"
                if promoted
                else "publication-already-public"
            )
            checkpoint = run.complete_legacy_release()
        if checkpoint.stage == "release" or promotion_action is not None:
            return _native_receipt(
                checkpoint,
                paths=paths,
                action=promotion_action,
            )
    if checkpoint.status == "waiting":
        waiting_checkpoint = checkpoint
        effect_wait = _read_release_effect_wait(run, checkpoint)
        if effect_wait is not None and effect_wait["schema_version"] == 2:
            pending_outcome = AgentOutcome.from_mapping(effect_wait["outcome"])
            with wish_run_timing_span(
                timing_observer,
                product_id=checkpoint.product_id,
                stage=checkpoint.stage,
                operation="stage.prepare",
            ):
                subject, pending_packet, context = _prepare_stage_input(
                    run, checkpoint
                )
            if subject != effect_wait["proposal_subject_sha256"]:
                raise StateConflict(
                    "pending Release proposal subject changed while waiting"
                )
            # Prove the saved subject before consuming the waiting checkpoint.
            # Otherwise a policy mismatch strands the still-bound wait after
            # run.resume() has already advanced its checkpoint identity.
            checkpoint = run.resume()
            _rebind_existing_progress(paths, waiting_checkpoint, checkpoint)
            _atomic_private_write(
                run.run_root / _STAGE_INPUT_NAME,
                _canonical_json_bytes({**pending_packet, "checkpoint_sha256": checkpoint.checkpoint_sha256}) + b"\n",
                mode=0o400,
            )
            proposal = AgentOutcomeProposal(
                checkpoint_sha256=checkpoint.checkpoint_sha256,
                subject_sha256=subject,
                outcome=pending_outcome,
            )
            _remove_release_effect_wait(run)
            updated = _process_agent_outcome(
                run,
                checkpoint,
                subject_sha256=subject,
                context=context,
                pending_proposal=proposal,
                timing_observer=timing_observer,
            )
            _rebind_existing_progress(
                paths, checkpoint, updated, activity="completed"
            )
            if (
                updated.status == "waiting"
                and updated.stage == "make"
                and updated.needs
            ):
                # A Make that parks on a need (2026-09-07: "host authorization
                # for a further repair", "likeness floor") is a lesson too.
                _record_make_evidence(
                    run,
                    updated,
                    context,
                    failures=[
                        {
                            "code": "make-need",
                            "finding": need,
                            "evidence_class": "codex-authored-need",
                            "severity": "block",
                        }
                        for need in updated.needs
                    ],
                    verdict="make-waiting",
                    name="need-%04d" % updated.revision,
                )
            if updated.status == "waiting":
                renewed_wait = _read_release_effect_wait(run, updated)
                action = (
                    "publication-not-created"
                    if renewed_wait is not None
                    and renewed_wait["need"] == _FACTORY_CREDENTIALS_NEED
                    else "publication-unverified"
                )
            elif updated.status == "complete":
                action = "published-release"
            else:
                action = "release-cad-rejected"
            return _native_receipt(
                updated,
                paths=paths,
                action=action,
            )
        if effect_wait is not None:
            # A schema-v1 wait did not retain the exact ready outcome. Resume
            # it through one native turn for backward compatibility; all new
            # waits replay host-side without depending on agent availability.
            _remove_release_effect_wait(run)
        checkpoint = run.resume()
        _rebind_existing_progress(paths, waiting_checkpoint, checkpoint)
    elif checkpoint.status == "complete":
        action = "inspected-terminal"
        if checkpoint.stage == "release":
            verified = _existing_release_for_promotion(run, checkpoint)
            if _local_release_only(run):
                # A --no-publish run has no receipt to reconcile, by design.
                # Reprojecting its sealed Release stays available so an
                # interrupted projection can still be completed later.
                projection = _try_record_public_example_projection(
                    run,
                    release=verified.release,
                    made=verified.made,
                    inventor_id=verified.inventor_id,
                )
            else:
                receipt = _read_release_effect(run, verified.release)
                if receipt is None or not receipt.is_verified_public:
                    raise StateConflict(
                        "completed Release lacks its verified Factory receipt"
                    )
                _assert_required_public_readback(verified.release, receipt)
                projection = _try_record_public_example_projection(
                    run,
                    release=verified.release,
                    made=verified.made,
                    inventor_id=verified.inventor_id,
                    receipt=receipt,
                )
            if projection.get("status") == "materialized":
                action = "reconciled-public-example"
        return _native_receipt(
            checkpoint,
            paths=paths,
            action=action,
        )
    elif checkpoint.status == "failed":
        return _native_receipt(
            checkpoint,
            paths=paths,
            action="inspected-terminal",
        )
    _prune_empty_make_product_directories(paths.workspace, checkpoint)
    launcher = (
        None
        if _uses_dynamic_deep_profile(checkpoint)
        or _uses_command_budget(checkpoint)
        else _native_launcher(checkpoint)
    )
    checkpoint, session, turns, action = _run_native_session(
        run,
        paths,
        launcher=launcher,
        activity_observer=activity_observer,
        timing_observer=timing_observer,
    )
    if action == "started":
        action = "started-after-interruption"
    if promotion_action is not None and turns == 0:
        action = promotion_action
    return _native_receipt(
        checkpoint,
        paths=paths,
        session=session,
        action=action,
        turns=turns,
    )


def _normalize_public_title(title: Any) -> str:
    """Validate a ``workshop publish --title`` override before any effect.

    The same rule the local unreleased archive uses to derive a safe
    directory slug from a title is reused here, so a title that cannot
    produce one is refused up front rather than partway through a Factory
    effect.
    """

    if not isinstance(title, str):
        raise ContractError("publish --title must be text")
    stripped = title.strip()
    if not stripped or len(title) > 300:
        raise ContractError("publish --title must be short, non-empty text")
    unreleased_public_slug(stripped)
    return stripped


def publish_native_run(
    product_id: str,
    *,
    timing_observer: Optional[WishRunTimingObserver] = None,
    title: Optional[str] = None,
) -> Mapping[str, Any]:
    """Publish the sealed Release of a run that was kept local.

    This is the operator changing their mind about ``--no-publish``, and it is
    the only path that may. It runs no agent turn, spends no tokens and edits
    no geometry: the exact sealed bytes the run already accepted are the ones
    that reach Factory, so what is listed is what was reviewed locally.

    The restriction is dropped only for the publication attempt and restored
    unless authenticated public readback succeeds, so a run that fails to
    publish is left exactly as it was rather than half-open. An accepted
    publication with no public readback yet is reported pending: a later
    publish reconciles it by readback and never sends it again.

    ``title`` publishes the toy under a new public name instead of the exact
    one Make sealed. It never touches Make's sealed bytes or the immutable
    Release contract; only the host's own publication layer (the Factory
    listing and the local unreleased archive) is re-sealed under it, and that
    layer records the Make title and the public title side by side. It is
    refused before any effect for a title that cannot produce a safe public
    slug, and refused outright for a toy that is not Unreleased.
    """

    public_title = _normalize_public_title(title) if title is not None else None
    timing_observer = _combined_timing_observer(
        _validated_timing_observer(timing_observer)
    )
    paths = native_run_paths(product_id)
    with _native_run_mutation_lock(paths):
        run = _open_budgeted_agent_run(paths)
        checkpoint = run.snapshot()
        if checkpoint.stage != "release" or checkpoint.status != "complete":
            raise StateConflict(
                "publish requires a run already completed at Release"
            )
        verified = _existing_release_for_promotion(run, checkpoint)
        if not _local_release_only(run):
            # Not a kept-local run: either it published already, or it is a
            # publishing run whose effect is still owed. Report, never resend.
            receipt = _read_release_effect(run, verified.release)
            if receipt is not None and receipt.is_verified_public:
                if public_title is not None:
                    raise StateConflict(
                        "publish --title requires an Unreleased toy; "
                        "this toy is already public"
                    )
                _assert_required_public_readback(verified.release, receipt)
                return _native_receipt(
                    checkpoint, paths=paths, action="publication-already-public"
                )
            if public_title is not None:
                raise StateConflict(
                    "publish --title requires an Unreleased toy; this run is "
                    "not Unreleased (resume the plain publish instead)"
                )
            raise StateConflict(
                "this run already publishes; resume it instead"
            )
        _record_authorization(
            paths,
            product_id=product_id,
            publish_requested=True,
            create=False,
            override_local_release_only=False,
        )
        restore = True
        try:
            with wish_run_timing_span(
                timing_observer,
                product_id=checkpoint.product_id,
                stage=checkpoint.stage,
                operation="effect.factory",
            ):
                unused_receipt, promoted = _attempt_release_publication(
                    run, verified, public_title=public_title
                )
                del unused_receipt
        except _FactoryCredentialsUnavailable:
            action = "publication-not-created"
        except _PublicationOutcomePending:
            action = "publication-pending"
        except _RequiredPublicationUnavailable:
            action = "publication-unverified"
        else:
            restore = False
            action = (
                "published-existing-release"
                if promoted
                else "publication-already-public"
            )
        finally:
            if restore:
                _record_authorization(
                    paths,
                    product_id=product_id,
                    publish_requested=True,
                    create=False,
                    override_local_release_only=True,
                )
        return _native_receipt(checkpoint, paths=paths, action=action)


def update_native_run_listing(
    product_id: str,
    *,
    slug: str,
    reason: str,
    published_archive: Path,
    predicted_grams: Optional[float] = None,
    predicted_grams_source: Optional[str] = None,
    confirm: Optional[str] = None,
    sleeper: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> Mapping[str, Any]:
    """Append this kept-local run's sealed Release to a public listing (ADR 0097).

    The Listing Update ships the exact handoff the run's own Release would
    have sent: the bytes Make sealed and the host accepted, with Release's
    path hygiene and Bought Part billing. Nothing is rebuilt, so no CAD
    verifier, toolchain or geometry timeout runs here, and a preview and its
    confirmed update bind the same primary bytes into the same code.

    Without ``confirm`` it is a preview: authenticated Factory reads only.
    With it, the one update that code confirms runs through the ledger of the
    product id that first published ``slug``. The run itself never changes:
    it stays Unreleased, and its checkpoint and sealed bytes are untouched.
    """

    if not isinstance(slug, str) or not slug:
        raise ContractError("--update-listing needs the listing's slug")
    record = load_published_record(Path(published_archive))
    if record is None:
        raise ContractError(
            "the published archive records no publication; there is no listing to update"
        )
    recorded_slug = (record.get("publication") or {}).get("slug")
    if recorded_slug != slug:
        raise ContractError(
            "--update-listing %s does not match the archive's listing %s"
            % (slug, recorded_slug)
        )
    home = Path(default_workshop_home()).expanduser()
    published = published_design((home / "direct-publish", home / "state"), slug)
    if published.product_id == product_id:
        raise StateConflict(
            "%s is this run's own listing; a Listing Update appends another run's "
            "sealed Release to it" % slug
        )
    paths = native_run_paths(product_id)
    with _native_run_mutation_lock(paths):
        run = _open_budgeted_agent_run(paths)
        checkpoint = run.snapshot()
        if checkpoint.stage != "release" or checkpoint.status != "complete":
            raise StateConflict(
                "a Listing Update requires a run already completed at Release"
            )
        if not _local_release_only(run):
            raise StateConflict(
                "a Listing Update ships an Unreleased run's sealed Release; this run "
                "publishes its own design"
            )
        verified = _existing_release_for_promotion(run, checkpoint)
        context = _publication_release_context(run, verified)
        handoff = build_release_handoff(
            context, verified.package.root, verified.package.manifest
        )
        primary = handoff["primary_model"]
        printed = handoff["product_facts"].get("printed_primary") or {}
        versions = record.get("versions") or []
        latest = versions[-1] if versions and isinstance(versions[-1], Mapping) else {}
        plan = ListingUpdatePlan(
            reason=reason,
            slug=slug,
            source_primary_path=primary["path"],
            source_primary_sha256=primary["sha256"],
            kept_bodies=(),
            stripped_bodies=tuple(printed.get("removed") or ()),
            extra_materials=tuple(release_extra_materials(context)),
            predicted_weight_g=predicted_grams,
            predicted_weight_source=predicted_grams_source,
            recorded_source_primary_sha256=latest.get("source_primary_sha256"),
            recorded_history_id=latest.get("history_id"),
            piece_count=handoff.get("piece_count"),
        )
        try:
            credentials = _factory_credentials(verified.inventor_id)
        except ContractError:
            raise ContractError(
                "no Factory credential for Inventor %s; run `workshop login %s`"
                % (verified.inventor_id, verified.inventor_id)
            ) from None
        transports = _factory_transport_overrides()
        if confirm is None:
            inner = transports.get("transport", urllib_transport)
            transports["transport"] = read_only_transport(inner)
            if inner is urllib_transport:
                # The guard hides the real transport from the session's own
                # default; public project files are still read directly.
                transports.setdefault(
                    "project_file_transport", urllib_project_file_transport
                )
        updater = FactoryListingUpdate(
            EffectLedger(published.ledger),
            FactoryAgentSession(credentials, **transports),
            sleeper=sleeper,
            clock=clock,
        )
        result: dict[str, Any] = {
            "product_id": product_id,
            "slug": slug,
            "design_id": published.design_id,
            "listing_product_id": published.product_id,
            "ledger": str(published.ledger),
            "reason": reason,
            "inventor_id": verified.inventor_id,
            "evidence": "the run's sealed Make acceptance and Release (nothing rebuilt)",
            "primary_model": {
                "path": primary["path"],
                "sha256": primary["sha256"],
                "source_path": printed.get("source_path") or primary["path"],
            },
            "stripped_bodies": list(plan.stripped_bodies),
            "piece_count": plan.piece_count,
            "extra_materials": list(plan.extra_materials),
            "extras_cents": plan.extras_cents,
            "predicted_weight_g": plan.predicted_weight_g,
            "predicted_weight_source": plan.predicted_weight_source,
            "predicted_price_cents": plan.predicted_price_cents,
            "pack_sha256": handoff["pack_sha256"],
            "handoff_bytes": len(handoff["content"]),
        }
        if confirm is None:
            state, problems, code = updater.preview(plan)
            pending = updater.pending(published.product_id)
            result.update(
                action="listing-update-preview",
                current={
                    "history_id": state.current_history_id,
                    "price_cents": state.price_cents,
                    "listing_active": state.listing_active,
                    "weight_g": state.weight_g,
                    "slice_status": state.slice.status,
                    "extra_materials": list(state.extra_materials),
                    "formula_price_cents": state.formula_price_cents,
                    "price_follows_formula": state.price_follows_formula,
                    "infill_percent": state.infill_percent,
                    "live_primary_sha256": state.live_primary_sha256,
                },
                problems=list(problems),
                confirmation_code=code if code and not problems else None,
                pending=(
                    {
                        "state": pending.state,
                        "confirmation_code": pending.request["listing_update"].get(
                            "confirmation_code"
                        ),
                        "error": pending.error,
                    }
                    if pending is not None and pending.state in ("sending", "unknown")
                    else None
                ),
            )
            return result
        receipt = updater.run(
            product_id=published.product_id,
            plan=plan,
            bindings=ListingUpdateBindings(
                content=handoff["content"],
                pack_sha256=handoff["pack_sha256"],
                handoff_artifact_sha256=handoff["artifact_sha256"],
                product_artifact_sha256=context.made.artifact_sha256,
                release_sha256=verified.package.manifest.artifact_sha256,
                playtest_evidence_sha256=handoff["page"][
                    "playtest_evidence_artifact_sha256"
                ],
                product_page_sha256=handoff["product_page_sha256"],
                primary_model_sha256=primary["sha256"],
                product_facts_sha256=handoff["product_facts_sha256"],
            ),
            confirm=confirm,
        )
    version = listing_update_version(receipt)
    if reason == "fix":
        version["wish_id"] = product_id
    updated = append_publication_version(record, version)
    try:
        archive_changed: Optional[bool] = record_archive_publication(
            Path(published_archive), updated
        )
        archive_error = None
    except (ContractError, OSError) as exc:
        archive_changed, archive_error = None, str(exc)
    result.update(
        action="listing-updated",
        page_url=receipt.details.get("page_url"),
        version=version,
        publication_record=updated,
        archive_updated=archive_changed,
        archive_error=archive_error,
    )
    return result


def resume_native_run(
    product_id: str,
    *,
    publish_requested: Optional[bool] = None,
    adopt_turn_budget: bool = False,
    max_tokens: Optional[int] = None,
    reasoning_effort: Optional[str] = None,
    turn_seconds: Optional[int] = None,
    turn_untimed: bool = False,
    check_motion: Optional[bool] = None,
    reference_cameras: Optional[Mapping[str, Sequence[float]]] = None,
    amended_contract: Optional[str] = None,
    activity_observer: Optional[Callable[[str], None]] = None,
    timing_observer: Optional[WishRunTimingObserver] = None,
) -> Mapping[str, Any]:
    """Resume one exact native session under an exclusive host mutation lock.

    reference_cameras answers a camera-mismatch need (ADR 0083): each sealed
    reference file named is given a corrected Reference Camera, recorded as a
    host amendment that changes only that camera, before the session resumes.

    amended_contract answers a Contract Contradiction need (issue #100): the
    owner's amended contract file, recorded as an Owner Contract Amendment
    of the requirement text, Interface text and prose it changes against the
    contract the run reads now, before the session resumes. A run whose
    frozen tools predate it is refused and nothing is recorded.

    The ignored keyword preserves source compatibility with the former
    optional-publication API; every resumed Release now requires publication.

    check_motion is the run's frozen Make option: an omitted check_motion
    keeps it, and an explicit one rebinds it (issue #244, as ADR 0049 and
    0064 keep every other frozen option an omitted flag does not name). An
    older unfinished run without Make options adopts the motion-aware tools
    through host refresh, with motion checks off unless asked.

    Both observers receive only bounded, content-free progress. They are
    optional presentation telemetry and cannot change the run result.
    """

    if publish_requested is not None and type(publish_requested) is not bool:
        raise ContractError("legacy publication option must be boolean")
    if check_motion is not None and type(check_motion) is not bool:
        raise ContractError("motion check option must be boolean")
    if type(adopt_turn_budget) is not bool:
        raise ContractError("turn-budget adoption option must be boolean")
    if max_tokens is not None:
        validate_limit(max_tokens)
    if max_tokens is not None and adopt_turn_budget:
        raise ContractError("choose token budget or legacy turn-budget adoption, not both")
    if type(turn_untimed) is not bool:
        raise ContractError("untimed turn option must be boolean")
    if turn_untimed and turn_seconds is not None:
        raise ContractError("choose an exact turn boundary or an untimed turn, not both")
    if reference_cameras is not None and not isinstance(reference_cameras, Mapping):
        raise ContractError("reference cameras must map a reference file to AZ,EL")
    if amended_contract is not None and not isinstance(amended_contract, str):
        raise ContractError("the amended contract must be the contract file's text")

    activity_observer = _validated_activity_observer(activity_observer)
    timing_observer = _combined_timing_observer(
        _validated_timing_observer(timing_observer)
    )
    paths = native_run_paths(product_id)
    with _native_run_mutation_lock(paths):
        run = _open_budgeted_agent_run(paths)
        checkpoint = run.snapshot()
        _read_reasoning_override(paths, checkpoint)
        if reasoning_effort is not None:
            if checkpoint.status == "complete":
                raise ContractError("reasoning effort override requires an unfinished product")
            validate_reasoning_selection(checkpoint, reasoning_effort)
            _reasoning_override_context(paths, checkpoint)

        if checkpoint.status in ("active", "waiting"):
            checkpoint = _adopt_resume_motion_policy(paths, run, checkpoint, check_motion)
            checkpoint = _adopt_resume_inspection_tools(paths, run, checkpoint)
        if reference_cameras:
            if checkpoint.status not in ("active", "waiting"):
                raise StateConflict("a Reference Camera is amended only on an unfinished run")
            for file_name, camera in sorted(reference_cameras.items()):
                run.amend_reference_camera(
                    file_name, camera,
                    reason="workshop resume --reference-camera %s=%s"
                    % (file_name, ",".join("%g" % float(value) for value in camera)),
                )
            checkpoint = run.snapshot()
        if amended_contract is not None:
            if checkpoint.status not in ("active", "waiting"):
                raise StateConflict("a Design Contract is amended only on an unfinished run")
            _record_owner_contract_amendment(paths, run, checkpoint, amended_contract)
            checkpoint = run.snapshot()
        if adopt_turn_budget:
            _adopt_turn_budget(paths, checkpoint)
        if max_tokens is not None:
            _adopt_token_budget(paths, checkpoint, max_tokens)
            checkpoint = run.snapshot()
        if turn_untimed or turn_seconds is not None:
            checkpoint = run.rebind_turn_boundary(
                turn_seconds=turn_seconds, turn_untimed=turn_untimed
            )
        budget = _load_lifetime_budget(paths, checkpoint)
        if isinstance(budget, ProductTokenBudget):
            _reconcile_token_accounting_need(paths, checkpoint, budget)
        if reasoning_effort is not None:
            _set_reasoning_override(paths, checkpoint, reasoning_effort)
        return _resume_native_run_locked(
            product_id,
            run=run,
            checkpoint=checkpoint,
            paths=paths,
            activity_observer=activity_observer,
            timing_observer=timing_observer,
        )


_INSPECTION_CAPABILITY_PATH = ".agents/skills/cad/references/inspection-and-validation.md"
_INSPECTION_CAPABILITY_MARKER = b"<!-- workshop-geometry-inspection-v2 -->"
_INSPECTION_REFRESH_REASON = "workshop resume geometry-inspection-v2"


def _has_inspection_correction(paths, checkpoint):
    expected = checkpoint.input_sha256s.get(_INSPECTION_CAPABILITY_PATH)
    if expected is None:
        return False
    path = paths.workspace / _INSPECTION_CAPABILITY_PATH
    content = path.read_bytes()
    if path.is_symlink() or _sha256(content) != expected:
        raise StateConflict("geometry inspection capability differs from its frozen input")
    return _INSPECTION_CAPABILITY_MARKER in content


def _inspection_correction_adopted(paths, checkpoint):
    """Whether this run's CAD tools were replaced by the resume migration.

    A run created with the corrected tools carries the same marker but has no
    earlier product to preserve, so only a recorded migration earns the
    preserve-and-finish instruction. A fresh Make told to preserve missing
    work stops and asks for it.
    """
    if not _has_inspection_correction(paths, checkpoint):
        return False
    ledger = paths.host_state / "host-corrections.jsonl"
    if not ledger.exists():
        return False
    content = _read_stable_private_bytes(
        ledger, label="host corrections", maximum_bytes=1024 * 1024)
    for line in content.splitlines():
        record = json.loads(line)
        if (record.get("kind") == "autonomous-workshop.host-correction"
                and record.get("schema_version") == 1
                and record.get("reason") == _INSPECTION_REFRESH_REASON
                and record.get("correction") == "geometry-inspection-refresh-complete"):
            return True
    return False


def _adopt_resume_inspection_tools(paths, run, checkpoint):
    """Install the geometry correction once, completing interrupted rebinds first.

    This is an operator-resume migration of the carried CAD skill, not a
    standing policy to upgrade frozen tools on every continuation.
    """
    if ".agents/skills/cad/SKILL.md" not in checkpoint.input_sha256s:
        return checkpoint
    pending_refresh = False
    ledger = run.host_state_root / "host-corrections.jsonl"
    if ledger.exists():
        content = _read_stable_private_bytes(
            ledger, label="host corrections", maximum_bytes=1024 * 1024)
        for line in content.splitlines():
            record = json.loads(line)
            if (record.get("kind") != "autonomous-workshop.host-correction"
                    or record.get("schema_version") != 1
                    or record.get("reason") != _INSPECTION_REFRESH_REASON):
                continue
            if record.get("correction") == "domain-skill-refresh":
                pending_refresh = True
            elif record.get("correction") == "geometry-inspection-refresh-complete":
                # The mutation lock serializes this migration. A retry may
                # also change the motion option, moving the checkpoint before
                # completing the same session rebind.
                pending_refresh = False
    if _has_inspection_correction(paths, checkpoint) and not pending_refresh:
        return checkpoint

    source = product_run_domain_skill_roots()["cad"]
    marker = source / "references/inspection-and-validation.md"
    if (marker.is_symlink() or not marker.is_file()
            or _INSPECTION_CAPABILITY_MARKER not in marker.read_bytes()):
        raise ContractError("installed CAD skill lacks the geometry inspection correction")
    _refresh_native_run_tools_locked(
        checkpoint.product_id, paths, run, reason=_INSPECTION_REFRESH_REASON,
        domain_skill_roots={name: root for name, root in product_run_domain_skill_roots().items()
                            if name in ("cad", "make-round")}, refresh_review=False,
        finalizer_skill_root=product_run_agent_assets().skill_root,
    )
    checkpoint = run.snapshot()
    # Write completion only after the exact native session has been rebound.
    # The domain-skill-refresh ledger survives a crash before this point, even
    # though its new marker is already in the immutable input manifest.
    run.record_host_correction({
        "kind": "autonomous-workshop.host-correction", "schema_version": 1,
        "correction": "geometry-inspection-refresh-complete",
        "reason": _INSPECTION_REFRESH_REASON,
        "checkpoint_sha256": checkpoint.checkpoint_sha256,
    })
    _reconcile_motion_resume_outputs(run, checkpoint)
    return checkpoint


def _adopt_resume_motion_policy(paths, run, checkpoint, check_motion):
    """Adopt the operator's choice before continuing an old or current run.

    None keeps the frozen choice (issue #244); a run that froze none yet
    migrates with motion checks off, the choice it ran under."""
    _reconcile_motion_resume_outputs(run, checkpoint)
    has_options = "MAKE-OPTIONS.json" in checkpoint.input_sha256s
    if check_motion is None:
        if has_options:
            return checkpoint
        check_motion = False
    reason = "workshop resume --check-motion %s" % str(check_motion).lower()
    if not has_options:
        # Older private workspaces carry mandatory-motion tools. Upgrade the
        # CAD/round tools and Make finalizer through the existing host refresh
        # boundary, without importing the current lifecycle or token policy.
        # Bind the session before creating MAKE-OPTIONS: if interrupted, the
        # absent option causes this idempotent migration to finish next time.
        _refresh_native_run_tools_locked(
            checkpoint.product_id, paths, run, reason=reason,
            domain_skill_roots={name: root for name, root in product_run_domain_skill_roots().items()
                                if name in ("cad", "make-round")},
            refresh_review=False,
            motion_skill_root=product_run_agent_assets().skill_root,
        )
    run.refresh_domain_skill_tools({}, reason=reason, check_motion=check_motion)
    checkpoint = run.snapshot()
    _reconcile_motion_resume_outputs(run, checkpoint)
    return checkpoint


def _reconcile_motion_resume_outputs(run, checkpoint):
    """Recover pending output bindings across recorded host tool corrections.

    A policy change can interrupt finalization or a publication wait. Walk the
    consecutive host correction chain so retries also work after a crash between
    the input checkpoint and these dependent writes. Never adopt arbitrary stale
    outcomes or move a sealed lifecycle gate.
    """
    ledger = run.host_state_root / "host-corrections.jsonl"
    if not ledger.exists():
        return
    records = _read_stable_private_bytes(ledger, label="host corrections", maximum_bytes=1024 * 1024)
    predecessors = {}
    for line in records.splitlines():
        record = json.loads(line)
        if (record.get("kind") == "autonomous-workshop.host-correction"
                and record.get("schema_version") == 1
                and record.get("correction") == "domain-skill-refresh"
                and (str(record.get("reason", "")).startswith("workshop resume --check-motion ")
                     or record.get("reason") == _INSPECTION_REFRESH_REASON
                     or (checkpoint.stage == "make"
                         and record.get("reason") == "workshop resume --refresh-tools"))):
            predecessors[record["checkpoint_sha256"]] = record["previous_checkpoint_sha256"]
    ancestors = set()
    previous = checkpoint.checkpoint_sha256
    while previous in predecessors:
        previous = predecessors[previous]
        if previous in ancestors:
            break
        ancestors.add(previous)
    if not ancestors:
        return
    wait_path = _release_effect_wait_path(run)
    if wait_path.exists():
        waiting = _read_stable_private_json(wait_path, label="Release effect wait", maximum_bytes=None)
        saved = waiting.get("waiting_checkpoint_sha256")
        if saved in ancestors:
            from dataclasses import replace
            _read_release_effect_wait(run, replace(checkpoint, checkpoint_sha256=saved))
            _atomic_private_write(wait_path, _canonical_json_bytes(
                {**waiting, "waiting_checkpoint_sha256": checkpoint.checkpoint_sha256}) + b"\n")
    if _agent_outcome_exists(run.run_root):
        document, content = read_bounded_json_artifact(
            run.run_root, _AGENT_OUTCOME_NAME,
            maximum_bytes=_MAX_MAKE_PROPOSAL_REJECTION_BYTES, label="pending motion-resume outcome",
        )
        proposal = AgentOutcomeProposal.from_mapping(document)
        if proposal.checkpoint_sha256 not in ancestors or proposal.outcome.stage != checkpoint.stage:
            return  # The ordinary exactness gate still rejects unrelated output.
        if checkpoint.stage == "make":
            # The unaccepted proposal must be finalized against the refreshed
            # tools/policy. Preserve its exact bytes, never rebind it as ready.
            directory = _ensure_private_directory(
                run.host_state_root / "motion-resume-outcomes", label="motion resume outcomes")
            _atomic_private_write(directory / (_sha256(content) + ".json"), content)
            _remove_agent_outcome(run.run_root)
        else:
            _atomic_private_write(run.run_root / _AGENT_OUTCOME_NAME, _canonical_json_bytes(
                {**document, "checkpoint_sha256": checkpoint.checkpoint_sha256}) + b"\n")


def _reconcile_refreshed_token_budget(paths, run, checkpoint):
    """Rebind only a host-recorded capability refresh, retaining exact usage."""
    if TOKEN_BUDGET_CAPABILITY_PATH not in checkpoint.input_sha256s:
        return
    value = _read_stable_private_json(
        paths.host_state / "native-budget.json", label="persistent native budget", maximum_bytes=None
    )
    current = checkpoint.input_sha256s[TOKEN_BUDGET_CAPABILITY_PATH]
    previous = value.get("capability_sha256")
    if previous == current:
        _load_lifetime_budget(paths, checkpoint)
        return
    ledger = _read_stable_private_bytes(
        paths.host_state / "host-corrections.jsonl", label="host corrections", maximum_bytes=1024 * 1024
    )
    # Resume may already have activated the waiting checkpoint before the old
    # host discovers the stale budget binding. Accept that one verified direct
    # successor, not an arbitrary historical correction.
    payload = run._load()
    refresh_checkpoints = {checkpoint.checkpoint_sha256, payload["previous_checkpoint_sha256"]}
    authorized = any(
        record.get("kind") == "autonomous-workshop.host-correction"
        and record.get("schema_version") == 1
        and record.get("correction") == "domain-skill-refresh"
        and record.get("checkpoint_sha256") in refresh_checkpoints
        and any(change.get("path") == TOKEN_BUDGET_CAPABILITY_PATH
                and change.get("previous_sha256") == previous
                and change.get("sha256") == current
                for change in record.get("changes", []))
        for record in (json.loads(line) for line in ledger.splitlines() if line)
    )
    if not authorized:
        raise StateConflict("token budget refresh lacks exact host correction evidence")
    from dataclasses import replace
    old_checkpoint = replace(checkpoint, input_sha256s={
        **checkpoint.input_sha256s, TOKEN_BUDGET_CAPABILITY_PATH: previous
    })
    budget = _load_lifetime_budget(paths, old_checkpoint)
    _save_lifetime_budget(paths, checkpoint, budget)


def refresh_native_run_tools(
    product_id: str, *, reason: str, dry_run: bool = False
) -> Mapping[str, Any]:
    """Refresh one run's host-owned deterministic tools from this install.

    Domain skills (the CAD verifier among them) are immutable to the native
    agent and hash-bound in the run's input manifest.  A corrected tool reaches
    an existing run only through this host operation: the exact run is opened
    under the mutation lock, every domain skill it carries is rewritten
    byte-for-byte from the installed skill source, the manifest is rebound in a
    new checkpoint revision, and an owner-only ledger line records the change.
    The native session, round budget, and every sealed artifact are untouched.

    Every receipt lists each changed file with its previous and new hash
    (issue #107). With ``dry_run`` the same listing is computed under the
    lock and nothing is written, so an operator sees what a refresh would
    bring before it brings it.
    """

    paths = native_run_paths(product_id)
    with _native_run_mutation_lock(paths):
        run = _open_budgeted_agent_run(paths)
        return _refresh_native_run_tools_locked(
            product_id, paths, run, reason=reason,
            domain_skill_roots=product_run_domain_skill_roots(),
            # The operator's refresh rebinds a frozen seeded batch tool with
            # the rest (issue #244); a run that froze none gains none.
            seed_batch_tool_sha256=seeded_batch_module_sha256(),
            dry_run=dry_run,
        )


def _refresh_native_run_tools_locked(
    product_id, paths, run, *, reason, domain_skill_roots,
    refresh_review=True, motion_skill_root=None, finalizer_skill_root=None,
    seed_batch_tool_sha256=None, dry_run=False,
):
    """Refresh and rebind the same session while the caller holds its run lock."""
    before = run.snapshot()
    token_budget_skill_root = (
        product_run_agent_assets().skill_root
        if refresh_review and TOKEN_BUDGET_CAPABILITY_PATH in before.input_sha256s else None
    )
    if dry_run:
        preview = run.refresh_domain_skill_tools(
            domain_skill_roots, reason=reason,
            motion_skill_root=motion_skill_root,
            finalizer_skill_root=finalizer_skill_root,
            token_budget_skill_root=token_budget_skill_root,
            seed_batch_tool_sha256=seed_batch_tool_sha256,
            dry_run=True,
        )
        return {
            "product_id": product_id,
            "action": "tools-would-change" if preview else "tools-current",
            "dry_run": True,
            "previous_checkpoint_sha256": before.checkpoint_sha256,
            "checkpoint_sha256": before.checkpoint_sha256,
            "changed_paths": [item["path"] for item in preview],
            "changes": [dict(item) for item in preview],
            "session_rebound": False,
        }
    # Finish an interrupted prior refresh before creating another input
    # checkpoint, so its exact correction evidence remains the predecessor.
    _reconcile_refreshed_token_budget(paths, run, before)
    changes = run.refresh_domain_skill_tools(
        domain_skill_roots, reason=reason,
        motion_skill_root=motion_skill_root,
        finalizer_skill_root=finalizer_skill_root,
        token_budget_skill_root=token_budget_skill_root,
        seed_batch_tool_sha256=seed_batch_tool_sha256,
    )
    after = run.snapshot()
    _reconcile_refreshed_token_budget(paths, run, after)
    # The stored Manager session binds the instruction-tree hash the run
    # started with. A refreshed tool moves that hash by design, so the
    # same host operation rebinds the session record it owns -- and does
    # so even when this call found the tools current, because an earlier
    # refresh may have been interrupted before this step.
    session_rebound = False
    launcher = _native_launcher(after)
    session_path = paths.host_state / manager_spec(after.manager_id).session_checkpoint_name
    if session_path.exists():
        rebind = getattr(launcher, "rebind_session_constitution", None)
        if rebind is None:
            raise ContractError(
                "host tool refresh is not supported for the %s Manager"
                % after.manager_id
            )
        rebound = rebind(
            product_id=product_id,
            wish_sha256=after.wish_sha256,
            run_root=paths.workspace,
            host_state_root=paths.host_state,
            constitution_sha256=materialized_agent_instructions_sha256(after),
        )
        session_rebound = bool(rebound["changed"])
        if session_rebound:
            run.record_host_correction(
                {
                    "kind": "autonomous-workshop.host-correction",
                    "schema_version": 1,
                    "correction": "manager-session-rebind",
                    "reason": reason.strip(),
                    "manager_id": after.manager_id,
                    "checkpoint_sha256": after.checkpoint_sha256,
                    "previous_constitution_sha256": rebound[
                        "previous_constitution_sha256"
                    ],
                    "constitution_sha256": rebound["constitution_sha256"],
                }
            )
    return {
        "product_id": product_id,
        "action": "tools-refreshed" if changes else "tools-current",
        "dry_run": False,
        "previous_checkpoint_sha256": before.checkpoint_sha256,
        "checkpoint_sha256": after.checkpoint_sha256,
        "changed_paths": [item["path"] for item in changes],
        "changes": [dict(item) for item in changes],
        "session_rebound": session_rebound,
    }


def native_run_status(product_id: str) -> Mapping[str, Any]:
    """Return a redacted, validated native checkpoint without running a model."""

    run, checkpoint = _open_native_run(product_id)
    del run
    paths = native_run_paths(product_id)
    _record_authorization(
        paths,
        product_id=product_id,
        publish_requested=False,
        create=False,
    )
    return {
        **_native_receipt(
            checkpoint,
            paths=paths,
            action="inspected",
        ),
        "session_status": _session_status(paths, checkpoint.manager_id),
    }


__all__ = [
    "NativeRunPaths",
    "canonical_wish_bytes",
    "materialized_agent_instructions_sha256",
    "native_run_exists",
    "native_run_paths",
    "native_run_status",
    "native_stage_prompt",
    "refresh_native_run_tools",
    "resume_native_run",
    "start_native_run",
]
