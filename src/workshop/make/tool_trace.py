"""What a traced seal step loaded, read and wrote (ADR 0098, 2026-12-01).

``tool_trace_site/sitecustomize.py`` makes every Python process of a step
append the paths it opens, imports and starts to a trace directory. This
module turns those lines into the step's closure, the part of its reuse key
that only running it can tell:

- ``tools``: every file under a tool root (the seal's tool snapshot, a run's
  skills) the step read or imported, by content hash, its root written as a
  placeholder so the same tools in another worktree give the same key;
- ``project``: every Proof file it read that it did not write, every file
  of the design folder around the Proof it read (``../CONTRACT.md``), and
  the Proof's own CAD files a native kernel may read unseen;
- ``complete``: False when a Python process could have run unseen (a child
  started with ``-E``, ``-I`` or ``-S``, or with an environment that drops
  the trace and no inline source), or when no process was traced at all.
  An incomplete closure is never reused.

It never keys on what a step wrote or measured: written files are left out
of the closure, and only their bytes are kept, to check that a reused
step's outputs are still the ones its pass left.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
from pathlib import Path
from typing import Any, Iterable, Mapping, Optional

TRACE_ENV = "WORKSHOP_TOOL_TRACE"
SITE_DIR = Path(__file__).resolve().with_name("tool_trace_site")
# Proof paths a step's closure and outputs never hold: CAD caches, which are
# content-keyed (``__cadgen__``, cadcache's ``.cache``), so a hit gives what a
# rerun on the same cache would, and the approved copies a seal writes after
# its batch.
EXCLUDED_DIRS = ("__cadgen__", ".cache", "approved", "__pycache__", ".git")
# CAD files OCCT reads in native code, which no audit hook sees.
CAD_SUFFIXES = (".step", ".stp", ".brep")
_PYTHON = re.compile(r"(^|/)python[0-9.]*$")
_UNSEEN_FLAGS = ("-E", "-I", "-S")


def overlay(trace_dir: Path) -> dict:
    """The variables that trace a step: the trace directory, and the trace
    site, which a runner puts first on ``PYTHONPATH``."""

    return {TRACE_ENV: str(trace_dir), "PYTHONPATH": str(SITE_DIR)}


def sha256_file(path: Path) -> Optional[str]:
    digest = hashlib.sha256()
    try:
        with open(path, "rb") as handle:
            for block in iter(lambda: handle.read(1 << 20), b""):
                digest.update(block)
    except OSError:
        return None
    return digest.hexdigest()


def read_traces(trace_dir: Path) -> dict:
    """Every traced process's lines: ``{"processes", "reads", "writes", "spawns"}``."""

    processes, reads, writes, spawns = [], set(), set(), []
    for item in sorted(Path(trace_dir).glob("*.trace")):
        try:
            lines = item.read_text(encoding="utf-8").splitlines()
        except (OSError, UnicodeError):
            continue
        for line in lines:
            try:
                kind, value, *rest = json.loads(line)
            except (ValueError, TypeError):
                continue  # a line cut short by a killed process
            if kind == "process":
                processes.append({"argv": value, "executable": rest[0] if rest else None})
            elif kind == "read" and isinstance(value, str):
                reads.add(value)
            elif kind == "write" and isinstance(value, str):
                writes.add(value)
            elif kind == "spawn" and isinstance(value, Mapping):
                spawns.append(value)
    return {"processes": processes, "reads": reads, "writes": writes, "spawns": spawns}


def unseen_spawns(spawns: Iterable[Mapping[str, Any]]) -> list:
    """The Python processes a trace could not follow: started without the
    trace (an inline ``-c`` source, which its traced parent read, excepted)
    or with a flag that skips ``sitecustomize`` or ``PYTHONPATH``."""

    unseen = []
    for spawn in spawns:
        argv = [str(item) for item in spawn.get("argv") or ()]
        if not argv or not _PYTHON.search(argv[0]):
            continue
        flags = []
        for item in argv[1:]:
            if not item.startswith("-") or item == "-":
                break
            flags.append(item)
            if item in ("-c", "-m"):
                break
        inline = "-c" in flags
        skipped = any(flag in _UNSEEN_FLAGS or (len(flag) > 2 and flag[0] == "-" and flag[1] != "-"
                                                and any(c in flag[1:] for c in "EIS"))
                      for flag in flags if flag not in ("-c", "-m"))
        if (not spawn.get("traced") and not inline) or (skipped and not inline):
            unseen.append(argv[:4])
    return unseen


def _source_of(path: Path) -> Path:
    """A cached ``__pycache__/name.cpython-XY.pyc`` stands for its ``name.py``."""

    if path.suffix == ".pyc" and path.parent.name == "__pycache__":
        return path.parent.parent / (path.name.split(".", 1)[0] + ".py")
    return path


def _inside(path: Path, root: Path) -> Optional[str]:
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return None


def _excluded(relative: str) -> bool:
    return any(part in EXCLUDED_DIRS for part in relative.split("/"))


def generated(project: Path, relative: str) -> bool:
    """A CAD file a source builds (``x.step`` beside ``x.step.py``) or its log."""

    name = relative[:-4] if relative.endswith(".log") else relative
    return name.endswith(CAD_SUFFIXES) and (Path(project) / (name + ".py")).is_file()


def tool_label(path: Path, roots: Mapping[str, Path]) -> Optional[str]:
    """``<ROOT>/relative`` for a path under one of ``roots`` (the deepest)."""

    best = None
    for label, root in roots.items():
        relative = _inside(path, Path(root))
        if relative is not None and (best is None or len(str(root)) > len(str(best[1]))):
            best = (label, root, relative)
    return None if best is None else "%s/%s" % (best[0], best[2])


def tool_path(label: str, roots: Mapping[str, Path]) -> Optional[Path]:
    head, _, relative = label.partition("/")
    root = roots.get(head)
    return None if root is None else Path(root) / relative


def project_cad_files(project: Path) -> list:
    """The Proof's CAD files no source builds, outside measure/: a native
    kernel may read them unseen, so they join every closure."""

    project = Path(project)
    found = []
    for path in sorted(project.rglob("*")):
        if not path.is_file() or path.suffix.lower() not in CAD_SUFFIXES:
            continue
        relative = path.relative_to(project).as_posix()
        if _excluded(relative) or relative.split("/", 1)[0] == "measure" or generated(project, relative):
            continue
        found.append(relative)
    return found


def closure(traces: Mapping[str, Any], roots: Mapping[str, Path], project: Path,
            *, written: Iterable[str] = (), ignore: Iterable[Path] = ()) -> dict:
    """The step's closure from its traces (see the module docstring)."""

    project = Path(project).resolve()
    ignore = [Path(item).resolve() for item in ignore]
    written = set(written)
    for path in traces["writes"]:
        relative = _inside(Path(path), project)
        if relative is not None:
            written.add(relative)
    tools, inputs = {}, {}
    for raw in sorted(traces["reads"]):
        path = _source_of(Path(raw))
        if any(_inside(path, item) is not None for item in ignore):
            continue
        label = tool_label(path, roots)
        if label is not None:
            if path.is_file():
                tools[label] = sha256_file(path)
            continue
        relative = _inside(path, project)
        if relative is None:
            # The design folder beside the Proof: its contract and images.
            beside = _inside(path, project.parent)
            if beside is not None and not _excluded(beside) and path.is_file():
                inputs["../" + beside] = sha256_file(path)
            continue
        if relative in written or _excluded(relative) or generated(project, relative):
            continue
        if path.is_file():
            inputs[relative] = sha256_file(path)
    for relative in project_cad_files(project):
        if relative not in written:
            inputs.setdefault(relative, sha256_file(project / relative))
    unseen = unseen_spawns(traces["spawns"])
    return {"tools": tools, "project": inputs, "complete": bool(traces["processes"]) and not unseen,
            **({"unseen": unseen} if unseen else {})}


def rehash(recorded: Mapping[str, Any], roots: Mapping[str, Path], project: Path) -> dict:
    """``recorded``'s closure with each file's bytes as they are now (None
    where a file is gone or its root unknown), for an equal-key check."""

    project = Path(project)
    tools = {}
    for label in recorded.get("tools") or {}:
        path = tool_path(label, roots)
        tools[label] = None if path is None else sha256_file(path)
    inputs = {relative: sha256_file(project / relative) for relative in recorded.get("project") or {}}
    # ("../name", a file of the design folder beside the Proof, resolves the same way.)
    # A CAD file added since is read unseen as well.
    for relative in project_cad_files(project):
        inputs.setdefault(relative, sha256_file(project / relative))
    return {"tools": tools, "project": inputs}


def written_since(project: Path, started_ns: int, *, ignore: Iterable[Path] = ()) -> dict:
    """Every Proof file (CAD caches and ``ignore`` aside) modified at or
    after ``started_ns``, by content hash: what the step wrote."""

    project = Path(project).resolve()
    ignore = [Path(item).resolve() for item in ignore]
    found = {}
    for current, directories, files in os.walk(project):
        base = Path(current)
        directories[:] = sorted(name for name in directories if name not in EXCLUDED_DIRS
                                and not any(base / name == item for item in ignore))
        for name in sorted(files):
            path = base / name
            if any(path == item for item in ignore):
                continue
            try:
                if path.stat().st_mtime_ns < started_ns:
                    continue
            except OSError:
                continue
            found[path.relative_to(project).as_posix()] = sha256_file(path)
    return found


_FINGERPRINT_SOURCE = """\
import json, sys
from importlib import metadata
def version(name):
    try:
        return metadata.version(name)
    except Exception:
        return None
print(json.dumps({"python": sys.version, "implementation": sys.implementation.name,
                  "ocp": version("cadquery-ocp"), "build123d": version("build123d"),
                  "numpy": version("numpy"), "trimesh": version("trimesh")}, sort_keys=True))
"""
_FINGERPRINTS: dict = {}


def environment_fingerprint(python: str, lock: Optional[Path]) -> dict:
    """What the step's interpreter and installed packages are: the Python
    version, the CAD kernel's and build123d's versions and the bytes of
    ``uv.lock``, which pins every other installed package."""

    cache_key = (str(python), str(lock))
    if cache_key not in _FINGERPRINTS:
        try:
            done = subprocess.run([str(python), "-I", "-c", _FINGERPRINT_SOURCE], capture_output=True,
                                  text=True, timeout=120)
            found = json.loads(done.stdout) if done.returncode == 0 else {"error": done.returncode}
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            found = {"error": type(exc).__name__}
        found["uv_lock"] = sha256_file(lock) if lock is not None else None
        _FINGERPRINTS[cache_key] = found
    return dict(_FINGERPRINTS[cache_key])
