"""Trusted, deterministic CAD gate for a native-agent Make handoff.

The native agent may create the product tree, but it cannot attest that its CAD
is valid.  This module re-identifies the exact :class:`NativeMade` tree, copies
only its declared CAD project into a disposable directory, and runs the
materialized CAD verifier there.  The sealed source tree is never passed to a
process that can write to it.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any, Callable, Mapping, Optional, Sequence

from workshop._validation import require_sha256
from workshop.artifacts import ArtifactEntry
from workshop.artifacts.core import MAX_CAD_FILE_BYTES
from workshop.errors import ArtifactError, ContractError
from workshop.make.native import NativeMade
from workshop.runtime.execution import minimal_tool_environment
from workshop.make.step_canonical import StepCanonicalError, canonical_step_equal
from workshop.make.skills.cad.scripts.geometry_disclosure import (
    STATUS as NATIVE_CAD_UNVERIFIED_TIER, validate_disclosure,
)


NATIVE_CAD_GATE_KIND = "autonomous-workshop.native-cad-gate-evidence"
NATIVE_CAD_VERIFIER_PATH = ".agents/skills/cad/scripts/verify_project"
MAX_NATIVE_CAD_STEP_COMPARE_BYTES = MAX_CAD_FILE_BYTES
NATIVE_MADE_REQUIRED_ROOT_FILES = (
    "product.json",
    "assembled.step",
    "assembled.step.json",
)
NATIVE_CAD_VERIFIER_MODE = "final-fresh-strict-fit-not-print-ready"
NATIVE_CAD_PRINT_GATES_VERIFIER_MODE = "final-fresh-strict-fit-print-gates"
# The name of the retired pre-tier mode, kept so the string that appears in
# ADR 0063 and in archived receipts has one definition.  No receipt carrying it
# is accepted: no live tier maps to it, so `NativeCadGateEvidence` refuses it.
# The mesh gates are back, but they read the B-rep directly, so the `--exports`
# verifier this names is still gone.
NATIVE_CAD_LEGACY_FULL_VERIFIER_MODE = "final-fresh-exports-strict-fit"
NATIVE_CAD_FULL_TIER = "full-with-thickness"
NATIVE_CAD_NON_PRINT_READY_TIER = "digitally-verified-not-print-ready"
# The nozzle and overhang angle the print-ready claim is made at.  Both are in
# the command, and so in the receipt, because a wall that passes at 0.4 mm can
# fail at 0.6 mm and a face that passes at 45 deg can fail at 60: a claim that
# does not name the thresholds it was measured against is not a claim.  Naming
# them also stops the receipt depending on a verifier default that upstream
# owns and can move without Workshop noticing.
NATIVE_CAD_GATE_NOZZLE_MM = "0.4"
NATIVE_CAD_GATE_OVERHANG_ANGLE_DEG = "45"
DEFAULT_NATIVE_CAD_TIMEOUT_SECONDS = 1_800.0
# Grace for the stdout/stderr readers to see EOF after the verifier is reaped.
# They only end when every holder of the write end is gone, so an unbounded
# join here would outlive the timeout it is supposed to enforce.
STREAM_DRAIN_GRACE_SECONDS = 30.0
MAX_NATIVE_CAD_OUTPUT_BYTES = 1024 * 1024
DEFAULT_NATIVE_CAD_OUTPUT_BYTES = MAX_NATIVE_CAD_OUTPUT_BYTES
MAX_NATIVE_CAD_VERIFIER_BYTES = 4 * 1024 * 1024
MAX_NATIVE_CAD_VOLATILE_REPORT_BYTES = 2 * 1024 * 1024


class NativeMadeTreeGateError(ArtifactError):
    """The agent-authored Made tree changed across the finalizer handoff."""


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
        raise ContractError("native CAD gate values must be finite JSON") from exc


def _strict_object(pairs: Sequence[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON object key")
        result[key] = value
    return result


def _reject_json_constant(value: str) -> None:
    raise ValueError("non-finite JSON constant %s" % value)


def _is_within(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
    except ValueError:
        return False
    return True


def _safe_relative(value: str, label: str) -> PurePosixPath:
    candidate = PurePosixPath(value) if isinstance(value, str) else PurePosixPath(".")
    if (
        not isinstance(value, str)
        or not value
        or value in (".", "..")
        or "\\" in value
        or candidate.is_absolute()
        or ".." in candidate.parts
        or candidate.as_posix() != value
    ):
        raise ArtifactError("%s must be a safe relative POSIX path" % label)
    return candidate


def _canonical_directory(value: Path, label: str) -> Path:
    requested = Path(value)
    if not requested.is_absolute() or requested.is_symlink():
        raise ArtifactError("%s must be an absolute real directory" % label)
    try:
        resolved = requested.resolve(strict=True)
        identity = requested.lstat()
    except OSError as exc:
        raise ArtifactError("%s is unavailable" % label) from exc
    if requested != resolved or not stat.S_ISDIR(identity.st_mode):
        raise ArtifactError("%s must be an absolute real directory" % label)
    return resolved


def _checked_directory(root: Path, relative: PurePosixPath, label: str) -> Path:
    current = root
    for part in relative.parts:
        current = current / part
        try:
            identity = current.lstat()
        except OSError as exc:
            raise ArtifactError("%s is unavailable" % label) from exc
        if stat.S_ISLNK(identity.st_mode) or not stat.S_ISDIR(identity.st_mode):
            raise ArtifactError("%s must not contain symlinks or non-directories" % label)
    try:
        current.relative_to(root)
    except ValueError as exc:
        raise ArtifactError("%s escapes its trusted root" % label) from exc
    return current


def _read_regular(
    path: Path, label: str, maximum_bytes: int
) -> tuple[bytes, os.stat_result]:
    try:
        expected = path.lstat()
    except OSError as exc:
        raise ArtifactError("%s is unavailable" % label) from exc
    if stat.S_ISLNK(expected.st_mode) or not stat.S_ISREG(expected.st_mode):
        raise ArtifactError("%s must be a regular non-symlink file" % label)
    if expected.st_size < 0 or expected.st_size > maximum_bytes:
        raise ArtifactError("%s exceeds its byte limit" % label)
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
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
        chunks: list[bytes] = []
        total = 0
        while True:
            chunk = os.read(descriptor, min(64 * 1024, maximum_bytes + 1 - total))
            if not chunk:
                break
            chunks.append(chunk)
            total += len(chunk)
            if total > maximum_bytes:
                raise ArtifactError("%s exceeds its byte limit" % label)
        after = os.fstat(descriptor)
        if (
            (after.st_dev, after.st_ino) != (opened.st_dev, opened.st_ino)
            or after.st_size != opened.st_size
            or after.st_mtime_ns != opened.st_mtime_ns
        ):
            raise ArtifactError("%s changed while reading" % label)
        return b"".join(chunks), after
    finally:
        os.close(descriptor)


def _inventory_exact_tree(root: Path) -> tuple[set[str], set[str]]:
    """Return every file and directory and reject links/special entries."""

    files: set[str] = set()
    directories: set[str] = set()
    for directory, dirnames, filenames in os.walk(str(root), followlinks=False):
        base = Path(directory)
        kept: list[str] = []
        for name in sorted(dirnames):
            absolute = base / name
            relative = absolute.relative_to(root).as_posix()
            try:
                identity = absolute.lstat()
            except OSError as exc:
                raise ArtifactError("native Made tree changed during inventory") from exc
            if stat.S_ISLNK(identity.st_mode) or not stat.S_ISDIR(identity.st_mode):
                raise ArtifactError(
                    "native Made tree contains a symlink or special directory: %s"
                    % relative
                )
            directories.add(relative)
            kept.append(name)
        dirnames[:] = kept
        for name in sorted(filenames):
            absolute = base / name
            relative = absolute.relative_to(root).as_posix()
            try:
                identity = absolute.lstat()
            except OSError as exc:
                raise ArtifactError("native Made tree changed during inventory") from exc
            if stat.S_ISLNK(identity.st_mode) or not stat.S_ISREG(identity.st_mode):
                raise ArtifactError(
                    "native Made tree contains a symlink or special file: %s"
                    % relative
                )
            files.add(relative)
    return files, directories


def _declared_directories(paths: set[str]) -> set[str]:
    result: set[str] = set()
    for value in paths:
        parent = PurePosixPath(value).parent
        while parent.as_posix() != ".":
            result.add(parent.as_posix())
            parent = parent.parent
    return result


def _validate_exact_product_tree(made: NativeMade, run_root: Path) -> Path:
    """Rehash NativeMade and reject even manifest-excluded extra nodes."""

    try:
        made.validate_product_tree(run_root)
        relative = _safe_relative(made.product_root, "native Made product root")
        product_root = _checked_directory(
            run_root, relative, "native Made product tree"
        )
        actual_files, actual_directories = _inventory_exact_tree(product_root)
        declared_files = {entry.path for entry in made.product_manifest.entries}
        if actual_files != declared_files:
            raise ArtifactError(
                "native Made product tree has undeclared or missing files"
            )
        entries = {entry.path: entry for entry in made.product_manifest.entries}
        missing_root_files = [
            path for path in NATIVE_MADE_REQUIRED_ROOT_FILES if path not in entries
        ]
        if missing_root_files:
            raise ArtifactError(
                "native Made product tree lacks required root delivery files: %s"
                % ", ".join(missing_root_files)
            )
        empty_root_files = [
            path
            for path in NATIVE_MADE_REQUIRED_ROOT_FILES
            if entries[path].bytes == 0
        ]
        if empty_root_files:
            raise ArtifactError(
                "native Made required root delivery files are empty: %s"
                % ", ".join(empty_root_files)
            )
        if not _declared_directories(declared_files) <= actual_directories:
            raise ArtifactError(
                "native Made product tree has missing declared directories"
            )
        return product_root
    except ArtifactError as error:
        raise NativeMadeTreeGateError(
            "native Made product tree changed after proposal finalization: %s"
            % error
        ) from error


def _cad_entries(made: NativeMade) -> tuple[ArtifactEntry, ...]:
    project = _safe_relative(made.cad_project_path, "native Made CAD project")
    prefix = project.as_posix() + "/"
    selected = tuple(
        ArtifactEntry(
            path=entry.path[len(prefix) :],
            bytes=entry.bytes,
            sha256=entry.sha256,
            executable=entry.executable,
        )
        for entry in made.product_manifest.entries
        if entry.path.startswith(prefix)
    )
    if not selected:
        raise ArtifactError("native Made CAD project has no declared files")
    paths = [entry.path for entry in selected]
    if paths != sorted(paths) or len(paths) != len(set(paths)):
        raise ArtifactError("native Made CAD project inventory is not canonical")
    return selected


@dataclass(frozen=True)
class _CadGatePolicy:
    tier: str
    verifier_mode: str
    extra_arguments: tuple[str, ...] = ()


_FULL_CAD_GATE_POLICY = _CadGatePolicy(
    tier=NATIVE_CAD_FULL_TIER,
    verifier_mode=NATIVE_CAD_PRINT_GATES_VERIFIER_MODE,
    # No --skip-thickness: skipping the wall gate forfeits the claim upstream,
    # so the tier that carries the claim always pays for all three gates.
    extra_arguments=(
        "--print-gates",
        "--nozzle",
        NATIVE_CAD_GATE_NOZZLE_MM,
        "--overhang-angle",
        NATIVE_CAD_GATE_OVERHANG_ANGLE_DEG,
    ),
)
_NON_PRINT_READY_CAD_GATE_POLICY = _CadGatePolicy(
    tier=NATIVE_CAD_NON_PRINT_READY_TIER,
    verifier_mode=NATIVE_CAD_VERIFIER_MODE,
)
_UNVERIFIED_CAD_GATE_POLICY = _CadGatePolicy(
    tier=NATIVE_CAD_UNVERIFIED_TIER, verifier_mode="disclosure-only-no-geometry-verdict",
)
_MISSING_CAD_CLAIM = object()


def _cad_gate_policy(made: NativeMade, product_root: Path) -> _CadGatePolicy:
    """Select a gate tier from two agreeing, exact-byte-bound declarations.

    The mesh, overhang and wall-thickness gates read the B-rep directly now, so
    a run can substantiate print readiness again -- but only by paying for the
    gates.  Free-form status alone never chooses a tier.  Each tier requires the
    canonical product status *and* a matching literal ``print_ready_claim`` in
    the declared, hash-bound CAD receipt, and the host reruns the verifier in
    the tier that pair names.  A half-declared claim is a refusal rather than a
    downgrade, so product metadata that reads as print-ready cannot ride on a
    run that never opened the print gates.

    Historical receipts without a structured claim are refused outright.  Their
    tier was decided by an ``--exports`` verifier that no longer exists, and
    guessing which of today's two tiers they meant would be inventing evidence.
    """

    verification_entry = next(
        (
            entry
            for entry in made.product_manifest.entries
            if entry.path == made.cad_verification_path
        ),
        None,
    )
    if verification_entry is None:  # pragma: no cover - NativeMade guards this
        raise ArtifactError("native Made manifest lacks its CAD verification receipt")
    relative = _safe_relative(
        made.cad_verification_path, "native Made CAD verification path"
    )
    content, identity = _read_regular(
        product_root.joinpath(*relative.parts),
        "native Made CAD verification",
        verification_entry.bytes,
    )
    if (
        len(content) != verification_entry.bytes
        or hashlib.sha256(content).hexdigest() != verification_entry.sha256
        or bool(identity.st_mode & stat.S_IXUSR) != verification_entry.executable
    ):
        raise ArtifactError(
            "native Made CAD verification differs from its manifest"
        )

    if made.product.get("status") == NATIVE_CAD_UNVERIFIED_TIER:
        try:
            validate_disclosure(product_root, product_root / made.cad_verification_path, made.product)
        except (OSError, ValueError, TypeError, KeyError) as exc:
            raise ContractError("unverified CAD lacks its exact final geometry disclosure") from exc
        return _UNVERIFIED_CAD_GATE_POLICY

    claim: Any = _MISSING_CAD_CLAIM
    try:
        document = json.loads(
            content.decode("utf-8"),
            object_pairs_hook=_strict_object,
            parse_constant=_reject_json_constant,
        )
    except (UnicodeError, ValueError, RecursionError, json.JSONDecodeError):
        document = None
    if isinstance(document, Mapping):
        final_pipeline = document.get("final_pipeline")
        if isinstance(final_pipeline, Mapping):
            claim = final_pipeline.get("print_ready_claim", _MISSING_CAD_CLAIM)

    product_status = made.product.get("status")
    if product_status == NATIVE_CAD_NON_PRINT_READY_TIER and claim is False:
        return _NON_PRINT_READY_CAD_GATE_POLICY
    if product_status == NATIVE_CAD_FULL_TIER and claim is True:
        return _FULL_CAD_GATE_POLICY
    raise ContractError(
        "product status and CAD print_ready_claim must name the same tier: "
        "%s with false, or %s with true"
        % (NATIVE_CAD_NON_PRINT_READY_TIER, NATIVE_CAD_FULL_TIER)
    )


def _entries_sha256(entries: Sequence[ArtifactEntry]) -> str:
    return hashlib.sha256(_canonical_json([asdict(entry) for entry in entries])).hexdigest()


def _copy_declared_project(
    source_root: Path,
    destination_root: Path,
    entries: Sequence[ArtifactEntry],
) -> None:
    destination_root.mkdir(mode=0o700)
    for entry in entries:
        relative = _safe_relative(entry.path, "native CAD project entry")
        source = source_root.joinpath(*relative.parts)
        content, identity = _read_regular(
            source, "native CAD project entry %s" % entry.path, entry.bytes
        )
        if (
            len(content) != entry.bytes
            or hashlib.sha256(content).hexdigest() != entry.sha256
            or bool(identity.st_mode & stat.S_IXUSR) != entry.executable
        ):
            raise ArtifactError(
                "native CAD project entry differs from its manifest: %s"
                % entry.path
            )
        destination = destination_root.joinpath(*relative.parts)
        destination.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
        descriptor = os.open(
            str(destination), flags, 0o700 if entry.executable else 0o600
        )
        try:
            written = 0
            while written < len(content):
                written += os.write(descriptor, content[written:])
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
    copied_files, copied_directories = _inventory_exact_tree(destination_root)
    declared = {entry.path for entry in entries}
    if copied_files != declared or copied_directories != _declared_directories(declared):
        raise ArtifactError("isolated CAD project differs from its declared inventory")


def _is_verifier_authored_volatile_report(path: str) -> bool:
    """Return whether ``verify_project`` owns this non-reproducible report.

    The fresh verifier records wall-clock timing and the isolated project path
    in its pipeline report.  That record is useful during an interactive Make
    pass, but it is not a reproducible CAD deliverable.  Do not broaden this
    allowlist: source, geometry, JSON evidence, and every other report remain
    byte-sealed.  The per-part print-gate reports are not volatile; the gate
    compares them exactly apart from their directory-location metadata.
    """

    return path in {"measure/verification-pipeline.md", "measure/geometry-inspection.json"}


def _is_step_exchange_file(path: str) -> bool:
    return path.lower().endswith((".step", ".stp"))


# Each print gate opens its report with its own fixed title and echoes the
# argument vector it was given, which carries the project's location.  Nothing
# else in the file is location-bearing: the head line names the entry by
# basename, and every measurement is a number.
_PRINT_GATE_REPORTS = {
    "overhang": ("# Overhang and support\n", "--angle"),
    "thickness": ("# Thickness and hollow\n", "--nozzle"),
}


def _print_gate_report_kind(path: str) -> Optional[str]:
    match = re.fullmatch(r"measure/(overhang|thickness)-([^/]+)\.md", path)
    return match.group(1) if match is not None else None


def _print_gate_report_without_location(content: bytes, relative: str) -> bytes:
    """Normalize only the path-bearing argument line of a known report.

    Unlike the volatile timing-report exemption, every measurement, option,
    check, region and line of prose stays exact.  Unknown report formats fail
    closed.  The entry and the report must sit under the same project
    directory, and the entry must be the part the report is named for, so a
    report cannot be re-pointed at another part's geometry.
    """

    kind = _print_gate_report_kind(relative)
    if kind is None:  # pragma: no cover - callers check first
        raise ArtifactError("unsupported print gate report path")
    title, option = _PRINT_GATE_REPORTS[kind]
    try:
        lines = content.decode("utf-8").splitlines(keepends=True)
    except UnicodeError as exc:
        raise ArtifactError("invalid print gate report encoding") from exc
    if len(lines) < 7 or lines[:2] != [title, "\n"]:
        raise ArtifactError("unsupported print gate report format")
    invocation = re.fullmatch(
        r"`([^`\r\n]+) %s ([0-9]+(?:\.[0-9]+)?) --report ([^`\r\n]+)`\n"
        % re.escape(option),
        lines[2],
    )
    if invocation is None:
        raise ArtifactError("unsupported print gate report invocation")
    entry, value, report = invocation.groups()
    role = relative[len("measure/%s-" % kind) : -len(".md")]
    entry_name = PurePosixPath(entry).name
    if (
        entry_name not in (role + ".step.py", "part_" + role + ".step.py")
        or not report.endswith(relative)
        or entry[: -len(entry_name)] != report[: -len(relative)]
        or lines[3] != "\n"
        or not lines[4].startswith(entry_name + ": ")
    ):
        raise ArtifactError("print gate report path bindings differ")
    lines[2] = "`%s %s %s --report %s`\n" % (entry_name, option, value, relative)
    return "".join(lines).encode("utf-8")


def _assert_copied_inputs_unchanged(
    project_root: Path,
    entries: Sequence[ArtifactEntry],
    *,
    sealed_root: Optional[Path] = None,
) -> None:
    """Fail unless the verifier left every declared file as it found it.

    STEP exchange files are compared by their numbering-independent entity
    graph (``canonical_step_digest``) rather than by bytes: Open CASCADE hands
    out presentation-style entity ids in pointer order, so a faithful fresh
    re-export of the same model can differ byte-for-byte while describing the
    identical geometry, colours, and assembly. Known print-gate reports may
    change only their directory-location metadata, never measurements or check
    results. Every other declared file, and a STEP file whose graph changed,
    still fails closed. ``sealed_root`` is the
    exact sealed project the isolated copy was made from; without it STEP
    files stay byte-compared.
    """

    for entry in entries:
        relative = _safe_relative(entry.path, "native CAD project entry")
        if _is_verifier_authored_volatile_report(entry.path):
            # The verifier may rewrite the bytes, but the declared node must
            # remain one bounded regular file inside the isolated project.
            _, identity = _read_regular(
                project_root.joinpath(*relative.parts),
                "isolated CAD volatile report %s" % entry.path,
                MAX_NATIVE_CAD_VOLATILE_REPORT_BYTES,
            )
            if bool(identity.st_mode & stat.S_IXUSR) != entry.executable:
                raise ArtifactError(
                    "CAD verifier changed a declared report mode: %s" % entry.path
                )
            continue
        if sealed_root is not None and _print_gate_report_kind(entry.path):
            content, identity = _read_regular(
                project_root.joinpath(*relative.parts),
                "isolated print gate report",
                MAX_NATIVE_CAD_VOLATILE_REPORT_BYTES,
            )
            sealed, _ = _read_regular(
                sealed_root.joinpath(*relative.parts),
                "sealed print gate report",
                entry.bytes,
            )
            if (
                bool(identity.st_mode & stat.S_IXUSR) != entry.executable
                or len(sealed) != entry.bytes
                or hashlib.sha256(sealed).hexdigest() != entry.sha256
            ):
                raise ArtifactError(
                    "CAD verifier changed a declared project file: %s" % entry.path
                )
            if content != sealed and (
                _print_gate_report_without_location(content, entry.path)
                != _print_gate_report_without_location(sealed, entry.path)
            ):
                raise ArtifactError(
                    "CAD verifier changed a declared project file: %s" % entry.path
                )
            continue
        if sealed_root is not None and _is_step_exchange_file(entry.path):
            content, identity = _read_regular(
                project_root.joinpath(*relative.parts),
                "isolated CAD project entry %s" % entry.path,
                MAX_NATIVE_CAD_STEP_COMPARE_BYTES,
            )
            if bool(identity.st_mode & stat.S_IXUSR) != entry.executable:
                raise ArtifactError(
                    "CAD verifier changed a declared project file: %s" % entry.path
                )
            if (
                len(content) == entry.bytes
                and hashlib.sha256(content).hexdigest() == entry.sha256
            ):
                continue
            sealed, _ = _read_regular(
                sealed_root.joinpath(*relative.parts),
                "sealed CAD project entry %s" % entry.path,
                entry.bytes,
            )
            if (
                len(sealed) != entry.bytes
                or hashlib.sha256(sealed).hexdigest() != entry.sha256
            ):
                raise ArtifactError("sealed CAD project entry changed: %s" % entry.path)
            try:
                same_graph = canonical_step_equal(sealed, content)
            except StepCanonicalError:
                same_graph = False
            if not same_graph:
                raise ArtifactError(
                    "CAD verifier changed a declared project file: %s" % entry.path
                )
            continue
        content, identity = _read_regular(
            project_root.joinpath(*relative.parts),
            "isolated CAD project entry %s" % entry.path,
            entry.bytes,
        )
        if (
            len(content) != entry.bytes
            or hashlib.sha256(content).hexdigest() != entry.sha256
            or bool(identity.st_mode & stat.S_IXUSR) != entry.executable
        ):
            raise ArtifactError("CAD verifier changed a declared project file: %s" % entry.path)


@dataclass(frozen=True)
class CapturedVerifierStream:
    """One bounded stream plus an identity for all bytes that were drained."""

    content: bytes
    total_bytes: int
    sha256: str
    truncated: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.content, bytes):
            raise ContractError("captured CAD verifier output must be bytes")
        if type(self.total_bytes) is not int or self.total_bytes < len(self.content):
            raise ContractError("captured CAD verifier byte count is invalid")
        require_sha256(self.sha256, "captured CAD verifier output sha256")
        if type(self.truncated) is not bool or self.truncated != (
            self.total_bytes > len(self.content)
        ):
            raise ContractError("captured CAD verifier truncation marker is invalid")

    @classmethod
    def from_bytes(cls, content: bytes, maximum_bytes: int) -> "CapturedVerifierStream":
        if not isinstance(content, bytes):
            raise ContractError("captured CAD verifier output must be bytes")
        return cls(
            content=content[:maximum_bytes],
            total_bytes=len(content),
            sha256=hashlib.sha256(content).hexdigest(),
            truncated=len(content) > maximum_bytes,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "captured_text": self.content.decode("utf-8", errors="replace"),
            "captured_bytes": len(self.content),
            "total_bytes": self.total_bytes,
            "sha256": self.sha256,
            "truncated": self.truncated,
        }


@dataclass(frozen=True)
class VerifierProcessResult:
    """Dependency-injection boundary for the untrusted verifier process."""

    returncode: int
    stdout: CapturedVerifierStream
    stderr: CapturedVerifierStream
    duration_ms: int
    timed_out: bool = False

    def __post_init__(self) -> None:
        if type(self.returncode) is not int:
            raise ContractError("CAD verifier return code must be an integer")
        if not isinstance(self.stdout, CapturedVerifierStream) or not isinstance(
            self.stderr, CapturedVerifierStream
        ):
            raise ContractError("CAD verifier result requires bounded streams")
        if type(self.duration_ms) is not int or self.duration_ms < 0:
            raise ContractError("CAD verifier duration must be a nonnegative integer")
        if type(self.timed_out) is not bool:
            raise ContractError("CAD verifier timeout marker must be boolean")

    @classmethod
    def from_bytes(
        cls,
        returncode: int,
        stdout: bytes = b"",
        stderr: bytes = b"",
        *,
        duration_ms: int = 0,
        timed_out: bool = False,
        maximum_bytes: int = DEFAULT_NATIVE_CAD_OUTPUT_BYTES,
    ) -> "VerifierProcessResult":
        return cls(
            returncode=returncode,
            stdout=CapturedVerifierStream.from_bytes(stdout, maximum_bytes),
            stderr=CapturedVerifierStream.from_bytes(stderr, maximum_bytes),
            duration_ms=duration_ms,
            timed_out=timed_out,
        )


VerifierRunner = Callable[..., VerifierProcessResult]


class _Capture:
    def __init__(self, maximum_bytes: int) -> None:
        self.maximum_bytes = maximum_bytes
        self.content = bytearray()
        self.total_bytes = 0
        self.digest = hashlib.sha256()

    def drain(self, stream: Any) -> None:
        try:
            while True:
                chunk = stream.read(64 * 1024)
                if not chunk:
                    return
                self.total_bytes += len(chunk)
                self.digest.update(chunk)
                remaining = self.maximum_bytes - len(self.content)
                if remaining > 0:
                    self.content.extend(chunk[:remaining])
        finally:
            stream.close()

    def result(self) -> CapturedVerifierStream:
        return CapturedVerifierStream(
            content=bytes(self.content),
            total_bytes=self.total_bytes,
            sha256=self.digest.hexdigest(),
            truncated=self.total_bytes > len(self.content),
        )


def _join_drains(threads: Sequence[threading.Thread]) -> bool:
    """Join the output readers within the grace period; True when they ended."""

    for thread in threads:
        thread.join(STREAM_DRAIN_GRACE_SECONDS)
    return not any(thread.is_alive() for thread in threads)


def run_bounded_verifier(
    command: Sequence[str],
    *,
    cwd: Path,
    environment: Mapping[str, str],
    timeout_seconds: Optional[float],
    max_output_bytes: int,
) -> VerifierProcessResult:
    """Run without a shell while draining stdout and stderr into hard bounds."""

    started = time.monotonic()
    process = subprocess.Popen(
        list(command),
        cwd=str(cwd),
        env=dict(environment),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        close_fds=True,
        start_new_session=True,
    )
    if process.stdout is None or process.stderr is None:  # pragma: no cover - Popen contract
        process.kill()
        raise ArtifactError("CAD verifier output pipes are unavailable")
    stdout = _Capture(max_output_bytes)
    stderr = _Capture(max_output_bytes)
    threads = (
        threading.Thread(target=stdout.drain, args=(process.stdout,), daemon=True),
        threading.Thread(target=stderr.drain, args=(process.stderr,), daemon=True),
    )
    for thread in threads:
        thread.start()
    timed_out = False
    try:
        returncode = process.wait(timeout=timeout_seconds)
    except subprocess.TimeoutExpired:
        timed_out = True
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except (AttributeError, OSError):
            process.kill()
        returncode = process.wait()
    except BaseException:
        # Cancellation must reap the isolated verifier and its tools even when
        # token-budget runs have no wall-clock deadline.
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except (AttributeError, OSError):
            process.kill()
        process.wait()
        _join_drains(threads)
        raise
    if not _join_drains(threads):
        # The verifier is reaped, but something still holds the write end of a
        # pipe: a stray grandchild that escaped the process group. Joining it
        # without a bound is an unbounded hang inside the one place that is
        # supposed to bound the verifier, and the captured bytes cannot be
        # trusted to be complete either. Fail loudly instead of waiting.
        raise ArtifactError(
            "CAD verifier output pipes are still open %.0fs after the process "
            "exited; a stray child escaped the verifier process group"
            % STREAM_DRAIN_GRACE_SECONDS
        )
    duration_ms = max(0, int(round((time.monotonic() - started) * 1000)))
    return VerifierProcessResult(
        returncode=returncode,
        stdout=stdout.result(),
        stderr=stderr.result(),
        duration_ms=duration_ms,
        timed_out=timed_out,
    )


@dataclass(frozen=True)
class NativeCadGateEvidence:
    """Host-owned evidence for one exact NativeMade CAD verification."""

    passed: bool
    failure_code: Optional[str]
    made_sha256: str
    product_artifact_sha256: str
    cad_project_path: str
    cad_project_sha256: str
    verifier_sha256: str
    command: tuple[str, ...]
    returncode: int
    duration_ms: int
    timed_out: bool
    stdout: CapturedVerifierStream
    stderr: CapturedVerifierStream
    source_tree_unchanged: bool
    # The default pair is the tier that claims nothing.  It has to agree with
    # the default verifier_mode below: the two are checked against one policy,
    # so a default that named the full tier could never be used at all.
    verification_tier: str = NATIVE_CAD_NON_PRINT_READY_TIER
    legacy_full_tier_compatibility: bool = False
    evidence_stage: str = "make"
    schema_version: int = 3
    kind: str = NATIVE_CAD_GATE_KIND
    verifier_path: str = NATIVE_CAD_VERIFIER_PATH
    verifier_mode: str = NATIVE_CAD_VERIFIER_MODE
    receipt_sha256: str = field(init=False)

    def __post_init__(self) -> None:
        if type(self.schema_version) is not int or self.schema_version != 3:
            raise ContractError("native CAD gate schema_version must be 3")
        if self.kind != NATIVE_CAD_GATE_KIND:
            raise ContractError("native CAD gate kind is invalid")
        if type(self.passed) is not bool or type(self.source_tree_unchanged) is not bool:
            raise ContractError("native CAD gate booleans are invalid")
        if self.legacy_full_tier_compatibility is not False:
            raise ContractError(
                "legacy full-tier replay is retired: no gate can rerun a "
                "thickness-checked verifier that no longer exists"
            )
        if self.evidence_stage not in ("make", "playtest", "release"):
            raise ContractError("native CAD gate evidence stage is invalid")
        if self.passed != (self.failure_code is None):
            raise ContractError("native CAD gate result and failure code disagree")
        if self.failure_code is not None and (
            not isinstance(self.failure_code, str)
            or not self.failure_code
            or len(self.failure_code) > 64
        ):
            raise ContractError("native CAD gate failure code is invalid")
        for value, label in (
            (self.made_sha256, "native CAD gate Made sha256"),
            (self.product_artifact_sha256, "native CAD gate product sha256"),
            (self.cad_project_sha256, "native CAD gate project sha256"),
            (self.verifier_sha256, "native CAD gate verifier sha256"),
        ):
            require_sha256(value, label)
        _safe_relative(self.cad_project_path, "native CAD gate project path")
        if self.verifier_path != NATIVE_CAD_VERIFIER_PATH:
            raise ContractError("native CAD gate verifier path is invalid")
        policy = {
            NATIVE_CAD_FULL_TIER: _FULL_CAD_GATE_POLICY,
            NATIVE_CAD_NON_PRINT_READY_TIER: _NON_PRINT_READY_CAD_GATE_POLICY,
            NATIVE_CAD_UNVERIFIED_TIER: _UNVERIFIED_CAD_GATE_POLICY,
        }.get(self.verification_tier)
        if policy is None or self.verifier_mode != policy.verifier_mode:
            raise ContractError("native CAD gate verification tier is invalid")
        if not isinstance(self.command, tuple) or not self.command or not all(
            isinstance(item, str) and item for item in self.command
        ):
            raise ContractError("native CAD gate command is invalid")
        expected_command = (
            "<python>",
            NATIVE_CAD_VERIFIER_PATH,
            "<isolated-cad-project>",
            "--fresh",
            "--strict-fit",
            *policy.extra_arguments,
        )
        if self.verification_tier == NATIVE_CAD_UNVERIFIED_TIER:
            expected_command = ("<host>", "validate-geometry-disclosure")
            if self.passed or self.failure_code != "geometry-unverified" or self.returncode != 3 or not self.source_tree_unchanged or self.timed_out:
                raise ContractError("unverified CAD receipt cannot report a passing geometry verdict")
        if self.command != expected_command:
            raise ContractError("native CAD gate command differs from its tier")
        if (
            type(self.returncode) is not int
            or type(self.duration_ms) is not int
            or self.duration_ms < 0
        ):
            raise ContractError("native CAD gate process result is invalid")
        if type(self.timed_out) is not bool:
            raise ContractError("native CAD gate timeout marker is invalid")
        if not isinstance(self.stdout, CapturedVerifierStream) or not isinstance(
            self.stderr, CapturedVerifierStream
        ):
            raise ContractError("native CAD gate output is invalid")
        object.__setattr__(
            self,
            "receipt_sha256",
            hashlib.sha256(_canonical_json(self._identity_dict())).hexdigest(),
        )

    def _identity_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "kind": self.kind,
            "passed": self.passed,
            "failure_code": self.failure_code,
            "made_sha256": self.made_sha256,
            "product_artifact_sha256": self.product_artifact_sha256,
            "cad_project_path": self.cad_project_path,
            "cad_project_sha256": self.cad_project_sha256,
            "verifier_path": self.verifier_path,
            "verifier_sha256": self.verifier_sha256,
            "verifier_mode": self.verifier_mode,
            "verification_tier": self.verification_tier,
            "legacy_full_tier_compatibility": (
                self.legacy_full_tier_compatibility
            ),
            "evidence_stage": self.evidence_stage,
            "command": list(self.command),
            "returncode": self.returncode,
            "duration_ms": self.duration_ms,
            "timed_out": self.timed_out,
            "stdout": self.stdout.to_dict(),
            "stderr": self.stderr.to_dict(),
            "source_tree_unchanged": self.source_tree_unchanged,
        }

    def to_dict(self) -> dict[str, Any]:
        value = self._identity_dict()
        value["receipt_sha256"] = self.receipt_sha256
        return value

    @property
    def thickness_gate_required(self) -> bool:
        return self.verification_tier == NATIVE_CAD_FULL_TIER

    @property
    def print_ready_eligible(self) -> bool:
        """Whether the deterministic CAD receipt may support print-ready copy.

        Only the tier whose command actually opened the print gates, at the
        nozzle recorded in that command.  ``legacy_full_tier_compatibility`` is
        always false now, so a replayed historical receipt cannot reach here.
        """

        return (
            self.passed and self.thickness_gate_required
            and not self.legacy_full_tier_compatibility
        )

    @property
    def unverified_handoff(self) -> bool:
        return (self.verification_tier == NATIVE_CAD_UNVERIFIED_TIER
                and self.failure_code == "geometry-unverified" and not self.passed
                and self.source_tree_unchanged)


class NativeCadGateError(ArtifactError):
    """A failed CAD gate whose host evidence was durably recorded."""

    def __init__(
        self,
        failure_code: str,
        evidence: NativeCadGateEvidence,
        evidence_path: Path,
    ) -> None:
        super().__init__("native CAD gate failed: %s" % failure_code)
        self.failure_code = failure_code
        self.evidence = evidence
        self.evidence_path = evidence_path


def _evidence_path(
    host_state_root: Path, made: NativeMade, evidence_stage: str
) -> Path:
    if evidence_stage not in ("make", "playtest", "release"):
        raise ContractError("native CAD gate evidence stage is invalid")
    parent = host_state_root / "evidence" / evidence_stage
    current = host_state_root
    for part in ("evidence", evidence_stage):
        candidate = current / part
        try:
            identity = candidate.lstat()
        except FileNotFoundError:
            candidate.mkdir(mode=0o700)
            identity = candidate.lstat()
        except OSError as exc:
            raise ArtifactError("native CAD gate evidence directory is unavailable") from exc
        if stat.S_ISLNK(identity.st_mode) or not stat.S_ISDIR(identity.st_mode):
            raise ArtifactError("native CAD gate evidence directory is unsafe")
        os.chmod(candidate, 0o700)
        current = candidate
    return parent / ("r%04d-cad-gate.json" % made.round)


def _atomic_private_write(path: Path, content: bytes) -> None:
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=".%s." % path.name, suffix=".tmp", dir=str(path.parent)
    )
    temporary = Path(temporary_name)
    try:
        os.fchmod(descriptor, 0o600)
        written = 0
        while written < len(content):
            written += os.write(descriptor, content[written:])
        os.fsync(descriptor)
        os.close(descriptor)
        descriptor = -1
        os.replace(str(temporary), str(path))
        os.chmod(path, 0o600, follow_symlinks=False)
        directory_descriptor = os.open(
            str(path.parent), os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
        )
        try:
            os.fsync(directory_descriptor)
        finally:
            os.close(directory_descriptor)
    except OSError as exc:
        raise ArtifactError("native CAD gate evidence could not be persisted") from exc
    finally:
        if descriptor >= 0:
            os.close(descriptor)
        try:
            temporary.unlink()
        except FileNotFoundError:
            pass


def _isolated_geometry_unverified(project: Path) -> bool:
    path = project / "measure/geometry-inspection.json"
    if not path.exists():
        return False  # frozen verifier predates the structured sidecar
    content, _ = _read_regular(path, "isolated geometry inspection report", 1_000_000)
    try:
        value = json.loads(content, object_pairs_hook=_strict_object)
    except (ValueError, TypeError) as exc:
        raise ArtifactError("invalid geometry inspection report") from exc
    if not isinstance(value, dict) or value.get("status") not in ("passed", "failed", "unverified"):
        raise ArtifactError("invalid geometry inspection status")
    return value["status"] != "passed"


def verify_native_made_cad(
    made: NativeMade,
    *,
    run_root: Path,
    host_state_root: Path,
    expected_verifier_sha256: str,
    runner: Optional[VerifierRunner] = None,
    python_executable: str = sys.executable,
    timeout_seconds: Optional[float] = DEFAULT_NATIVE_CAD_TIMEOUT_SECONDS,
    max_output_bytes: int = DEFAULT_NATIVE_CAD_OUTPUT_BYTES,
    legacy_full_tier_validator: Optional[Callable[[], None]] = None,
    evidence_stage: str = "make",
    require_print_ready: bool = False,
) -> NativeCadGateEvidence:
    """Run the final CAD gate on an isolated copy and persist host evidence.

    ``expected_verifier_sha256`` must come from the trusted AgentRun input
    checkpoint, not from the agent-writable run tree.
    """

    if not isinstance(made, NativeMade):
        raise ContractError("native CAD gate requires NativeMade")
    require_sha256(expected_verifier_sha256, "expected CAD verifier sha256")
    if (
        not isinstance(python_executable, str)
        or not python_executable
        or "\x00" in python_executable
    ):
        raise ContractError("native CAD gate Python executable is invalid")
    if timeout_seconds is not None and (
        not isinstance(timeout_seconds, (int, float))
        or isinstance(timeout_seconds, bool)
        or timeout_seconds <= 0
        or timeout_seconds > 86_400
    ):
        raise ContractError("native CAD gate timeout is invalid")
    if (
        type(max_output_bytes) is not int
        or not 1 <= max_output_bytes <= MAX_NATIVE_CAD_OUTPUT_BYTES
    ):
        raise ContractError("native CAD gate output limit is invalid")
    if legacy_full_tier_validator is not None:
        raise ContractError(
            "legacy full-tier replay is retired: the thickness-checked "
            "verifier it would rerun no longer exists"
        )
    if type(require_print_ready) is not bool:
        raise ContractError("native CAD print-ready requirement must be boolean")
    if evidence_stage not in ("make", "playtest", "release"):
        raise ContractError("native CAD gate evidence stage is invalid")

    root = _canonical_directory(run_root, "native CAD gate run root")
    host_root = _canonical_directory(
        host_state_root, "native CAD gate host state root"
    )
    if _is_within(root, host_root) or _is_within(host_root, root):
        raise ArtifactError("native CAD gate run and host-state roots must not overlap")
    if stat.S_IMODE(host_root.stat().st_mode) != 0o700:
        raise ArtifactError("native CAD gate host state root permissions must be 0700")
    evidence_path = _evidence_path(host_root, made, evidence_stage)

    product_root = _validate_exact_product_tree(made, root)
    legacy_full_tier_compatibility = False
    gate_policy = _cad_gate_policy(made, product_root)
    project_relative = _safe_relative(made.cad_project_path, "native Made CAD project")
    project_root = _checked_directory(
        product_root, project_relative, "native Made CAD project"
    )
    entries = _cad_entries(made)
    project_files, project_directories = _inventory_exact_tree(project_root)
    declared_project_files = {entry.path for entry in entries}
    if (
        project_files != declared_project_files
        or not _declared_directories(declared_project_files)
        <= project_directories
    ):
        raise NativeMadeTreeGateError(
            "native Made CAD project changed after proposal finalization"
        )
    project_sha256 = _entries_sha256(entries)

    verifier_relative = _safe_relative(NATIVE_CAD_VERIFIER_PATH, "native CAD verifier")
    verifier_parent = _checked_directory(
        root, verifier_relative.parent, "native CAD verifier directory"
    )
    verifier_path = verifier_parent / verifier_relative.name
    verifier_bytes, verifier_identity = _read_regular(
        verifier_path, "native CAD verifier", MAX_NATIVE_CAD_VERIFIER_BYTES
    )
    verifier_sha256 = hashlib.sha256(verifier_bytes).hexdigest()
    if verifier_sha256 != expected_verifier_sha256:
        raise ArtifactError("native CAD verifier differs from its trusted input hash")
    if not verifier_identity.st_mode & stat.S_IXUSR:
        raise ArtifactError("native CAD verifier is not executable")

    if gate_policy.tier == NATIVE_CAD_UNVERIFIED_TIER:
        # This is acceptance of a disclosed prototype, not CAD verification.
        # Do not retry the same interrupted kernel as a host Release gate.
        _validate_exact_product_tree(made, root)
        empty = CapturedVerifierStream.from_bytes(b"", max_output_bytes)
        evidence = NativeCadGateEvidence(
            passed=False, failure_code="geometry-unverified", made_sha256=made.made_sha256,
            product_artifact_sha256=made.product_manifest.artifact_sha256,
            cad_project_path=made.cad_project_path, cad_project_sha256=project_sha256,
            verifier_sha256=verifier_sha256, command=("<host>", "validate-geometry-disclosure"),
            returncode=3, duration_ms=0, timed_out=False, stdout=empty, stderr=empty,
            source_tree_unchanged=True, verification_tier=gate_policy.tier,
            verifier_mode=gate_policy.verifier_mode, evidence_stage=evidence_stage,
        )
        _atomic_private_write(evidence_path, _canonical_json(evidence.to_dict()) + b"\n")
        return evidence

    normalized_command = (
        "<python>",
        NATIVE_CAD_VERIFIER_PATH,
        "<isolated-cad-project>",
        "--fresh",
        "--strict-fit",
        *gate_policy.extra_arguments,
    )
    selected_runner = runner or run_bounded_verifier
    result: Optional[VerifierProcessResult] = None
    source_unchanged = True
    failure_code: Optional[str] = None
    with tempfile.TemporaryDirectory(prefix="workshop-native-cad-gate-") as temporary:
        temporary_root = Path(temporary).resolve()
        isolated_project = temporary_root / "project"
        _copy_declared_project(project_root, isolated_project, entries)
        # Catch an input race before giving control to another process.
        _validate_exact_product_tree(made, root)
        command = (
            python_executable,
            str(verifier_path),
            str(isolated_project),
            "--fresh",
            "--strict-fit",
            *gate_policy.extra_arguments,
        )
        environment = dict(minimal_tool_environment())
        environment["TMPDIR"] = str(temporary_root)
        environment["WORKSHOP_GEOMETRY_CACHE"] = "0"
        try:
            candidate = selected_runner(
                command,
                cwd=temporary_root,
                environment=environment,
                timeout_seconds=DEFAULT_NATIVE_CAD_TIMEOUT_SECONDS if timeout_seconds is None else float(timeout_seconds),
                max_output_bytes=max_output_bytes,
            )
            if not isinstance(candidate, VerifierProcessResult):
                raise ArtifactError("native CAD verifier runner returned an invalid result")
            if any(
                len(stream.content) > max_output_bytes
                for stream in (candidate.stdout, candidate.stderr)
            ):
                raise ArtifactError("native CAD verifier runner exceeded its output bound")
            result = candidate
        except (ArtifactError, ContractError):
            raise
        except Exception as exc:
            raise ArtifactError("native CAD verifier could not be invoked") from exc

        try:
            _validate_exact_product_tree(made, root)
        except (ArtifactError, ContractError):
            source_unchanged = False
            failure_code = "sealed-product-changed"
        if source_unchanged:
            try:
                _assert_copied_inputs_unchanged(
                    isolated_project, entries, sealed_root=project_root
                )
            except (ArtifactError, ContractError):
                failure_code = "declared-cad-output-changed"
        if failure_code is None:
            if result.timed_out:
                failure_code = "verifier-timeout"
            elif result.stdout.truncated or result.stderr.truncated:
                failure_code = "verifier-output-limit"
            elif result.returncode != 0:
                failure_code = "verifier-nonzero"
            elif _isolated_geometry_unverified(isolated_project):
                failure_code = "geometry-unverified-requires-disclosure"
            elif require_print_ready and gate_policy.tier != NATIVE_CAD_FULL_TIER:
                # The lower tier may pass every digital check it declared, but
                # it never opened the print gates, so it cannot advance a
                # workflow whose terminal artifact is a ready-to-print handoff.
                failure_code = "cad-not-print-ready"

    if result is None:  # pragma: no cover - guarded above
        raise ArtifactError("native CAD verifier produced no process result")
    evidence = NativeCadGateEvidence(
        passed=failure_code is None,
        failure_code=failure_code,
        made_sha256=made.made_sha256,
        product_artifact_sha256=made.product_manifest.artifact_sha256,
        cad_project_path=made.cad_project_path,
        cad_project_sha256=project_sha256,
        verifier_sha256=verifier_sha256,
        command=normalized_command,
        returncode=result.returncode,
        duration_ms=result.duration_ms,
        timed_out=result.timed_out,
        stdout=result.stdout,
        stderr=result.stderr,
        source_tree_unchanged=source_unchanged,
        verification_tier=gate_policy.tier,
        verifier_mode=gate_policy.verifier_mode,
        legacy_full_tier_compatibility=legacy_full_tier_compatibility,
        evidence_stage=evidence_stage,
    )
    _atomic_private_write(evidence_path, _canonical_json(evidence.to_dict()) + b"\n")
    if not evidence.passed:
        raise NativeCadGateError(evidence.failure_code or "unknown", evidence, evidence_path)
    return evidence


__all__ = [
    "CapturedVerifierStream",
    "DEFAULT_NATIVE_CAD_OUTPUT_BYTES",
    "DEFAULT_NATIVE_CAD_TIMEOUT_SECONDS",
    "NATIVE_CAD_GATE_KIND",
    "NATIVE_MADE_REQUIRED_ROOT_FILES",
    "NATIVE_CAD_FULL_TIER",
    "NATIVE_CAD_NON_PRINT_READY_TIER",
    "NATIVE_CAD_GATE_NOZZLE_MM",
    "NATIVE_CAD_GATE_OVERHANG_ANGLE_DEG",
    "NATIVE_CAD_LEGACY_FULL_VERIFIER_MODE",
    "NATIVE_CAD_PRINT_GATES_VERIFIER_MODE",
    "NATIVE_CAD_VERIFIER_MODE",
    "NATIVE_CAD_VERIFIER_PATH",
    "NativeCadGateError",
    "NativeCadGateEvidence",
    "VerifierProcessResult",
    "run_bounded_verifier",
    "verify_native_made_cad",
]
