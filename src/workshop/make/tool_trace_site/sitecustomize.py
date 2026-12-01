"""Record the files a seal step's Python processes read (ADR 0098, 2026-12-01).

A seal step reuses an earlier pass only while every tool file it actually
loaded still has the bytes it loaded. ``seeded_batch`` puts this directory
first on ``PYTHONPATH`` and names a trace directory in
``WORKSHOP_TOOL_TRACE``; Python imports ``sitecustomize`` at startup, so
every Python process of the step (and every child that inherits its
environment) appends here, one line per path, each file it opens for
reading or writing, each module file it imports, and each process it
starts. Lines are written as they happen, so a process that ends by
``os._exit`` or a signal still leaves what it read.

Without ``WORKSHOP_TOOL_TRACE`` this file does nothing but hand over to any
other ``sitecustomize`` on the path. It never changes what a tool does.
"""

import os
import sys

TRACE_ENV = "WORKSHOP_TOOL_TRACE"


def _chain() -> None:
    """Import the next ``sitecustomize`` on the path, as Python would have."""

    here = os.path.dirname(os.path.abspath(__file__))
    module = sys.modules.pop("sitecustomize", None)
    saved = list(sys.path)
    try:
        sys.path[:] = [item for item in sys.path if os.path.abspath(item or ".") != here]
        try:
            import sitecustomize  # noqa: F401
        except ImportError:
            pass
    finally:
        sys.path[:] = saved
        if module is not None and "sitecustomize" not in sys.modules:
            sys.modules["sitecustomize"] = module


def _install(directory: str) -> None:
    import json

    state = {"pid": None, "handle": None, "seen": set(), "busy": False}
    directory = os.path.abspath(directory)
    write_flags = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND

    def emit(kind, value):
        if state["busy"]:
            return
        state["busy"] = True
        try:
            if state["pid"] != os.getpid():
                # A forked child keeps its own file.
                state["pid"] = os.getpid()
                state["seen"] = set()
                name = os.path.join(directory, "%d-%s.trace" % (os.getpid(), os.urandom(6).hex()))
                state["handle"] = open(name, "a", encoding="utf-8")
                state["handle"].write(json.dumps(["process", list(sys.argv), sys.executable]) + "\n")
            token = (kind, value if isinstance(value, str) else json.dumps(value))
            if token in state["seen"]:
                return
            state["seen"].add(token)
            state["handle"].write(json.dumps([kind, value]) + "\n")
            state["handle"].flush()
        except Exception:  # noqa: BLE001 - a trace never breaks a tool
            pass
        finally:
            state["busy"] = False

    def path_of(value):
        if isinstance(value, bytes):
            value = os.fsdecode(value)
        elif hasattr(value, "__fspath__"):
            value = os.fsdecode(os.fspath(value))
        if not isinstance(value, str) or not value:
            return None
        path = os.path.abspath(value)
        if path == directory or path.startswith(directory + os.sep):
            return None
        return path

    def spawned(args, env):
        argv = [os.fsdecode(item) if isinstance(item, bytes) else str(item)
                for item in (args if isinstance(args, (list, tuple)) else [args])]
        inherits = env is None or (TRACE_ENV in env and env.get(TRACE_ENV) == os.environ.get(TRACE_ENV))
        emit("spawn", {"argv": argv, "traced": bool(inherits)})

    def hook(event, args):
        if state["busy"]:
            return
        try:
            if event == "open":
                path = path_of(args[0])
                if path is None:
                    return
                mode, flags = args[1], args[2] if len(args) > 2 else 0
                writes = (isinstance(mode, str) and any(char in mode for char in "wax+")) or \
                    (not isinstance(mode, str) and isinstance(flags, int) and flags & write_flags)
                emit("write" if writes else "read", path)
            elif event in ("os.rename", "shutil.copyfile", "shutil.copytree"):
                source, target = path_of(args[0]), path_of(args[1])
                if source is not None:
                    emit("read", source)
                if target is not None:
                    emit("write", target)
            elif event in ("os.remove", "os.rmdir", "shutil.rmtree"):
                path = path_of(args[0])
                if path is not None:
                    emit("write", path)
            elif event == "subprocess.Popen":
                spawned(args[1], args[3])
            elif event == "os.exec":
                spawned(args[1], args[2])
            elif event == "os.posix_spawn":
                spawned(args[1], args[2])
        except Exception:  # noqa: BLE001
            pass

    sys.addaudithook(hook)
    # Modules imported before the hook (site, encodings, this file's own
    # imports) are the interpreter's; record any that came from a file.
    for module in list(sys.modules.values()):
        origin = getattr(module, "__file__", None)
        if origin:
            path = path_of(origin)
            if path is not None:
                emit("read", path)
    emit("read", os.path.abspath(__file__))


_trace = os.environ.get(TRACE_ENV)
if _trace and os.path.isdir(_trace):
    _install(_trace)
_chain()
