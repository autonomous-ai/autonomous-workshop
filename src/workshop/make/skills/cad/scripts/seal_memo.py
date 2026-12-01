"""One seal batch runs each slow sub-check once (Workshop ADR 0098, 2026-12-01).

A seal's design batch runs `verify_project --preflight-only`, then
`make_round --print-gates-only`, then the full `verify_project`. Each of
them ran the same kit sub-checks on the same bytes again: Kyoto r14 ran
`kit_sheets.py check` three times and `check_landmarks.py`,
`kit_tree.py --final`, `kit_print.py layout` and `kit_manual.py` twice,
about 1.5 h of one seal.

While a seal batch runs it names a memo directory in `WORKSHOP_SEAL_MEMO`.
`run` then answers one of `MEMO_TOOLS` from an earlier exit-0 run of the
same command, in the same directory, with the same environment, when
every file that run wrote or read in the project is still the bytes that
run left; otherwise it runs the command, as without a memo. A failure is
never kept, and a memo is never kept past its batch. Every answer from the
memo hands the batch's trace (`WORKSHOP_TOOL_TRACE`) the trace of the run
it stands for, so a step's closure still names every tool file it relied
on. Without both variables this module only runs the command.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
import time
from pathlib import Path
from typing import Callable, Optional, Sequence

MEMO_ENV = "WORKSHOP_SEAL_MEMO"
TRACE_ENV = "WORKSHOP_TOOL_TRACE"
# The sub-checks a seal batch repeated on the same bytes. Each gives the
# same exit and writes the same bytes from the same inputs.
MEMO_TOOLS = ("check_landmarks.py", "kit_tree.py", "kit_sheets.py", "kit_print.py", "kit_manual.py")
# Variables that decide what such a check does.
MEMO_ENV_KEYS = ("WORKSHOP_FIT_TABLE", "OMP_NUM_THREADS", "WORKSHOP_OCC_THREADS", "CADGEN_WARM", "PYTHONHASHSEED")
SKIPPED_DIRS = ("__cadgen__", ".cache", "__pycache__", ".git", "approved")
CAD_SUFFIXES = (".step", ".stp", ".brep")

# What `run` returns: exit code, stdout, stderr (None when not captured).
Result = tuple


def active() -> bool:
    memo, trace = os.environ.get(MEMO_ENV), os.environ.get(TRACE_ENV)
    return bool(memo and trace and os.path.isdir(memo) and os.path.isdir(trace))


def kept(argv: Sequence[str]) -> bool:
    return len(argv) > 1 and Path(str(argv[1])).name in MEMO_TOOLS


def _sha256(path: Path) -> Optional[str]:
    digest = hashlib.sha256()
    try:
        with open(path, "rb") as handle:
            for block in iter(lambda: handle.read(1 << 20), b""):
                digest.update(block)
    except OSError:
        return None
    return digest.hexdigest()


def _absolute(item: str, cwd: Path) -> str:
    candidate = Path(item) if os.path.isabs(item) else cwd / item
    return str(candidate.resolve()) if candidate.exists() else item


def memo_key(argv: Sequence[str], cwd: Path, environment: dict) -> str:
    document = {"argv": [_absolute(str(item), cwd) for item in argv], "cwd": str(cwd.resolve()),
                "env": {name: environment.get(name) for name in MEMO_ENV_KEYS}}
    return hashlib.sha256(json.dumps(document, sort_keys=True).encode("utf-8")).hexdigest()


def _inside(path: Path, root: Path) -> Optional[str]:
    try:
        relative = path.resolve().relative_to(root).as_posix()
    except (OSError, ValueError):
        return None
    return None if any(part in SKIPPED_DIRS for part in relative.split("/")) else relative


def _state(root: Path, started_ns: int, trace_dir: Path) -> dict:
    """The project files the run wrote (modified since it started) or read
    (by its trace), and every CAD file a native kernel reads unseen, by
    their bytes now."""

    names = set()
    for current, directories, files in os.walk(root):
        directories[:] = [name for name in directories if name not in SKIPPED_DIRS]
        for name in files:
            path = Path(current) / name
            try:
                stat = path.stat()
            except OSError:
                continue
            if stat.st_mtime_ns >= started_ns or path.suffix.lower() in CAD_SUFFIXES:
                names.add(path.relative_to(root).as_posix())
    for trace in sorted(trace_dir.glob("*.trace")):
        try:
            lines = trace.read_text(encoding="utf-8").splitlines()
        except (OSError, UnicodeError):
            continue
        for line in lines:
            try:
                kind, value = json.loads(line)[:2]
            except (ValueError, TypeError):
                continue
            if kind in ("read", "write") and isinstance(value, str):
                relative = _inside(Path(value), root)
                if relative is not None and (root / relative).is_file():
                    names.add(relative)
    return {name: _sha256(root / name) for name in sorted(names)}


def _cad_files(root: Path) -> set:
    found = set()
    for current, directories, files in os.walk(root):
        directories[:] = [name for name in directories if name not in SKIPPED_DIRS]
        found.update((Path(current) / name).relative_to(root).as_posix() for name in files
                     if Path(name).suffix.lower() in CAD_SUFFIXES)
    return found


def _holds(root: Path, state: dict) -> bool:
    """Every file the run left is still its bytes, and no CAD file came since."""

    if not _cad_files(root) <= set(state):
        return False
    return all(_sha256(root / name) == digest for name, digest in state.items())


def _hand_over(traces: dict) -> None:
    """Give the batch's own trace the trace of the run the memo answers for."""

    target = Path(os.environ[TRACE_ENV])
    tag = os.urandom(6).hex()
    for name, content in traces.items():
        (target / ("memo-%s-%s" % (tag, name))).write_text(content, encoding="utf-8")


def run(argv: Sequence[str], cwd: Path, execute: Callable[[dict], Result], environment: dict) -> tuple:
    """``(result, replayed)``. ``execute(env)`` runs the command with ``env``
    and returns ``(exit code, stdout, stderr)``."""

    cwd = Path(cwd).resolve()
    if not (active() and kept(argv)):
        return execute(environment), False
    memo = Path(os.environ[MEMO_ENV])
    key = memo_key(argv, cwd, environment)
    entry_path = memo / ("%s.json" % key)
    try:
        entry = json.loads(entry_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        entry = None
    if isinstance(entry, dict) and _holds(cwd, entry["state"]):
        _hand_over(entry["traces"])
        return (0, entry["stdout"], entry["stderr"]), True
    trace_dir = Path(tempfile.mkdtemp(prefix="memo-trace-", dir=memo))
    try:
        started_ns = time.time_ns()
        result = execute({**environment, TRACE_ENV: str(trace_dir)})
        traces = {item.name: item.read_text(encoding="utf-8") for item in sorted(trace_dir.glob("*.trace"))}
        state = _state(cwd, started_ns, trace_dir) if result[0] == 0 and traces else None
    finally:
        shutil.rmtree(trace_dir, ignore_errors=True)
    _hand_over(traces)
    if state is not None:
        document = {"argv": [str(item) for item in argv], "cwd": str(cwd), "stdout": result[1],
                    "stderr": result[2], "state": state, "traces": traces}
        temporary = entry_path.with_name(entry_path.name + ".%d.tmp" % os.getpid())
        temporary.write_text(json.dumps(document), encoding="utf-8")
        os.replace(temporary, entry_path)
    return result, False
