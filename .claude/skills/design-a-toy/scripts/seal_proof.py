#!/usr/bin/env python3
"""Seal the owner's approval of a Contract Proof (design-a-toy Stage 5, ADR 0096).

    uv run python .claude/skills/design-a-toy/scripts/seal_proof.py seal PROOF \\
        --contract CONTRACT.md --checklist CONCEPT-CHECKLIST.md --nozzle 0.4 \\
        --approved-by NAME [--date YYYY-MM-DD] [--cost UNITS] [--open-lines-approved] \\
        [--kit-manual MANUAL.pdf]
    uv run python .claude/skills/design-a-toy/scripts/seal_proof.py preflight PROOF \\
        --contract CONTRACT.md --nozzle 0.4 [--open-lines-approved] [--kit-manual MANUAL.pdf]
    uv run python .claude/skills/design-a-toy/scripts/seal_proof.py verify PROOF [--contract CONTRACT.md]
    uv run python .claude/skills/design-a-toy/scripts/seal_proof.py inputs PROOF --contract CONTRACT.md

`seal` records what the owner approved in `PROOF/APPROVAL.json`, the input
`workshop wish|fix --seed-source PROOF` will check:

- each Component's B-rep identity, STEP sha256, contract rows hash and carry
  key, and the assembly identity, computed by `make_round --identities-only`:
  the code a component round runs, never a copy of it;
- each Component's approved STEP, copied into `PROOF/approved/`, with every
  Part's volume and bounding box read by `workshop.make.proof_diff`;
- the hashes of the contract, `CRITIC.json`, `CONCEPT-CHECKLIST.md` (copied
  into PROOF), the make_round tool, the skills' `LOCK.json` and the installed
  `features/print_details.py`;
- the cadfits fit table every gate built with (`fit_table`, Workshop ADR
  0105): `WORKSHOP_FIT_TABLE`, else the current table. A re-seal refuses
  another table than the previous approval's unless `--refit` says the
  owner ordered the Proof rebuilt under it;
- the nozzle, who approved it and when, the design's cost, and a manifest of
  every file of the seed tree;
- for a kit, the Manual the owner approved (`--kit-manual`, Workshop ADR
  0104 decision 5), copied to `PROOF/approved/kit-manual.pdf` and recorded
  as `kit_manual`. A seeded run ships those bytes as `manual/manual.pdf`. A
  re-seal of a Proof that sealed one must pass `--kit-manual` again.

It refuses a Proof that breaks ADR 0096 decision 1b: no installed
`features/print_details.py` with the library's bytes, no passing Shared Helper
freeze, or a helper changed since it froze (so every joint value still carries
its `# wiki:` citation and `assert`). It refuses a Proof Critic that did not
agree unless the owner approved its open lines at Stage 4
(`--open-lines-approved`).

It also refuses what final verification would reject (the beaver pilot,
B2-B5): no `*_spec.md` (exactly one, passing `check_spec_format` and
`check_spec_numbers`) or no `measure/check_fit.py`, `measure/check_spec.py`
and `measure/check_landmarks.py`, before any batch step runs; and, once the
batch's print gates ran or were reused, no passing `make_round
--print-gates-only` summary of every Component at the sealed nozzle, written
by a make_round that checks each Component's validity in its Display Pose
and its print stance on the bed, over the current sources.

Fail fast (ADR 0098 amendment 2026-11-17, reordered 2026-12-01 after the
Kyoto kit's seals each met one defect 4 to 8 hours in). In order:

0. the tools are snapshotted: `seal` and `preflight` copy everything they
   run (all of `src/`, the design-a-toy scripts and the product-run
   template, edits included) into `$WORKSHOP_HOME/seal-tools/<sha256>`,
   read-only, and run again from there with that copy first on
   `PYTHONPATH`. The pin (snapshot, tools sha256, HEAD, uncommitted
   changes) is printed and written to `measure/seal-tools.json`. A pull or
   an edit in the checkout cannot reach a running seal;
1. the prechecks, in seconds: the inputs, the library
   byte check of `features/print_details.py` and the Shared Helper freeze,
   the seed size limits on the STEPs make_round just built, and the spec
   files;
2. a second, cold build of every Component, refused when its STEP bytes or
   B-rep identity differ from the first (issue #200);
3. the contract image renders;
4. the batch: the project dry run, the Shared Helper freeze,
   `verify_project --design --preflight-only` (check_layout, generation,
   check_fit, the project audits, the spec checks and the kit's
   cross-Component tree, Sheets, print layout, Print Sheet and Manual gates,
   with the final thresholds), every Component's print gates, the Coupled
   Interfaces, full final verification and the packaging check, and last
   a kit's per-Component tree checks (`kit_tree.py --component`, hours for
   a large kit). A failed layer skips every later one, the tree's included.
   The order is by measured cost on the Kyoto kit (one Component, 120
   Parts): the second build about a minute warm, the renders 2 min, the
   cheap gates about an hour, the print gates 26-31 min, final
   verification 1.7 h, the tree 3.8 h.
The print-gates step of the last seal's `measure/seeded-batch.json` is
reused when its key is unchanged (the command, make_round, every source
the part files reach, a kit module loaded with `importlib` included, the
contract, the skills' `LOCK.json` and `WORKSHOP_FIT_TABLE`) and its summary
is still the bytes it wrote and passed outright; anything else reruns it,
and a failed or UNVERIFIED result is never reused. Full final verification
then runs every gate, the cheap ones again. `preflight` runs the prechecks,
the renders, the cheap layers, the print gates and a kit's tree checks
(nothing else), records them in `measure/seal-preflight.json`
and writes no approval: it leaves `APPROVAL.json`, `approved/` and
`measure/seeded-batch.json` as they were. Its print gates rewrite
`measure/print-gates/summary.json`, so the next seal runs them again.

ADR 0098: it refuses a Proof without every check input its contract needs
(`workshop.wish.seed.required_check_inputs`: `SEED-PRODUCT.json` and the
Stage 4 renders always, the motion manifest, presentation and the Proof
Critic's motion review for a moving toy, and the power, mount and Bought
Part placement inputs for a powered one), and it runs the seeded batch's
design plan on the Proof (`workshop.make.seeded_batch`) and refuses on any
failure. The approval records the inputs by sha256 and the passing batch
record. It also refuses what a seeded run's later stages refuse: a contract
longer than `workshop wish` accepts as its objective (`Wish`), a
`SEED-PRODUCT.json` concept the Make finalizer refuses (its own
`_validate_concept_contract` and byte limit, loaded from the product-run
template), and a `CRITIC.json` without one `{id, verdict, note}` row for
each contract requirement (`workshop.wish.seed.check_critic_requirements`,
the rows DETECT reads). Schema 4 (ADR 0103) replaces every Reference and Guide Image of the
contract with a render of the approved Proof, with no AI. A reference is
rendered by `render_review` at its Reference Camera; a guide is rendered by
`proof_views.py guide` at the cameras it was drawn from (`--guide-view
FILE=AZ,EL`, or its `<stem>.views.json`). Each render goes under the
contract's own file name. The AI original moves to
`<contract-dir>/design-refs/`, and the approval records each render as
`contract_images`. It refuses a reference without a camera, a guide without
cameras or with transformation steps, and a render that fails. It renders
them before the batch (2026-11-30), so a Proof that cannot render refuses
in minutes, and refuses an approval whose sources changed after; `preflight`
renders them too and replaces nothing. Each render's allowance grows with
the Components and kit Parts it draws; one that runs out is refused as
UNVERIFIED with its output kept, never raised. `verify`
still accepts schema 2 and 3 seals. `inputs` lists what a Proof lacks and which design
step writes each: the re-seal path for a Proof sealed before ADR 0098,
which a new `workshop wish|fix --seed-source` refuses.

`verify` recomputes the manifest and exits 1 on a missing, extra or changed
file, or a contract whose sha256 is not the sealed one.

Exit 0 on success, 1 on a refusal, 2 on a usage error.
"""
from __future__ import annotations

import argparse
import contextlib
import datetime
import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
MAKE_SKILLS = ROOT / "src/workshop/make/skills"
MAKE_ROUND = MAKE_SKILLS / "make-round/scripts/make_round"
PRINT_DETAILS = MAKE_SKILLS / "print-details/scripts/print_details.py"
LOCK = MAKE_SKILLS / "LOCK.json"
SCHEMA_VERSION = 4
# Seals before ADR 0102's 2026-11-11 amendment carry no assembly renders;
# `verify` still checks them, and a run seeded from one keeps its reference look.
VERIFIED_SCHEMAS = (2, 3, 4)
# ADR 0103: where a seal keeps the contract's design-time AI images once it
# replaces them with renders of the approved Proof. No run reads it.
DESIGN_REFS = "design-refs"
PROOF_VIEWS = Path(__file__).resolve().parent / "proof_views.py"
GUIDE_VIEWS_SUFFIX = ".views.json"
# A render's time allowance grows with what it draws, as the kit tree's
# deadline does (#394): the Kyoto kit's one 120-Part Component took 2548 s
# at one thread to render at one camera (2026-11-29), and its seal, 8 h in
# with every gate passed, crashed at a fixed 1800 s. A render gets at least
# RENDER_MIN_S, more for each Component and kit Part it draws, times the
# cameras it draws them at. WORKSHOP_SEAL_RENDER_SECONDS may raise it, never
# lower it. A render that still runs out is UNVERIFIED and refuses the seal
# cleanly with its output kept; no image is sealed from it.
RENDER_MIN_S = 1800.0
RENDER_COMPONENT_S = 300.0
RENDER_KIT_PART_S = 60.0
RENDER_CAP_S = 86400.0
RENDER_SECONDS_ENV = "WORKSHOP_SEAL_RENDER_SECONDS"
# Where a render that failed or ran out keeps its whole output; removed when
# the seal renders again. Under measure/, so never part of the seed.
RENDER_EVIDENCE = Path("measure/seal-renders")
APPROVAL = "APPROVAL.json"
APPROVED_DIR = "approved"
CHECKLIST = "CONCEPT-CHECKLIST.md"
CRITIC = "CRITIC.json"
FREEZE = Path("measure/shared-helpers-freeze.json")
PRINT_GATES = Path("measure/print-gates/summary.json")
# What a print-gate summary must have checked; kept in step with make_round's
# PRINT_GATES_ONLY_CHECKS plus its whole-project INTERFERENCE_CHECK: no two
# printed bodies of the assembled Proof share space (2026-11-16).
REQUIRED_CHECKS = ("build", "thickness", "overhang", "mesh", "datum", "posed", "interfere")
AUDITS = ("measure/check_fit.py", "measure/check_spec.py", "measure/check_landmarks.py")
CAD_SCRIPTS = MAKE_SKILLS / "cad/scripts"
# The Make finalizer a run materializes from the product-run template; the
# seal runs its own concept checks on SEED-PRODUCT.json.
FINALIZER = ROOT / ".agents/product-run/.agents/skills/autonomous-workshop/scripts/stage_proposal.py"


class Refusal(Exception):
    pass


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def manifest(proof: Path) -> dict[str, str]:
    """Relative path -> sha256 of every file of the seed tree: the host's own
    definition (`workshop.wish.seed.seed_manifest`), so design seals exactly
    the files `--seed-source` checks."""

    from workshop.errors import ContractError
    from workshop.wish.seed import seed_manifest

    try:
        return seed_manifest(proof)
    except ContractError as exc:
        raise Refusal(str(exc)) from exc


def manifest_sha256(files: dict[str, str]) -> str:
    from workshop.wish.seed import manifest_sha256 as digest

    return digest(files)


def identities(proof: Path, contract: Path, *, cold: bool = False) -> dict:
    """make_round --identities-only's record of the Proof. ``cold`` builds
    without the warm cadgen daemon (``CADGEN_WARM``), each Component in a
    fresh process."""

    env = None
    if cold:
        env = {key: value for key, value in os.environ.items() if key != "CADGEN_WARM"}
    done = subprocess.run([sys.executable, str(MAKE_ROUND), str(proof), "--identities-only",
                           "--contract", str(contract)], capture_output=True, text=True, cwd=ROOT, env=env)
    if done.returncode != 0:
        raise Refusal("make_round --identities-only failed: %s" % (done.stderr.strip() or done.stdout.strip()))
    return json.loads(done.stdout)


def check_step_bytes(proof: Path, contract: Path, record: dict) -> None:
    """Build every Component a second time, cold, and refuse a STEP whose
    bytes differ from the first build's (issue #200, PR #400): the seal
    copies the STEP make_round built into ``approved/`` and refuses one the
    batch rebuilt into other bytes, which the Kyoto kit's r11 met 7.6 h in.
    A minute per Component here."""

    again = identities(proof, contract, cold=True)
    moved = []
    for role, component in sorted((record.get("components") or {}).items()):
        now = (again.get("components") or {}).get(role) or {}
        for key in ("step_sha256", "identity"):
            if now.get(key) != component.get(key):
                moved.append("part_%s.step's %s (%s, then %s)" % (role, key, str(component.get(key))[:12],
                                                                 str(now.get(key))[:12]))
    if moved:
        raise Refusal("two builds of the same sources wrote different bytes: %s. A seeded run carries the STEP "
                      "a Component builds by its sha256, so the build must be byte-stable (issue #200); fix the "
                      "writer or the part file, then seal again" % "; ".join(moved))


# Tools pinned for the whole seal (Kyoto r13, 2026-11-30: the shared
# checkout was pulled mid-seal, its print-details library changed under the
# running seal, and final verification refused the Proof 6 h in). `seal` and
# `preflight` first copy the tools they run into a private snapshot named by
# their sha256 and run only from it: this script, the seeded batch, the
# Workshop package, make_round, render_review and every Make skill (all of
# `src/`), the design-a-toy scripts and the product-run template. A pull or
# an edit in the checkout cannot reach a running seal, so nothing is
# refused for it.
TOOLS_ENV = "WORKSHOP_SEAL_TOOLS"
TOOL_TREES = ("src", ".claude/skills/design-a-toy", ".agents/product-run", "pyproject.toml", "uv.lock")
TOOLS_RECORD = Path("measure/seal-tools.json")
SELF = Path(__file__).resolve().relative_to(ROOT).as_posix()
CADGEN_SRC = "src/workshop/make/skills/cad/scripts/packages/cadgen/src"
SNAPSHOT_MANIFEST = ".seal-tools.json"


def _git(root: Path, *argv) -> str | None:
    try:
        done = subprocess.run(["git", "-C", str(root), *argv], capture_output=True, timeout=120)
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout.decode("utf-8", "surrogateescape") if done.returncode == 0 else None


def tool_files(root: Path) -> list[str]:
    """The checkout's tool files as they are on disk, edits included: what
    git tracks or would track under ``TOOL_TREES`` (outside git, every file
    there but caches)."""

    listed = _git(root, "ls-files", "-z", "--cached", "--others", "--exclude-standard", "--", *TOOL_TREES)
    if listed is not None:
        names = sorted({name for name in listed.split("\0") if name})
    else:
        names = []
        for tree in TOOL_TREES:
            base = root / tree
            found = [base] if base.is_file() else sorted(base.rglob("*")) if base.is_dir() else []
            names += [path.relative_to(root).as_posix() for path in found
                      if path.is_file() and "__pycache__" not in path.parts and path.suffix != ".pyc"]
    return [name for name in names if (root / name).is_file()]


def tools_digest(root: Path, names) -> tuple[str, dict]:
    files = {name: sha256(root / name) for name in names}
    text = "".join("%s\0%s\n" % (name, digest) for name, digest in sorted(files.items()))
    return hashlib.sha256(text.encode("utf-8", "surrogateescape")).hexdigest(), files


def tools_home() -> Path:
    """Where snapshots live: ``$WORKSHOP_HOME/seal-tools``."""

    try:
        from workshop.runtime.package_data import default_workshop_home
        home = Path(default_workshop_home(os.environ))
    except Exception:  # noqa: BLE001 - outside an install
        home = Path.home() / ".local" / "share" / "autonomous-workshop"
    return home / "seal-tools"


def _snapshot_holds(target: Path, digest: str) -> bool:
    try:
        recorded = json.loads((target / SNAPSHOT_MANIFEST).read_text(encoding="utf-8"))
        return recorded["tools_sha256"] == digest and tools_digest(target, list(recorded["files"]))[0] == digest
    except (OSError, ValueError, KeyError, TypeError):
        return False


def _remove(path: Path) -> None:
    def writable(function, name, _exc):
        os.chmod(name, 0o700)
        function(name)

    shutil.rmtree(path, onexc=writable) if sys.version_info >= (3, 12) else shutil.rmtree(path, onerror=writable)


def snapshot_tools(root: Path = ROOT, home: Path | None = None) -> dict:
    """Copy the checkout's tools into ``home/<tools sha256>`` (once: the
    same tools share one read-only snapshot, so a batch step's command, and
    its reuse key, is the same from seal to seal) and return the pin:
    the snapshot's root, the tools' sha256, the checkout's HEAD and whether
    it had uncommitted tool changes."""

    root = Path(root).resolve()
    home = Path(home) if home is not None else tools_home()
    names = tool_files(root)
    if SELF not in names:
        raise Refusal("cannot snapshot the seal's tools: %s is not among the files under %s" % (SELF, root))
    digest, files = tools_digest(root, names)
    target = home / digest
    if not _snapshot_holds(target, digest):
        if target.exists():
            _remove(target)
        home.mkdir(parents=True, exist_ok=True)
        building = Path(tempfile.mkdtemp(prefix=".%s-" % digest[:12], dir=home))
        for name in names:
            copied = building / name
            copied.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(root / name, copied)
            shutil.copymode(root / name, copied)
        if tools_digest(building, names)[0] != digest:
            _remove(building)
            raise Refusal("the tools under %s changed while they were copied; run again" % root)
        # Each file's own sha256, by its checkout-relative path: what a
        # future per-step reuse key would hash (the files a step loads,
        # with the snapshot root as a placeholder), not built yet.
        (building / SNAPSHOT_MANIFEST).write_text(
            json.dumps({"tools_sha256": digest, "files": files}, indent=1, sort_keys=True) + "\n",
            encoding="utf-8")
        for name in (*names, SNAPSHOT_MANIFEST):
            path = building / name
            path.chmod(path.stat().st_mode & ~0o222)
        try:
            building.rename(target)
        except OSError:
            # Another seal made the same snapshot first; keep its copy.
            _remove(building)
            if not _snapshot_holds(target, digest):
                raise
    status = _git(root, "status", "--porcelain", "--", *TOOL_TREES)
    return {"root": str(target), "tools_sha256": digest, "files": len(files),
            "source": str(root), "head": (_git(root, "rev-parse", "HEAD") or "").strip() or None,
            "uncommitted": bool(status.strip()) if status is not None else None}


def run_pinned(given) -> int:
    """Run this command again from a snapshot of the tools, never from the
    checkout: replaces this process."""

    try:
        pin = snapshot_tools()
    except (OSError, Refusal) as exc:
        print("seal_proof: %s" % exc, file=sys.stderr)
        return 1
    snapshot = Path(pin["root"])
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join([str(snapshot / "src"), str(snapshot / CADGEN_SRC),
                                         *filter(None, [os.environ.get("PYTHONPATH")])])
    env[TOOLS_ENV] = json.dumps(pin, sort_keys=True)
    sys.stdout.flush()
    sys.stderr.flush()
    os.execve(sys.executable, [sys.executable, str(snapshot / SELF), *given], env)
    return 1  # not reached


def pinned_tools() -> dict | None:
    """The pin this process runs under, once it runs from its snapshot."""

    try:
        pin = json.loads(os.environ.get(TOOLS_ENV) or "null")
    except ValueError:
        return None
    return pin if isinstance(pin, dict) and isinstance(pin.get("root"), str) else None


def check_pinned(pin: dict) -> None:
    """This process is the snapshot's own: its script and the Workshop
    package it imports are under the pinned root."""

    import workshop

    root = Path(pin["root"]).resolve()
    for what, path in (("seal_proof.py", Path(__file__).resolve()), ("the workshop package",
                                                                     Path(workshop.__file__).resolve())):
        if not path.is_relative_to(root):
            raise Refusal("%s runs from %s, not from the pinned tools at %s" % (what, path, root))


def write_tools_record(proof: Path) -> None:
    """Record the pin beside the Proof's evidence (not part of the seed)."""

    pin = pinned_tools()
    if pin is None or not proof.is_dir():
        return
    (proof / TOOLS_RECORD).parent.mkdir(parents=True, exist_ok=True)
    (proof / TOOLS_RECORD).write_text(json.dumps(pin, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def part_measures(step: Path) -> dict:
    """Every Part's volume (mm^3) and bounding box (mm) in one STEP."""

    from workshop.make import proof_diff

    measured = {}
    for name, shape in proof_diff.read_parts(step).items():
        box = shape.bounding_box()
        measured[name] = {"volume_mm3": round(shape.volume, 3),
                          "bbox_mm": [round(v, 3) for v in (box.min.X, box.min.Y, box.min.Z,
                                                             box.max.X, box.max.Y, box.max.Z)]}
    return measured


def check_rules(proof: Path, record: dict) -> None:
    """ADR 0096 decision 1b: the Proof was written as Make writes."""

    installed = proof / "features/print_details.py"
    if not installed.is_file():
        raise Refusal("features/print_details.py is not installed; run print_details.py --install %s" % proof)
    if installed.read_bytes() != PRINT_DETAILS.read_bytes():
        raise Refusal("features/print_details.py differs from the library; it is installed, never edited")
    try:
        freeze = json.loads((proof / FREEZE).read_text(encoding="utf-8"))
        helpers = freeze["helpers"]
        if not isinstance(helpers, dict):
            raise ValueError("helpers is not an object")
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise Refusal("no passing Shared Helper freeze (%s): run make_round %s --shared-helpers --contract "
                      "CONTRACT.md" % (exc, proof)) from exc
    for path, digest in sorted(helpers.items()):
        target = proof / path
        if not target.is_file() or sha256(target) != digest:
            raise Refusal("Shared Helper %s changed since it froze; rerun make_round --shared-helpers" % path)
    for role, component in sorted(record["components"].items()):
        for path, digest in sorted((component.get("imported_helpers") or {}).items()):
            if helpers.get(path) != digest:
                raise Refusal("part_%s.step.py imports %s, which no passing Shared Helper freeze covers"
                              % (role, path))


def geometry_sources(proof: Path) -> dict:
    """The Proof's Geometry Sources and their sha256, by the CAD skill's one
    definition (what make_round binds a print-gate summary to)."""

    import runpy

    tool = runpy.run_path(str(CAD_SCRIPTS / "geometry_sources.py"))
    return dict(sorted(tool["geometry_sources"](proof).items()))


def check_final_inputs(proof: Path, roles, nozzle: float) -> None:
    """What final verification rejects, checked before the owner's approval
    is sealed: the spec and project audits the seeded run's verifier needs,
    then the print gates with Display-Pose validity and the bed datum."""

    check_final_files(proof)
    check_print_gates(proof, roles, nozzle)


def check_print_gates(proof: Path, roles, nozzle: float) -> None:
    """The Proof's print-gate summary: every Component, every required
    check, the sealed nozzle, the current sources, and a pass. The seal's
    batch runs (or reuses) the print gates first, so this reads its
    summary."""

    command = ("make_round %s --print-gates-only --nozzle %g --overhang-angle 45 --contract CONTRACT.md"
               % (proof, nozzle))
    try:
        summary = json.loads((proof / PRINT_GATES).read_text(encoding="utf-8"))
        if not isinstance(summary, dict):
            raise ValueError("not an object")
    except (OSError, ValueError) as exc:
        raise Refusal("no print-gate summary (%s): run %s" % (exc, command)) from exc
    missing = [check for check in REQUIRED_CHECKS if check not in (summary.get("checks") or ())]
    if missing:
        raise Refusal("the print-gate summary did not check %s; rerun %s" % (", ".join(missing), command))
    if sorted(summary.get("parts") or ()) != sorted(roles):
        raise Refusal("the print-gate summary covers %s, not every Component; rerun %s without --component"
                      % (", ".join(sorted(summary.get("parts") or ())) or "nothing", command))
    if summary.get("nozzle") != nozzle:
        raise Refusal("the print gates ran at nozzle %s, not %g; rerun %s" % (summary.get("nozzle"), nozzle, command))
    if summary.get("sources") != geometry_sources(proof):
        raise Refusal("a source changed since the print gates ran; rerun %s" % command)
    if summary.get("ok") is not True:
        failed = sorted(role for role, item in (summary.get("print") or {}).items()
                        if isinstance(item, dict) and item.get("verdict") != "PASS")
        failed += sorted(role for role, item in (summary.get("build") or {}).items()
                         if isinstance(item, dict) and item.get("verdict") != "PASS")
        interference = summary.get("interference")
        if isinstance(interference, dict) and interference.get("verdict") not in ("pass", "unverified"):
            raise Refusal("two printed bodies of the assembled Proof share space (%s); see %s"
                          % (str(interference.get("detail"))[:400], PRINT_GATES.parent))
        raise Refusal("the print gates failed for %s (a self-intersection in the Display Pose and a part off "
                      "the bed are failures too); see %s" % (", ".join(sorted(set(failed))) or "a part",
                                                            PRINT_GATES.parent))


def check_final_files(proof: Path) -> None:
    """The spec and project audits final verification needs: one passing
    ``*_spec.md`` and the three ``measure/`` audits. Seconds."""

    specs = sorted(path.name for path in proof.glob("*_spec.md"))
    if len(specs) != 1:
        raise Refusal("final verification needs exactly one *_spec.md in the Proof; found %d" % len(specs))
    absent = [name for name in AUDITS if not (proof / name).is_file()]
    if absent:
        raise Refusal("final verification needs the project audits %s; write them as proof-prompt's "
                      "\"Final verification inputs\" says" % ", ".join(absent))
    for tool in ("check_spec_format", "check_spec_numbers"):
        code, output = run_spec_tool(proof, tool)
        if code != 0:
            raise Refusal("%s fails on %s: %s" % (tool, specs[0], output.strip()[-600:]))


def run_spec_tool(proof: Path, tool: str) -> tuple[int, str]:
    """Run one of the CAD skill's spec checks on the Proof."""

    done = subprocess.run([sys.executable, str(CAD_SCRIPTS / tool), str(proof)], capture_output=True,
                          text=True, cwd=ROOT)
    return done.returncode, done.stdout or done.stderr


def read_contract(contract: Path) -> dict:
    """The Design Contract as the host seals it (``to_dict``)."""

    from workshop.errors import ContractError
    from workshop.wish.design_contract import parse_design_contract

    try:
        return parse_design_contract(contract.read_text(encoding="utf-8")).to_dict()
    except (OSError, UnicodeError, ContractError) as exc:
        raise Refusal("the contract does not parse: %s" % exc) from exc


MOTION_REVIEW = "snap/MOTION-REVIEW.json"
MOTION_EVIDENCE = "snap/MOTION-EVIDENCE.json"
# make_round's carried assembly review names this reviewer; the carried
# motion review must name another (motion_presentation's carried rule).
CARRIED_SIGNATURE_REVIEWER = "the owner (Approved Proof)"


def check_carried_motion_review(proof: Path, product: dict) -> None:
    """Owner decision 1: the Proof Critic's motion review must pass the run's
    carried-review rule as sealed - its own reviewer, 1 to 4 rounds, the
    sealed concept's hash and the sealed motion evidence."""

    from workshop.make.seeded_batch import concept_sha256

    try:
        review = json.loads((proof / MOTION_REVIEW).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise Refusal("%s is not JSON: %s" % (MOTION_REVIEW, exc)) from exc
    if not isinstance(review, dict):
        raise Refusal("%s must be a JSON object" % MOTION_REVIEW)
    problems = []
    reviewer = review.get("reviewer")
    if not isinstance(reviewer, str) or not reviewer.strip() or reviewer == CARRIED_SIGNATURE_REVIEWER:
        problems.append("reviewer must name the Proof Critic, not %r" % (reviewer,))
    rounds = review.get("review_rounds")
    if type(rounds) is not int or rounds not in (1, 2, 3, 4):
        problems.append("review_rounds must be 1 to 4")
    if review.get("concept_sha256") != concept_sha256(product["concept"]):
        problems.append("concept_sha256 is not SEED-PRODUCT.json's concept hash")
    if review.get("evidence_sha256") != sha256(proof / MOTION_EVIDENCE):
        problems.append("evidence_sha256 is not %s's sha256" % MOTION_EVIDENCE)
    if review.get("motion_matches_wish") is not True or review.get("simulation_not_physical_test") is not True:
        problems.append("the review must affirm motion_matches_wish and simulation_not_physical_test")
    if problems:
        raise Refusal("%s cannot be carried into a seeded run: %s" % (MOTION_REVIEW, "; ".join(problems)))


def check_wish_objective(contract: Path) -> None:
    """`workshop wish --contract` seals the contract's text as the Wish
    objective; refuse one the Wish contract would refuse."""

    from workshop.errors import ContractError
    from workshop.wish.contracts import Wish

    try:
        Wish.create("seal-check", contract.read_text(encoding="utf-8"))
    except (OSError, UnicodeError) as exc:
        raise Refusal("cannot read the contract: %s" % exc) from exc
    except ContractError as exc:
        raise Refusal("workshop wish would refuse this contract as its objective (%s); shorten "
                      "the contract" % exc) from exc


def load_finalizer():
    """The run's Make finalizer module, loaded from its template bytes."""

    spec = importlib.util.spec_from_file_location("_seal_stage_proposal", FINALIZER)
    if spec is None or spec.loader is None:
        raise Refusal("cannot load the Make finalizer at %s" % FINALIZER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def check_seed_concept(product: dict) -> None:
    """The Make finalizer's own checks on the sealed concept: the byte limit
    of the authored source a seeded Make submits, and
    `_validate_concept_contract` (unbound quantities, exactly one signature
    part, mates, decoration, the envelope)."""

    finalizer = load_finalizer()
    source = {"concept": product["concept"], "research": product["research"]}
    try:
        finalizer._validate_json(source, "Spark Make authored source")
        finalizer._validate_concept_contract(product["concept"])
    except finalizer.ProposalError as exc:
        raise Refusal("the Make finalizer would refuse SEED-PRODUCT.json's concept: %s" % exc) from exc


def check_seed_inputs(proof: Path, design_contract: dict) -> dict:
    """ADR 0098 decision 1: every check input the contract needs, present
    and well formed; returns path -> sha256."""

    from workshop.errors import ContractError
    from workshop.wish.seed import (SEED_PRODUCT, check_seed_product, describe_check_inputs,
                                    finished_render_problems, missing_check_inputs,
                                    presentation_render_problems, required_check_inputs)

    missing = missing_check_inputs(proof, design_contract)
    if missing:
        raise Refusal("the Proof lacks check inputs a seeded run needs: %s; run seal_proof.py inputs %s "
                      "--contract CONTRACT.md for the list" % (describe_check_inputs(missing), proof))
    renders = presentation_render_problems(proof)
    if renders:
        raise Refusal("the Make finalizer would refuse the Proof's renders, which a seeded run ships "
                      "unchanged: %s; render them again from the Proof" % "; ".join(renders))
    finished = finished_render_problems(proof, design_contract)
    if finished:
        # ADR 0103 amendment (2026-11-30): the cover a kit with Print Pieces
        # ships shows them, as the buyer finishes it.
        raise Refusal("the Proof's renders are not the finished kit, and a seeded run ships them as its "
                      "cover: %s" % "; ".join(finished))
    try:
        product = check_seed_product((proof / SEED_PRODUCT).read_bytes())
    except ContractError as exc:
        raise Refusal(str(exc)) from exc
    check_seed_concept(product)
    if any(item.path == MOTION_REVIEW for item in required_check_inputs(design_contract)):
        check_carried_motion_review(proof, product)
    return {item.path: sha256(proof / item.path) for item in required_check_inputs(design_contract)}


def dry_run_batch(proof: Path, contract: Path, design_contract: dict, nozzle: float, *,
                  preflight: bool = False) -> dict:
    """Owner decision 5: the seeded batch's design plan on the Proof. Refuses
    on any failing step, quoting each in its own words.

    The plan runs its cheap gates before the print gates (2026-11-17).
    ``preflight`` runs only those layers and records them apart, in
    ``PREFLIGHT_RECORD``, so the seal's own record keeps its print-gate
    pass. The seal reuses that pass when its key still holds (the
    command, make_round, every source the part files reach, the contract,
    the skills' LOCK and the fit table) and its summary passed outright;
    no other step is reused, and a failure never is."""

    from workshop.make import seeded_batch
    from workshop.wish.seed import contract_geometry_ids, contract_is_moving, contract_is_powered

    inputs = seeded_batch.PlanInputs(
        project=proof, python=sys.executable, skills_root=MAKE_SKILLS, contract_path=contract,
        roles=contract_geometry_ids(design_contract), nozzle=nozzle,
        coupled_interfaces=seeded_batch.coupled_interface_ids(design_contract),
        powered=contract_is_powered(design_contract), moving=contract_is_moving(design_contract),
        image_derived=bool(design_contract.get("references")),
        printed_parts=seeded_batch.kit_printed_parts(design_contract),
        tree_loads=seeded_batch.kit_tree_loads(design_contract))
    plan = seeded_batch.design_plan(inputs)
    # Both commands reuse any proven-deterministic step whose traced key
    # still holds, from the seal's last record or the preflight's
    # (ADR 0098 amendment 2026-12-01); a failure is never reused.
    previous = [record for record in (read_record(proof / seeded_batch.RECORD), read_record(proof / PREFLIGHT_RECORD))
                if record is not None]
    with tempfile.TemporaryDirectory(prefix="seal-batch-") as scratch:
        policy = seeded_batch.seal_policy(sys.executable, contract, trace_root=Path(scratch))
        with seal_memo(Path(scratch)):
            if preflight:
                path = proof / PREFLIGHT_RECORD
                record = seeded_batch.run_batch(plan, proof, runner=batch_runner(), record_path=path,
                                                plan_name="design-preflight", layers=seeded_batch.PREFLIGHT_LAYERS,
                                                previous=previous, policy=policy)
            else:
                path = proof / seeded_batch.RECORD
                record = seeded_batch.run_batch(plan, proof, runner=batch_runner(), record_path=path,
                                                plan_name="design", previous=previous, policy=policy)
    if record["status"] != seeded_batch.PASS:
        # Each failing step's whole output is kept beside the record (#396):
        # the quote is its end, the file every failure it printed.
        failing = ["%s (%s): %s%s" % (item["id"], item.get("reason") or "exit %s" % item.get("exit_code"),
                                      (item.get("excerpt") or "").strip()[-400:],
                                      "\n  whole output: %s" % (proof / item["output"]["path"])
                                      if item.get("output") else "")
                   for item in record["steps"]
                   if item["status"] in (seeded_batch.CHECK_FAILURE, seeded_batch.HARNESS_FAILURE)]
        raise Refusal("the seeded batch fails on the Proof (%s); see %s:\n%s"
                      % (record["status"], path.relative_to(proof).as_posix(), "\n".join(failing)))
    return {"ok": True, "plan": "design", "record_sha256": sha256(path),
            "tool_sha256": seeded_batch.module_sha256()}


# Where ``seal_proof.py preflight`` records its batch: never the seal's own
# record, whose print-gate pass a later seal reuses.
PREFLIGHT_RECORD = "measure/seal-preflight.json"


def read_record(path: Path) -> dict | None:
    """An earlier batch record of this Proof, or None."""

    try:
        previous = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(previous, dict) or not isinstance(previous.get("steps"), list):
        return None
    return previous


# Where the tools a batch step runs keep the sub-checks they ran in this
# batch, so a later step's same command on the same bytes is answered from
# it instead of run again (cad/scripts/seal_memo.py). One batch's only: it
# lives in the batch's scratch directory and goes with it.
MEMO_ENV = "WORKSHOP_SEAL_MEMO"


@contextlib.contextmanager
def seal_memo(scratch: Path):
    memo = scratch / "memo"
    memo.mkdir()
    saved = os.environ.get(MEMO_ENV)
    os.environ[MEMO_ENV] = str(memo)
    try:
        yield memo
    finally:
        if saved is None:
            os.environ.pop(MEMO_ENV, None)
        else:
            os.environ[MEMO_ENV] = saved


def batch_runner():
    """How the batch runs its steps: real processes (a test passes a fake)."""

    from workshop.make import seeded_batch

    return seeded_batch.subprocess_runner


def render_runner():
    """How the seal renders the contract images: a real ``render_review`` or
    ``proof_views.py`` process in its own process group, one thread (a test
    passes a fake). It takes ``(argv, cwd, timeout)`` and returns the seeded
    batch's ``RunResult``; a timeout kills the group and is reported, never
    raised."""

    from workshop.make import seeded_batch

    return seeded_batch.subprocess_runner


def render_seconds(design_contract: dict, geometries, views: int = 1) -> float:
    """The time one render of ``geometries`` (None: the whole assembly) at
    ``views`` cameras is allowed: RENDER_MIN_S plus RENDER_COMPONENT_S for
    each Component and RENDER_KIT_PART_S for each printed kit Part it draws,
    for each camera, capped at a day; raised, never lowered, by
    ``WORKSHOP_SEAL_RENDER_SECONDS``."""

    from workshop.make.seeded_batch import kit_printed_parts
    from workshop.wish.seed import contract_geometry_ids

    drawn = list(geometries) if geometries else list(contract_geometry_ids(design_contract))
    printed = kit_printed_parts(design_contract)
    work = (RENDER_MIN_S + RENDER_COMPONENT_S * max(1, len(drawn))
            + RENDER_KIT_PART_S * sum(int(printed.get(role, 0)) for role in drawn))
    allowed = min(RENDER_CAP_S, work * max(1, int(views)))
    try:
        floor = float(os.environ.get(RENDER_SECONDS_ENV) or 0)
    except ValueError:
        floor = 0.0
    return max(allowed, min(RENDER_CAP_S, floor))


def _render(run, argv, proof: Path, name: str, tool: str, made: Path, timeout: float) -> None:
    """One render of contract image ``name``, or Refusal with its evidence:
    a timeout is UNVERIFIED (the machine's time, not a defect), a tool that
    cannot start, exits non-zero or writes no image is a failed render.
    Either keeps the whole output under RENDER_EVIDENCE."""

    result = run(argv, proof, timeout)
    if not result.timed_out and result.start_error is None and result.returncode == 0 and made.is_file():
        return
    evidence = proof / RENDER_EVIDENCE / ("%s.log" % Path(name).stem)
    evidence.parent.mkdir(parents=True, exist_ok=True)
    evidence.write_text("$ %s\n# cwd %s, allowance %g s, ran %.1f s, exit %s%s\n%s"
                        % (" ".join(argv), proof, timeout, result.duration_s, result.returncode,
                           ", timed out" if result.timed_out else "", result.output or ""), encoding="utf-8")
    tail = " ".join(str(result.output or "").split())[-400:]
    shown = evidence.relative_to(proof).as_posix()
    if result.timed_out:
        raise Refusal("%s did not finish rendering %s from the Proof in its %g s allowance (ran %.0f s): "
                      "UNVERIFIED, rerun. No image was sealed and no gate failed; the allowance grows with "
                      "the Components and kit Parts drawn, and %s=SECONDS raises it on a busy machine. "
                      "Whole output: %s. Last output: %s"
                      % (tool, name, timeout, result.duration_s, RENDER_SECONDS_ENV, shown, tail))
    if result.start_error is not None:
        raise Refusal("%s could not start to render %s from the Proof: %s; whole output: %s"
                      % (tool, name, result.start_error, shown))
    raise Refusal("%s could not render %s from the Proof (exit %s): %s; whole output: %s"
                  % (tool, name, result.returncode, tail, shown))


POSED_ENTRY = '''"""Generated by seal_proof.py (ADR 0103): one Component of the approved
Proof in its Display Pose, assembly_pose(gen_step(), None), the first instance
of a geometry whose count is above 1. Rendered once at its Reference Camera;
never printed."""

import importlib.util
import inspect
import sys
from pathlib import Path

PRINTABLE = False
PROOF = Path(%(proof)r)
PART = %(part)r
sys.path.insert(0, str(PROOF))


def _takes_instance(function):
    try:
        return "instance" in inspect.signature(function).parameters
    except (TypeError, ValueError):
        return False


def gen_step():
    spec = importlib.util.spec_from_file_location("_sealed_proof_part", PROOF / PART)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    shape = module.gen_step(instance=1) if _takes_instance(module.gen_step) else module.gen_step()
    place = getattr(module, "assembly_pose", None)
    if place is None:
        return shape
    return place(shape, None, instance=1) if _takes_instance(place) else place(shape, None)
'''


def assembly_entry(proof: Path) -> Path:
    entries = sorted(path for path in proof.glob("*.step.py") if not path.name.startswith(("part_", "print_")))
    if len(entries) != 1:
        raise Refusal("the Proof needs exactly one assembly entry *.step.py to render the contract's images "
                      "from (found %d)" % len(entries))
    return entries[0]


def guide_views(images: Path, guide: dict, given: dict) -> list:
    """The cameras a Guide Image is drawn from: ``--guide-view`` for its
    file, else the ``<stem>.views.json`` proof_views.py guide writes beside
    it. Refusal when neither names one: the seal never guesses a camera."""

    views = given.get(guide["file"])
    if not views:
        sidecar = images / (Path(guide["file"]).stem + GUIDE_VIEWS_SUFFIX)
        try:
            views = json.loads(sidecar.read_text(encoding="utf-8"))["views"]
        except (OSError, ValueError, KeyError, TypeError):
            views = None
    if (not isinstance(views, list) or not views
            or not all(isinstance(v, (list, tuple)) and len(v) == 2 for v in views)):
        raise Refusal("%s names no camera: pass --guide-view %s=AZ,EL for each view it draws (or keep the "
                      "%s proof_views.py guide writes)" % (guide["file"], guide["file"],
                                                         Path(guide["file"]).stem + GUIDE_VIEWS_SUFFIX))
    return [[float(az), float(el)] for az, el in views]


def _save_as(made: Path, target: Path) -> None:
    """The render under the contract's file name, in that name's format,
    with that name in its metadata. Two Components of one shape render to
    the same pixels at one camera, and a Wish refuses two images of the
    same bytes; the name keeps each image its own bytes and changes no
    pixel."""

    from PIL import Image
    from PIL.PngImagePlugin import PngInfo

    suffix = target.suffix.lower().lstrip(".")
    label = "Approved Proof: %s" % target.name
    with Image.open(made) as source:
        source.load()
        if suffix == "png":
            info = PngInfo()
            info.add_text("Title", label)
            source.save(target, format="PNG", pnginfo=info)
            return
        image = source.convert("RGB")
    if suffix == "webp":
        image.save(target, format="WEBP", xmp=label.encode("utf-8"))
    else:
        image.save(target, format="JPEG", comment=label.encode("utf-8"))


def render_contract_images(proof: Path, design_contract: dict, images: Path, given_views: dict,
                           holder: Path) -> list[dict]:
    """ADR 0103: every Reference Image and Guide Image of the contract,
    rendered deterministically from the approved Proof into ``holder``
    under its contract file name. A Reference Image is the Proof at its
    Reference Camera (``render_review``, as a round renders the model): an
    assembly reference from the assembly entry, a ``geometry:<id>`` one from
    that Component in its Display Pose. A Guide Image is proof_views.py's
    guide sheet of the Proof at the cameras it was drawn from, of its one
    Component or else of the assembly. Returns the records ``APPROVAL.json``
    keeps; Refusal on a reference without a camera, a guide without
    cameras, a guide of transformation steps, or a render that fails."""

    run = render_runner()
    shutil.rmtree(proof / RENDER_EVIDENCE, ignore_errors=True)
    records = []
    for reference in design_contract.get("references") or ():
        name, shows, camera = reference.get("file"), reference.get("shows") or "", reference.get("camera")
        if not isinstance(camera, (list, tuple)) or len(camera) != 2:
            raise Refusal("reference %s has no Reference Camera; a sealed reference is the approved Proof "
                          "rendered at its camera" % name)
        az, el = float(camera[0]), float(camera[1])
        if shows == "assembly":
            entry = assembly_entry(proof)
        elif shows.startswith("geometry:"):
            part = proof / ("part_%s.step.py" % shows.split(":", 1)[1])
            if not part.is_file():
                raise Refusal("reference %s shows %s, and the Proof has no %s" % (name, shows, part.name))
            entry = holder / ("posed_%s" % part.name.replace("-", "_"))
            entry.write_text(POSED_ENTRY % {"proof": str(proof), "part": part.name}, encoding="utf-8")
        else:
            raise Refusal("reference %s shows %r, which no Proof entry renders" % (name, shows))
        out = holder / ("render-%s" % Path(name).stem)
        out.mkdir()
        made = out / ("az%g_el%g.png" % (az, el))
        drawn = [shows.split(":", 1)[1]] if shows.startswith("geometry:") else None
        _render(run, [sys.executable, str(CAD_SCRIPTS / "render_review"), str(entry),
                      "--view=%g,%g" % (az, el), "-o", str(out)], proof, name, "render_review", made,
                render_seconds(design_contract, drawn))
        _save_as(made, holder / name)
        records.append({"file": name, "kind": "reference", "shows": shows, "camera": [az, el],
                        "sha256": sha256(holder / name)})
    for guide in design_contract.get("guides") or ():
        name = guide.get("file")
        if guide.get("steps"):
            raise Refusal("guide %s draws transformation steps, which no single render of the Proof shows; "
                          "a seal replaces every Guide Image with the Proof (ADR 0103)" % name)
        views = guide_views(images, guide, given_views)
        geometries = guide.get("geometries") or []
        entry = (proof / ("part_%s.step.py" % geometries[0])) if len(geometries) == 1 else assembly_entry(proof)
        made = holder / ("guide-render-%s.png" % Path(name).stem)
        _render(run, [sys.executable, str(PROOF_VIEWS), "guide", str(entry),
                      *("--view=%g,%g" % (az, el) for az, el in views), "-o", str(made),
                      "--title", "Approved Proof: %s" % (guide.get("shows") or name)], proof, name,
                "proof_views.py guide", made,
                render_seconds(design_contract, geometries[:1] if len(geometries) == 1 else None, len(views)))
        _save_as(made, holder / name)
        records.append({"file": name, "kind": "guide", "shows": guide.get("shows") or "", "views": views,
                        "sha256": sha256(holder / name)})
    return records


def replace_contract_images(images: Path, holder: Path, records: list, previous: dict) -> None:
    """Move each design-time image to ``images/design-refs/`` and put the
    Proof render in its place. A re-seal finds the archive already there:
    the image it replaces must then be the earlier seal's render
    (``previous``, file -> sha256), never an image the archive lacks."""

    archive = images / DESIGN_REFS
    archive.mkdir(exist_ok=True)
    for record in records:
        current = images / record["file"]
        kept = archive / record["file"]
        if kept.exists():
            if current.exists() and sha256(current) != previous.get(record["file"]):
                raise Refusal("%s is neither the earlier seal's render nor archived in %s/; move the new "
                              "design image there by hand first" % (record["file"], DESIGN_REFS))
        elif current.exists():
            shutil.move(str(current), str(kept))
        else:
            raise Refusal("the contract's image %s is not in %s" % (record["file"], images))
        shutil.copyfile(holder / record["file"], current)


def inputs_report(args) -> list[str]:
    """The re-seal path: each check input the contract needs, present or not,
    and which design step writes it."""

    from workshop.wish.seed import required_check_inputs

    proof = Path(args.proof).resolve()
    design_contract = read_contract(Path(args.contract).resolve())
    lines = []
    for item in required_check_inputs(design_contract):
        present = (proof / item.path).is_file()
        lines.append("%s %s  (%s; written by %s)" % ("ok     " if present else "MISSING", item.path, item.when,
                                                    item.written_by))
    return lines


def check_fit_table(proof: Path, refit: bool) -> str:
    """The cadfits fit table this seal records (Workshop ADR 0105): the one
    ``WORKSHOP_FIT_TABLE`` names, which every gate of this seal built with,
    else the current table. A re-seal keeps the table the owner approved
    the Proof with unless ``--refit`` says the owner ordered it rebuilt
    under another."""

    from workshop.wish.fit_tables import FIT_TABLE_ENV, approval_fit_table, sealing_fit_table

    try:
        name = sealing_fit_table(os.environ)
    except ValueError as exc:
        raise Refusal(str(exc)) from exc
    try:
        previous = json.loads((proof / APPROVAL).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return name
    if not isinstance(previous, dict):
        return name
    try:
        approved = approval_fit_table(previous)
    except ValueError as exc:
        raise Refusal(str(exc)) from exc
    if approved != name and not refit:
        raise Refusal("this Proof was approved with fit table %s, and this seal builds with %s: export "
                      "%s=%s to re-seal it as approved, or pass --refit when the owner ordered it rebuilt "
                      "under %s" % (approved, name, FIT_TABLE_ENV, approved, name))
    return name


KIT_MANUAL_FILE = "approved/kit-manual.pdf"


def check_kit_manual(proof: Path, args, design_contract: dict) -> bytes | None:
    """The owner-approved kit Manual's bytes (Workshop ADR 0104 decision 5),
    or None when this seal carries none."""

    given = getattr(args, "kit_manual", None)
    if given is None:
        try:
            previous = json.loads((proof / APPROVAL).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            previous = None
        if isinstance(previous, dict) and previous.get("kit_manual") is not None:
            raise Refusal("the previous approval sealed the owner-approved kit Manual: pass --kit-manual "
                          "with the PDF the owner approved, so this seal keeps it")
        return None
    if not isinstance(design_contract.get("assembly_tree"), dict):
        raise Refusal("--kit-manual is for a kit: this contract has no Assembly Tree")
    try:
        content = Path(given).read_bytes()
    except OSError as exc:
        raise Refusal("no kit Manual at %s: %s" % (given, exc)) from exc
    if not content.startswith(b"%PDF"):
        raise Refusal("%s is not a PDF" % given)
    return content


def prechecks(args, *, checklist: Path | None) -> tuple:
    """Everything the seal checks before its batch, in seconds or minutes:
    ``(proof, contract, critic verdict, design contract, check inputs,
    identities record)``."""

    from workshop.errors import ContractError
    from workshop.wish.seed import check_critic_requirements

    proof = Path(args.proof).resolve()
    contract = Path(args.contract).resolve()
    given = ((proof, "Proof directory"), (contract, "contract"))
    if checklist is not None:
        given += ((checklist, "Concept Checklist"),)
    for path, what in given:
        if not path.exists():
            raise Refusal("no %s at %s" % (what, path))
    write_tools_record(proof)
    try:
        critic = json.loads((proof / CRITIC).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise Refusal("no readable %s in the Proof: %s" % (CRITIC, exc)) from exc
    verdict = critic.get("verdict") if isinstance(critic, dict) else None
    if verdict != "agree" and not args.open_lines_approved:
        raise Refusal("the Proof Critic's verdict is %r; seal only after it agrees, or pass "
                      "--open-lines-approved when the owner approved its open lines at Stage 4" % verdict)
    args.fit_table = check_fit_table(proof, getattr(args, "refit", False))
    check_wish_objective(contract)
    design_contract = read_contract(contract)
    try:
        check_critic_requirements(critic, design_contract)
    except ContractError as exc:
        raise Refusal(str(exc)) from exc
    check_inputs = check_seed_inputs(proof, design_contract)
    args.kit_manual_bytes = check_kit_manual(proof, args, design_contract)
    record = identities(proof, contract)
    if record.get("contract_sha256") != sha256(contract):
        raise Refusal("make_round read another contract than %s" % contract)
    # Fail fast (2026-12-01): seconds first, then the second build (a
    # minute per Component); every gate that takes hours comes after.
    check_rules(proof, record)
    check_seed_size(proof, record, checklist, getattr(args, "kit_manual_bytes", None))
    check_final_files(proof)
    check_step_bytes(proof, contract, record)
    return proof, contract, verdict, design_contract, check_inputs, record


def check_seed_size(proof: Path, record: dict, checklist: Path | None, kit_manual: bytes | None) -> None:
    """Refuse, before the batch, a seal whose seed the run would refuse as
    too large (``workshop.wish.seed.seed_size_problems``, the same limits
    the run start checks): the seed files as the seal will leave them, each
    Component's built STEP as its ``approved/`` copy, the checklist and the
    kit Manual. ``APPROVAL.json`` is not written yet; the wish's own check
    at the seal's end counts it."""

    from workshop.wish.seed import seed_size_problems

    sizes = {path: (proof / path).stat().st_size for path in manifest(proof)
             if not path.startswith(APPROVED_DIR + "/")}
    for role in record.get("components") or {}:
        built = proof / ("part_%s.step" % role)
        if built.is_file():
            sizes["%s/%s" % (APPROVED_DIR, built.name)] = built.stat().st_size
    if checklist is not None and checklist.is_file():
        sizes[CHECKLIST] = checklist.stat().st_size
    if kit_manual is not None:
        sizes[KIT_MANUAL_FILE] = len(kit_manual)
    problems = seed_size_problems(sizes)
    if problems:
        raise Refusal("a seeded run would refuse this Proof's seed: %s" % "; ".join(problems))


def preflight(args) -> dict:
    """``seal_proof.py preflight``: the seal's prechecks, its contract image
    renders and the design batch's ``PREFLIGHT_LAYERS`` (the cheap gates,
    the print gates and, last, a kit's tree checks), so a defect a seal
    would meet is met before the seal. It writes no approval: ``APPROVAL.json`` and ``approved/`` are left as
    they were, and its batch record is ``PREFLIGHT_RECORD``."""

    proof, contract, _verdict, design_contract, _check_inputs, record = prechecks(args, checklist=None)
    # The seal renders the contract images before its batch; so does the
    # preflight, into a holder it then removes: it replaces no image.
    holder = Path(tempfile.mkdtemp(prefix=".seal-proof-images-", dir=proof.parent))
    try:
        render_contract_images(proof, design_contract,
                               Path(args.images).resolve() if getattr(args, "images", None) else contract.parent,
                               parse_guide_views(getattr(args, "guide_view", None)), holder)
    finally:
        shutil.rmtree(holder, ignore_errors=True)
    held = set_aside(proof / APPROVED_DIR)
    try:
        batch = dry_run_batch(proof, contract, design_contract, args.nozzle, preflight=True)
    finally:
        restore(held, proof / APPROVED_DIR)
    return {"components": sorted(record["components"]), "batch": batch}


def seal(args) -> dict:
    checklist = Path(args.checklist).resolve()
    proof, contract, verdict, design_contract, check_inputs, record = prechecks(args, checklist=checklist)
    # Issue #241: a re-seal's old approved/ copies are STEP files no
    # Component builds, which the batch's project check refuses as strays.
    # They wait outside the Proof and come back if this seal refuses, so a
    # failed re-seal leaves the previous seal whole.
    held = set_aside(proof / APPROVED_DIR)
    try:
        document = _seal_after_set_aside(args, proof, contract, checklist, verdict, design_contract,
                                         check_inputs, record)
    except BaseException:
        restore(held, proof / APPROVED_DIR)
        raise
    if held is not None:
        shutil.rmtree(held.parent)
    # The seal ends where the wish starts: the wish's own admission checks.
    check_wish_readiness(proof, contract, design_contract,
                         Path(args.images).resolve() if getattr(args, "images", None) else contract.parent)
    return document


def kit_step_writes(proof: Path) -> list:
    """One line per kit STEP the sealed print layout records: written with
    or without pcurves (2026-11-30), and why a fallback kept them."""

    try:
        writes = json.loads((proof / "measure/kit/print.json").read_text(encoding="utf-8")).get("step_writes")
    except (OSError, ValueError, AttributeError):
        return []
    if not isinstance(writes, dict):
        return []
    return ["%s written %s (largest boundary gap %s mm)%s"
            % (path, "without pcurves" if record.get("write") == "no-pcurves" else "with pcurves",
               record.get("max_boundary_mm"), ": " + record["refused"] if record.get("refused") else "")
            for path, record in sorted(writes.items()) if isinstance(record, dict)]


def set_aside(directory: Path):
    """Move ``directory`` into a fresh hidden directory beside the Proof,
    outside it but on its filesystem, so the move is a rename and a seal
    killed midway leaves the copies where the owner can find them; return
    its new path, or None when it does not exist."""

    if not directory.exists():
        return None
    holder = Path(tempfile.mkdtemp(prefix=".seal-proof-approved-", dir=directory.parent.parent))
    return Path(shutil.move(str(directory), str(holder / directory.name)))


def restore(held, directory: Path) -> None:
    """Put a set-aside directory back, replacing whatever the failed seal
    left in its place."""

    if held is None:
        return
    if directory.exists():
        shutil.rmtree(directory)
    shutil.move(str(held), str(directory))
    shutil.rmtree(held.parent, ignore_errors=True)


def _seal_after_set_aside(args, proof, contract, checklist, verdict, design_contract, check_inputs,
                          record) -> dict:
    images = Path(args.images).resolve() if getattr(args, "images", None) else contract.parent
    holder = Path(tempfile.mkdtemp(prefix=".seal-proof-images-", dir=proof.parent))
    try:
        # Fail fast (2026-11-30): the contract images first, before the
        # batch's hours of tree checks, print gates and final verification,
        # so a Proof that cannot render refuses in minutes. A render is a
        # pure function of the Proof's sources, which must then still be the
        # bytes it drew when the approval is written.
        drawn = render_sources(proof)
        contract_images = render_contract_images(proof, design_contract, images,
                                                 parse_guide_views(getattr(args, "guide_view", None)), holder)
        return _seal_after_renders(args, proof, contract, checklist, verdict, design_contract, check_inputs,
                                   record, images, holder, contract_images, drawn)
    finally:
        shutil.rmtree(holder, ignore_errors=True)


def render_sources(proof: Path) -> dict:
    """What a contract image render reads from the Proof: every seed file
    of its code (``*.py``) and of its Print Sheets (``print/``), by sha256."""

    return {path: digest for path, digest in manifest(proof).items()
            if path.endswith(".py") or path.startswith("print/")}


def _seal_after_renders(args, proof, contract, checklist, verdict, design_contract, check_inputs, record,
                        images, holder, contract_images, drawn) -> dict:
    batch = dry_run_batch(proof, contract, design_contract, args.nozzle)
    # The batch ran (or reused) the print gates; their summary must cover
    # every Component at this nozzle over the current sources.
    check_print_gates(proof, record["components"], args.nozzle)

    copied = proof / CHECKLIST
    if checklist != copied:
        if copied.exists() and copied.read_bytes() != checklist.read_bytes():
            raise Refusal("%s already holds another checklist" % copied)
        shutil.copyfile(checklist, copied)
    approved = proof / APPROVED_DIR
    if approved.exists():
        shutil.rmtree(approved)
    approved.mkdir()
    if getattr(args, "kit_manual_bytes", None) is not None:
        (proof / KIT_MANUAL_FILE).write_bytes(args.kit_manual_bytes)
    components = {}
    for role, component in sorted(record["components"].items()):
        built = proof / ("part_%s.step" % role)
        if not built.is_file() or sha256(built) != component["step_sha256"]:
            raise Refusal("part_%s.step is not the STEP make_round built" % role)
        target = approved / built.name
        shutil.copyfile(built, target)
        components[role] = {**component, "approved_step": "%s/%s" % (APPROVED_DIR, built.name),
                            "parts": part_measures(target)}
    moved = sorted(path for path in set(drawn) | set(render_sources(proof))
                   if drawn.get(path) != render_sources(proof).get(path))
    if moved:
        raise Refusal("the Proof's sources changed while it was sealed (%s); the contract images were rendered "
                      "from the earlier bytes; seal again" % ", ".join(moved[:8]))
    return _write_approval(args, proof, contract, copied, verdict, record, components, batch, check_inputs,
                           contract_images, images, holder)


def parse_guide_views(values) -> dict:
    """``--guide-view FILE=AZ,EL`` (repeated, in order) -> file -> cameras."""

    views = {}
    for value in values or ():
        name, sep, camera = str(value).partition("=")
        try:
            az, el = (float(v) for v in camera.split(","))
        except ValueError:
            az = None
        if not sep or az is None:
            raise Refusal("--guide-view must be FILE=AZ,EL, not %r" % value)
        views.setdefault(name, []).append([az, el])
    return views


def _write_approval(args, proof, contract, copied, verdict, record, components, batch, check_inputs,
                    contract_images, images, holder) -> dict:
    from workshop.wish.seed import seed_contract_sha256

    files = manifest(proof)
    document = {
        "schema_version": SCHEMA_VERSION,
        "tool": "design-a-toy seal_proof",
        # The hash a seeded run binds: without a Bought Parts block, which
        # prices the design and shapes nothing (ADR 0095, 2026-11-07).
        "contract_sha256": seed_contract_sha256(contract.read_text(encoding="utf-8")),
        "components": components,
        "assembly_identity": record["assembly_identity"],
        # ADR 0103: the contract's images, now renders of this Proof.
        "contract_images": contract_images,
        "critic": {"sha256": sha256(proof / CRITIC), "verdict": verdict,
                   "open_lines_approved": bool(args.open_lines_approved and verdict != "agree")},
        "checklist_sha256": sha256(copied),
        "make_round_sha256": sha256(MAKE_ROUND),
        "skills_lock_sha256": sha256(LOCK),
        "print_details_sha256": sha256(proof / "features/print_details.py"),
        # ADR 0105: the cadfits table every gate of this seal built with,
        # which a seeded run pins its builds to.
        "fit_table": args.fit_table,
        "nozzle_mm": args.nozzle,
        "approved_by": args.approved_by,
        "date": args.date or datetime.date.today().isoformat(),
        "design_cost_units": args.cost,
        "check_inputs": check_inputs,
        "batch": batch,
        "manifest": files,
        "manifest_sha256": manifest_sha256(files),
    }
    if getattr(args, "kit_manual_bytes", None) is not None:
        # Workshop ADR 0104 decision 5: the Manual the owner approved.
        document["kit_manual"] = {"file": KIT_MANUAL_FILE, "sha256": files[KIT_MANUAL_FILE]}
    try:
        previous = {item["file"]: item["sha256"] for item in
                    json.loads((proof / APPROVAL).read_text(encoding="utf-8")).get("contract_images") or ()}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        previous = {}
    replace_contract_images(images, holder, contract_images, previous)
    if contract_images:
        _rekey_after_images(proof, contract, document)
    (proof / APPROVAL).write_text(json.dumps(document, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return document


def _rekey_after_images(proof: Path, contract: Path, document: dict) -> None:
    """A carry key binds the reference bytes a review saw (make_round's
    ``carry_key``), and ADR 0103 replaces every reference with a render
    after the identities were read. So the keys are read again over the
    sealed images; a seeded run's exact Component then carries. Nothing
    else may have moved: a B-rep, STEP or contract-rows change refuses."""

    again = identities(proof, contract)
    if again.get("assembly_identity") != document["assembly_identity"]:
        raise Refusal("the assembly identity changed while the contract images were sealed")
    for role, component in document["components"].items():
        now = (again.get("components") or {}).get(role) or {}
        for key in ("identity", "step_sha256", "contract_rows"):
            if now.get(key) != component.get(key):
                raise Refusal("%s's %s changed while the contract images were sealed" % (role, key))
        component["carry_key"] = now.get("carry_key")


def check_wish_readiness(proof: Path, contract: Path, design_contract: dict, images: Path) -> None:
    """Refuse a seal ``workshop wish --seed-source`` would refuse: the
    wish's own admission (``cli.main.seed_wish_readiness``) over this
    contract, the images it names under ``images`` as build-a-toy passes
    them, and this Proof. A seal that passes it is one a Wish starts from;
    duplicate image bytes (#355) or an image that is not the sealed render
    fails here in seconds, not after a run starts."""

    from cli.main import seed_wish_readiness
    from workshop.errors import WorkshopError

    def files(items):
        return [images / str(item.get("file")) for item in items or () if isinstance(item, dict)]

    try:
        seed_wish_readiness(contract, files(design_contract.get("references")),
                            files(design_contract.get("guides")),
                            files((design_contract.get("print") or {}).get("art")), proof)
    except WorkshopError as exc:
        raise Refusal("%s %s: %s. %s is written; fix the cause and seal again"
                      % (WISH_WOULD_REFUSE, proof, exc, APPROVAL)) from exc


# The words a seal refused by the wish's admission starts with; the timing
# ledger classes them as a seed mismatch (Workshop ADR 0106).
WISH_WOULD_REFUSE = "workshop wish --seed-source would refuse"


def verify(args) -> list[str]:
    """Every way the Proof no longer matches its APPROVAL.json."""

    proof = Path(args.proof).resolve()
    try:
        document = json.loads((proof / APPROVAL).read_text(encoding="utf-8"))
        sealed = document["manifest"]
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise Refusal("no readable %s: %s" % (APPROVAL, exc)) from exc
    if document.get("schema_version") not in VERIFIED_SCHEMAS:
        raise Refusal("%s schema_version %r is not %d; a Proof sealed before ADR 0098 is re-sealed: run "
                      "seal_proof.py inputs %s --contract CONTRACT.md, then seal again"
                      % (APPROVAL, document.get("schema_version"), SCHEMA_VERSION, proof))
    problems = []
    if manifest_sha256(sealed) != document.get("manifest_sha256"):
        problems.append("the manifest does not hash to manifest_sha256")
    current = manifest(proof)
    problems += ["missing: %s" % path for path in sorted(set(sealed) - set(current))]
    problems += ["extra: %s" % path for path in sorted(set(current) - set(sealed))]
    problems += ["changed: %s" % path for path in sorted(set(sealed) & set(current)) if sealed[path] != current[path]]
    if args.contract:
        # The seal binds seed_contract_sha256 (no build name line, no Bought
        # Parts block), the hash `workshop wish --seed-source` checks.
        from workshop.wish.seed import seed_contract_sha256
        text = Path(args.contract).read_text(encoding="utf-8")
        if seed_contract_sha256(text) != document.get("contract_sha256"):
            problems.append("the contract's sha256 is not the sealed contract_sha256")
    return problems


def main(argv=None) -> int:
    """Run one seal_proof command, timed in the Workshop timing ledger
    (Workshop ADR 0106). The ledger only records; the exit code is
    ``_main``'s own."""

    given = list(sys.argv[1:] if argv is None else argv)
    command = given[0] if given and not given[0].startswith("-") else "help"
    if command in ("seal", "preflight"):
        pin = pinned_tools()
        if pin is None:
            return run_pinned(given)
        try:
            check_pinned(pin)
        except Refusal as exc:
            print("seal_proof: %s" % exc, file=sys.stderr)
            return 1
        print("seal_proof: running from a snapshot of the tools at %s (tools sha256 %s, HEAD %s%s)"
              % (pin["root"], str(pin.get("tools_sha256"))[:12], str(pin.get("head"))[:12],
                 ", with uncommitted tool changes" if pin.get("uncommitted") else ""), flush=True)
    # Every tool the seal starts gets one BLAS/OpenMP/OCCT thread unless the
    # caller set one (cad/scripts/cadthreads.py).
    import runpy

    runpy.run_path(str(CAD_SCRIPTS / "cadthreads.py"))["pin"](occ=False)
    try:
        from workshop.runtime import timing_ledger
    except Exception:  # noqa: BLE001 - outside a Workshop install, no ledger
        return _main(argv)
    proof = next((Path(item) for item in given[1:] if not item.startswith("-") and Path(item).is_dir()), None)
    LAST_REFUSAL.clear()
    with timing_ledger.timed("seal_proof/%s" % command, tool="seal_proof", project=proof, argv=given,
                             fingerprint=command in ("seal", "preflight")) as span:
        code = _main(argv)
        span.exit_code = code
        if LAST_REFUSAL:
            span.reason = span.output = LAST_REFUSAL[-1]
        if proof is not None and command in ("seal", "preflight"):
            span.evidence = str(proof / (PREFLIGHT_RECORD if command == "preflight" else "measure/seeded-batch.json"))
        return code


# The refusal ``_main`` printed last, for the timing ledger's reason.
LAST_REFUSAL: list = []


def _main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("seal")
    p.add_argument("proof")
    p.add_argument("--contract", required=True)
    p.add_argument("--checklist", required=True)
    p.add_argument("--nozzle", type=float, required=True)
    p.add_argument("--approved-by", required=True)
    p.add_argument("--date")
    p.add_argument("--cost", type=float, help="the design's cost in units, from build-a-toy's tokens.py")
    p.add_argument("--open-lines-approved", action="store_true")
    p.add_argument("--images", help="where the contract's images are (default: the contract's directory)")
    p.add_argument("--guide-view", action="append", metavar="FILE=AZ,EL",
                   help="a camera a Guide Image is drawn from, once per view in order (ADR 0103)")
    p.add_argument("--kit-manual", metavar="PDF",
                   help="the kit Manual the owner approved, shipped byte for byte (Workshop ADR 0104)")
    p.add_argument("--refit", action="store_true",
                   help="the owner ordered this approved Proof rebuilt under the fit table WORKSHOP_FIT_TABLE "
                        "names (default: the current one) instead of the one it was approved with (ADR 0105)")
    p = sub.add_parser("preflight", help="the seal's checks up to final verification; writes no approval")
    p.add_argument("proof")
    p.add_argument("--contract", required=True)
    p.add_argument("--images", help="where the contract's images are (default: the contract's directory)")
    p.add_argument("--guide-view", action="append", metavar="FILE=AZ,EL")
    p.add_argument("--nozzle", type=float, required=True)
    p.add_argument("--open-lines-approved", action="store_true")
    p.add_argument("--kit-manual", metavar="PDF")
    p.add_argument("--refit", action="store_true")
    p = sub.add_parser("verify")
    p.add_argument("proof")
    p.add_argument("--contract")
    p = sub.add_parser("inputs")
    p.add_argument("proof")
    p.add_argument("--contract", required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == "inputs":
            lines = inputs_report(args)
            for line in lines:
                print("seal_proof: %s" % line)
            return 1 if any(line.startswith("MISSING") for line in lines) else 0
        if args.command == "preflight":
            done = preflight(args)
            print("seal_proof: preflight passed for %d Component(s); the Coupled Interfaces and final "
                  "verification are the seal's" % len(done["components"]))
            return 0
        if args.command == "seal":
            document = seal(args)
            print("seal_proof: sealed %d Component(s), manifest %s" % (len(document["components"]),
                                                                       document["manifest_sha256"][:12]))
            for line in kit_step_writes(Path(args.proof).resolve()):
                print("seal_proof: %s" % line)
            return 0
        problems = verify(args)
    except Refusal as exc:
        LAST_REFUSAL.append(str(exc))
        print("seal_proof: %s" % exc, file=sys.stderr)
        return 1
    for line in problems:
        print("seal_proof: %s" % line, file=sys.stderr)
    if not problems:
        print("seal_proof: the Proof matches its approval")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
