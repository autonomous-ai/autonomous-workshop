"""The two-run test that admits a seal step kind to reuse (ADR 0098, 2026-12-01).

A seal reuses a step's pass only for a kind in
``seeded_batch.DETERMINISTIC_STEPS``. This tool is the proof a kind needs:
it runs each step of a Proof's design plan twice, in separate processes,
from a cold CAD cache each time, and compares what the two runs give: the
step's status and exit, and every file it wrote, byte for byte once the
timings the step records about itself are taken out (``normalized``).
A step is deterministic only when both runs pass and agree on all of it.

It runs on a copy, never on a Proof under design: it deletes the copy's
``__cadgen__`` and cadcache's ``.cache`` before each run. Run it with one
CAD thread and one cadcache job (``CADCACHE_JOBS=1``)::

    python -m workshop.make.seal_determinism COPY --contract CONTRACT.md \\
        --nozzle 0.4 --out evidence.json [--kinds tree print-gates ...]

The evidence it writes names the tool snapshot (``seal_proof``'s pin, when
set), the interpreter's fingerprint and, per step, both runs' outcomes and
any file that differed.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import sys
import time
from pathlib import Path
from typing import Any, Iterable, Mapping, Optional, Sequence

from workshop.make import seeded_batch

# What a step records about its own run: when and how long. Nothing else
# is taken out of a file before two runs' bytes are compared.
_TIMING_LINES = (
    re.compile(r"^- (Recorded|Elapsed|Started|Finished):.*$", re.MULTILINE),
)
_ISO_TIME = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?(Z|[+-]\d{2}:\d{2})?")
_SECONDS = re.compile(r"(?<![\w.])\d+(\.\d+)?(\s?s\b|s\))")
_TABLE_SECONDS = re.compile(r"\|\s*-?\d+(\.\d+)?\s*\|\s*$", re.MULTILINE)
_TIMING_KEY = re.compile(r"(second|elapsed|duration|_s$|_at$|_ns$|time|started|ended|finished|wall)", re.I)


def _strip_json(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {key: ("<timing>" if _TIMING_KEY.search(str(key)) else _strip_json(item))
                for key, item in value.items()}
    if isinstance(value, list):
        return [_strip_json(item) for item in value]
    return value


def normalized(content: bytes, name: str) -> bytes:
    """``content`` without the timings a step records about its run: a JSON
    file's timing keys, a text file's timestamps, durations and a
    verification table's seconds column. Any other byte is compared."""

    if name.endswith(".json"):
        try:
            return json.dumps(_strip_json(json.loads(content)), sort_keys=True).encode("utf-8")
        except (ValueError, UnicodeError):
            pass
    if name.endswith((".md", ".txt", ".log", ".json")):
        try:
            text = content.decode("utf-8")
        except UnicodeError:
            return content
        for pattern in _TIMING_LINES:
            text = pattern.sub("<timing>", text)
        text = _ISO_TIME.sub("<time>", text)
        text = _TABLE_SECONDS.sub("| <s> |", text)
        text = _SECONDS.sub("<s>", text)
        return text.encode("utf-8")
    return content


def _digest(project: Path, outputs: Iterable[str]) -> dict:
    found = {}
    for name in sorted(outputs):
        path = Path(project) / name
        try:
            content = path.read_bytes()
        except OSError:
            found[name] = None
            continue
        found[name] = hashlib.sha256(normalized(content, name)).hexdigest()
    return found


def _cold(project: Path) -> None:
    for cache in ("__cadgen__", ".cache"):
        shutil.rmtree(Path(project) / cache, ignore_errors=True)


def run_twice(steps: Sequence[seeded_batch.Step], project: Path, policy: seeded_batch.ReusePolicy, *,
              runner=seeded_batch.subprocess_runner, kinds: Optional[Iterable[str]] = None) -> dict:
    """Each step of ``steps`` (of ``kinds``, all by default) run twice from a
    cold cache; ``{step id: {"kind", "runs": [...], "deterministic", "differences"}}``."""

    kinds = None if kinds is None else set(kinds)
    chosen = [step for step in steps if kinds is None or seeded_batch.step_kind(step.id) in kinds]
    runs: dict = {step.id: [] for step in chosen}
    for _ in range(2):
        _cold(project)
        for layer in seeded_batch.LAYERS:
            for step in (item for item in chosen if item.layer == layer):
                started = time.monotonic()
                record = seeded_batch.run_batch([step], project, runner=runner, policy=policy,
                                                plan_name="determinism")
                entry = record["steps"][0]
                runs[step.id].append({"status": entry["status"], "exit_code": entry.get("exit_code"),
                                      "seconds": round(time.monotonic() - started, 1),
                                      "outputs": _digest(project, entry.get("outputs") or {})})
    result = {}
    for step in chosen:
        first, second = runs[step.id]
        differences = sorted(name for name in set(first["outputs"]) | set(second["outputs"])
                             if first["outputs"].get(name) != second["outputs"].get(name))
        same = (first["status"] == second["status"] == seeded_batch.PASS
                and first["exit_code"] == second["exit_code"] and not differences)
        result[step.id] = {"kind": seeded_batch.step_kind(step.id), "runs": runs[step.id],
                           "deterministic": same, "differences": differences}
    return result


def proven_kinds(evidence: Mapping[str, Any]) -> set:
    """The kinds every one of whose steps in ``evidence`` agreed twice."""

    kinds: dict = {}
    for item in (evidence.get("steps") or {}).values():
        kinds.setdefault(item["kind"], []).append(bool(item.get("deterministic")))
    return {kind for kind, results in kinds.items() if results and all(results)}


def main(argv: Optional[Sequence[str]] = None) -> int:
    from workshop.wish.seed import contract_geometry_ids, contract_is_moving, contract_is_powered

    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("project", type=Path, help="a copy of the Proof (its __cadgen__ is deleted)")
    parser.add_argument("--contract", type=Path, required=True)
    parser.add_argument("--nozzle", type=float, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--kinds", nargs="*", help="step kinds to run (default: every step of the plan)")
    args = parser.parse_args(argv)
    project, contract = args.project.resolve(), args.contract.resolve()
    seal = _seal_proof()
    design_contract = seal.read_contract(contract)
    inputs = seeded_batch.PlanInputs(
        project=project, python=sys.executable, skills_root=seeded_batch.repo_root() / "src/workshop/make/skills",
        contract_path=contract, roles=contract_geometry_ids(design_contract), nozzle=args.nozzle,
        coupled_interfaces=seeded_batch.coupled_interface_ids(design_contract),
        powered=contract_is_powered(design_contract), moving=contract_is_moving(design_contract),
        image_derived=bool(design_contract.get("references")),
        printed_parts=seeded_batch.kit_printed_parts(design_contract),
        tree_loads=seeded_batch.kit_tree_loads(design_contract))
    import tempfile

    with tempfile.TemporaryDirectory(prefix="seal-determinism-") as scratch:
        policy = seeded_batch.seal_policy(sys.executable, contract, trace_root=Path(scratch))
        steps = run_twice(seeded_batch.design_plan(inputs), project, policy, kinds=args.kinds)
    evidence = {"kind": "workshop-seal-determinism", "schema_version": 1, "project": project.name,
                "tools": _pin_sha(), "root": str(seeded_batch.repo_root()),
                "fingerprint": dict(policy.fingerprint), "steps": steps,
                "proven_kinds": sorted(proven_kinds({"steps": steps}))}
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(evidence, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    for step_id, item in steps.items():
        print("%s: %s%s" % (step_id, "deterministic" if item["deterministic"] else "NOT deterministic",
                            "" if not item["differences"] else " (%s)" % ", ".join(item["differences"][:8])))
    return 0 if all(item["deterministic"] for item in steps.values()) else 1


def _pin_sha() -> Optional[str]:
    """The seal tool snapshot this runs from, when run as ``seal_proof`` pins it."""

    try:
        pin = json.loads(os.environ.get("WORKSHOP_SEAL_TOOLS") or "null")
    except ValueError:
        return None
    return pin.get("tools_sha256") if isinstance(pin, dict) else None


def _seal_proof():
    import importlib.util

    path = seeded_batch.repo_root() / ".claude/skills/design-a-toy/scripts/seal_proof.py"
    spec = importlib.util.spec_from_file_location("seal_determinism_seal_proof", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


if __name__ == "__main__":
    raise SystemExit(main())
