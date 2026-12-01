#!/usr/bin/env python3
"""One Part's print gates in one process (2026-12-01).

    gate_bundle.py SPEC.json

make_round runs check_thickness, check_overhang and check_mesh on each
Part. Started one process per gate, each paid Python's and OCP's start-up
(about 2.4 s) three times a Part; on the Kyoto kit (168 Parts) that was most
of the gates' 1,725 s. Here the three gate scripts are loaded once and each
one's ``main()`` runs in turn, exactly as its own process would run it:

- its ``sys.argv`` is the command make_round would have run;
- its stdout and stderr are captured at the file descriptors, so what a
  C++ library writes is captured too, each gate into its own files;
- its ``WORKSHOP_GEOMETRY_FAILURE_FD`` is its own descriptor;
- its exit status is what ``sys.exit(main())`` would give, an uncaught
  exception included (a traceback on its stderr and status 1).

Each gate still reads its own Part from the round's B-rep bundle and
tessellates it itself: a shape carries the triangulation a gate puts on it,
so sharing one shape could change what a later gate measures. make_round
bundles only a Part read from its kept bundle; should a gate still build
its entry from source, every module loaded from the project directory is
dropped before the next gate, so no build's feature tags reach another.

The spec is ``{"cad": DIR, "progress": FILE, "gates": [{"name", "argv",
"stdout", "stderr", "failure_fd"}]}``. Before each gate a line
``start <n>`` and after it ``done <n> <status>`` is appended to the progress
file; make_round times each gate from its ``start`` line and ends the
process when one runs over its time, as it ends a gate's own process.
"""

from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import os
import sys
import traceback


def _load(cad: str, name: str):
    path = os.path.join(cad, "check_" + name)
    loader = importlib.machinery.SourceFileLoader("gate_bundle_check_" + name, path)
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    saved = sys.argv
    sys.argv = [path]
    try:
        loader.exec_module(module)
    finally:
        sys.argv = saved
    return module


def _status(code) -> int:
    """The exit status ``sys.exit(code)`` gives."""

    if code is None:
        return 0
    if isinstance(code, int):
        return code & 0xFF
    print(code, file=sys.stderr)
    return 1


def _run(module, argv: list[str]) -> int:
    sys.argv = list(argv)
    try:
        return _status(module.main())
    except SystemExit as stop:
        return _status(stop.code)
    except KeyboardInterrupt:
        raise
    except BaseException:  # noqa: BLE001 - a gate's own process would print it and exit 1
        traceback.print_exc()
        return 1


def _redirected(path: str, fd: int) -> int:
    """Point ``fd`` at a fresh ``path``; the descriptor it had, to restore."""

    saved = os.dup(fd)
    target = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o644)
    os.dup2(target, fd)
    os.close(target)
    return saved


def _purge_project_modules(project: str) -> None:
    """Drop every module loaded from ``project`` (printlib's rule): the next
    gate imports them afresh, as its own process would."""

    root = os.path.realpath(project)
    for name, module in list(sys.modules.items()):
        origin = getattr(module, "__file__", None)
        if origin and os.path.realpath(origin).startswith(root + os.sep):
            sys.modules.pop(name, None)


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 1:
        print("usage: gate_bundle.py SPEC.json", file=sys.stderr)
        return 2
    with open(argv[0], encoding="utf-8") as handle:
        spec = json.load(handle)
    cad = spec["cad"]
    # A gate run as a script finds its libraries beside it, and nothing here.
    sys.path[0] = cad
    modules = {}
    with open(spec["progress"], "a", encoding="utf-8", buffering=1) as progress:
        for n, gate in enumerate(spec["gates"]):
            if n:
                _purge_project_modules(os.getcwd())
            progress.write("start %d\n" % n)
            sys.stdout.flush()
            sys.stderr.flush()
            out = _redirected(gate["stdout"], 1)
            err = _redirected(gate["stderr"], 2)
            os.environ["WORKSHOP_GEOMETRY_FAILURE_FD"] = str(gate["failure_fd"])
            try:
                try:
                    if gate["name"] not in modules:
                        # Loaded under the gate's own descriptors: what loading
                        # prints is what its own process would have printed.
                        modules[gate["name"]] = _load(cad, gate["name"])
                    status = _run(modules[gate["name"]], gate["argv"])
                except KeyboardInterrupt:
                    raise
                except BaseException:  # noqa: BLE001 - a script that fails to load exits 1
                    traceback.print_exc()
                    status = 1
            finally:
                sys.stdout.flush()
                sys.stderr.flush()
                os.dup2(out, 1)
                os.dup2(err, 2)
                os.close(out)
                os.close(err)
            progress.write("done %d %d\n" % (n, status))
    return 0


if __name__ == "__main__":
    sys.exit(main())
