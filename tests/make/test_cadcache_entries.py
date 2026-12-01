"""cadcache entries are whole, built once and keyed on what builds them.

Kyoto, 2026-12-01: seal r15 bound Component `gion-canal` at identity
4f29d1a1 from cache entries a killed `gen` and the `gen` after it wrote
together (the killed one's cadcache worker kept running). Every cold build of
the same sources gives c5607aff, so the seeded run refused the seal. A
component round also runs four builds of the Component at once on one cold
cache, and one of them failed when another's save removed its file.

- a killed caller leaves no worker that later writes the cache;
- callers asking for one missing entry at once build it once, and all load it;
- a record and a B-rep from two builds are not one entry;
- the key covers the toolchain (the CAD libraries' bytes) and CAD env;
- a worker builds on one thread whatever its caller's environment says;
- ``CADCACHE_DIR`` moves the cache (seal_proof's cold build points it at an
  empty folder).
"""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
CAD_SCRIPTS = REPO / "src/workshop/make/skills/cad/scripts"
CADCACHE = CAD_SCRIPTS / "cadcache.py"


def load(path: Path = CADCACHE, name: str = "cadcache_under_test"):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


BODY = '''
import json, os, time
from pathlib import Path
from build123d import Box
HERE = Path(__file__).resolve().parent
def build(item):
    with open(HERE / "calls.log", "a") as log:
        log.write("%s %d\\n" % (item, os.getpid()))
    (HERE / ("started-" + item)).write_text(str(os.getpid()))
    time.sleep(float(os.environ.get("BODY_SLEEP", "0")))
    (HERE / ("finished-" + item)).write_text(str(os.getpid()))
    from OCP.OSD import OSD_ThreadPool
    env = {k: os.environ.get(k) for k in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "WORKSHOP_OCC_THREADS",
                                          "CADCACHE_JOBS")}
    return Box(1, 2, 3), {"env": env, "occ_threads": OSD_ThreadPool.DefaultPool_s().NbThreads()}
'''

CALLER = '''
import sys
sys.path.insert(0, %(scripts)r)
from cadcache import cached_map
out = cached_map("bodies:build", [%(item)r], root=%(root)r, inputs=lambda item: item)
print("volume", out[%(item)r][0].volume)
'''


def caller(root: Path, item: str, env: dict) -> subprocess.Popen:
    code = CALLER % {"scripts": str(CAD_SCRIPTS), "item": item, "root": str(root)}
    return subprocess.Popen([sys.executable, "-c", code], cwd=root, env=env, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True, start_new_session=True)


def wait_for(path: Path, seconds: float = 120) -> None:
    deadline = time.monotonic() + seconds
    while not path.exists():
        if time.monotonic() > deadline:
            raise AssertionError("%s never appeared" % path)
        time.sleep(0.05)


class EntryTest(unittest.TestCase):
    """No CAD build: the entry format, the key and the cache folder."""

    def setUp(self):
        self.cadcache = load()
        self.tmp = Path(tempfile.mkdtemp(prefix="cadcache-entries-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def _entry(self, brep_bytes: bytes, record_sha: str | None, version=2):
        brep, record = self.tmp / "x-0123.brep", self.tmp / "x-0123.json"
        brep.write_bytes(brep_bytes)
        document = {"meta": None}
        if version is not None:
            document["version"] = version
        if record_sha is not None:
            document["brep_sha256"] = record_sha
        record.write_text(json.dumps(document))
        return brep, record

    def test_a_record_and_a_brep_from_two_builds_are_not_an_entry(self):
        import hashlib

        brep, record = self._entry(b"first build", hashlib.sha256(b"first build").hexdigest())
        self.assertTrue(self.cadcache._whole(brep, record))
        brep.write_bytes(b"second build")   # another writer's B-rep under the first's record
        self.assertFalse(self.cadcache._whole(brep, record))

    def test_an_entry_without_a_hash_bound_record_is_rebuilt(self):
        # Entries written before this check (Kyoto's sealed ones among them)
        # name no B-rep, so they are never loaded again.
        brep, record = self._entry(b"old", None, version=None)
        self.assertFalse(self.cadcache._whole(brep, record))
        record.unlink()
        self.assertFalse(self.cadcache._whole(brep, record))

    def test_another_writers_temporary_files_and_this_key_survive_a_prune(self):
        cache = self.tmp / "c"
        cache.mkdir()
        keep = [cache / "x-new.brep", cache / "x-new.json", cache / "x-new.brep.123-ab.tmp", cache / "x-new.lock",
                cache / "x-other.brep.9-cd.tmp", cache / "x-up-old.brep"]
        gone = [cache / "x-old.brep", cache / "x-old.json"]
        for path in keep + gone:
            path.write_text("")
        self.cadcache._prune(cache / "x-new.brep")
        self.assertEqual(sorted(p.name for p in cache.iterdir()), sorted(p.name for p in keep))

    def _scripts_copy(self) -> Path:
        scripts = self.tmp / "scripts"
        (scripts / "packages/cadgen/src/cadgen").mkdir(parents=True)
        shutil.copy2(CADCACHE, scripts / "cadcache.py")
        (scripts / "cadfits.py").write_text("FIT = 0.1\n")
        (scripts / "packages/cadgen/src/cadgen/step_export.py").write_text("PCURVES = None\n")
        self.func = "bodies_%d" % time.monotonic_ns()
        (self.tmp / (self.func + ".py")).write_text("def build(item):\n    return None\n")
        return scripts

    def _key(self, scripts: Path) -> str:
        module = load(scripts / "cadcache.py", "cadcache_copy_%d" % time.monotonic_ns())
        return module.cache_key(self.func + ":build", "a", root=self.tmp, inputs=lambda item: item)

    def test_the_key_covers_the_cad_libraries(self):
        # The Kyoto entries matched their keys while a toolchain change could
        # not reach them: every CAD library a body imports is in the key.
        scripts = self._scripts_copy()
        first = self._key(scripts)
        self.assertEqual(self._key(scripts), first)
        (scripts / "cadfits.py").write_text("FIT = 0.2\n")
        second = self._key(scripts)
        self.assertNotEqual(second, first)
        (scripts / "packages/cadgen/src/cadgen/step_export.py").write_text("PCURVES = False\n")
        self.assertNotEqual(self._key(scripts), second)

    def test_the_key_covers_the_cad_environment(self):
        func = "bodies_env_%d" % time.monotonic_ns()
        (self.tmp / (func + ".py")).write_text("def build(item):\n    return None\n")
        key = lambda: self.cadcache.cache_key(func + ":build", "a", root=self.tmp, inputs=lambda i: i)  # noqa: E731
        with mock.patch.dict(os.environ):
            os.environ.pop("WORKSHOP_FIT_TABLE", None)
            unset = key()
            os.environ["WORKSHOP_FIT_TABLE"] = "fits-2026-11-13"
            self.assertNotEqual(key(), unset)
            # Thread counts are not in the key: the worker always builds on one.
            os.environ.pop("WORKSHOP_FIT_TABLE")
            os.environ["OMP_NUM_THREADS"] = "7"
            self.assertEqual(key(), unset)

    def test_cadcache_dir_moves_the_cache(self):
        with mock.patch.dict(os.environ):
            os.environ.pop("CADCACHE_DIR", None)
            self.assertEqual(self.cadcache.cache_dir(self.tmp, "a.b:c"), self.tmp / ".cache/cadcache/a.b.c")
            os.environ["CADCACHE_DIR"] = str(self.tmp / "cold")
            self.assertEqual(self.cadcache.cache_dir(self.tmp, "a.b:c"), self.tmp / "cold/a.b.c")


class BuildTest(unittest.TestCase):
    """Tiny real builds (one box each, one thread)."""

    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="cadcache-build-"))
        self.addCleanup(shutil.rmtree, self.root, True)
        (self.root / "bodies.py").write_text(BODY)
        self.env = {key: value for key, value in os.environ.items() if key != "CADCACHE_DIR"}

    def entries(self) -> list:
        cache = self.root / ".cache/cadcache/bodies.build"
        return sorted(p.name for p in cache.glob("*.brep")) if cache.is_dir() else []

    def calls(self) -> list:
        log = self.root / "calls.log"
        return log.read_text().split("\n")[:-1] if log.exists() else []

    def test_a_killed_caller_leaves_no_worker_writing_the_cache(self):
        # Kyoto 2026-11-30: `timeout 595 gen` killed the gen alone, not its
        # cadcache worker, which went on building and wrote the cache beside
        # the next gen. Here the caller alone is killed mid-build.
        first = caller(self.root, "slow", {**self.env, "BODY_SLEEP": "4"})
        wait_for(self.root / "started-slow")
        os.kill(first.pid, signal.SIGKILL)
        first.communicate()
        time.sleep(7)
        self.assertFalse((self.root / "finished-slow").exists(), "the orphaned worker went on building")
        self.assertEqual(self.entries(), [], "the orphaned worker wrote a cache entry")
        # The next caller builds the entry whole, and alone.
        second = caller(self.root, "slow", self.env)
        stdout, stderr = second.communicate(timeout=300)
        self.assertEqual(second.returncode, 0, stderr)
        self.assertEqual(len(self.entries()), 1)

    def test_callers_asking_at_once_build_one_entry_and_all_load_it(self):
        # A component round runs gen, brepbundle, the reproduction build and
        # kit_print_parts at once, each asking a cold cache for every body.
        env = {**self.env, "BODY_SLEEP": "2"}
        callers = [caller(self.root, "shared", env) for _ in range(3)]
        outputs = [process.communicate(timeout=300) for process in callers]
        for process, (stdout, stderr) in zip(callers, outputs):
            self.assertEqual(process.returncode, 0, stderr)
            self.assertIn("volume 6.0", stdout)
        self.assertEqual(len(self.calls()), 1, self.calls())
        self.assertEqual(len(self.entries()), 1)

    def test_a_worker_builds_on_one_thread_whatever_its_caller_set(self):
        sys.path.insert(0, str(CAD_SCRIPTS))
        self.addCleanup(sys.path.remove, str(CAD_SCRIPTS))
        cadcache = load()
        env = {"OMP_NUM_THREADS": "8", "OPENBLAS_NUM_THREADS": "8", "WORKSHOP_OCC_THREADS": "8",
               "CADCACHE_JOBS": "8"}
        with mock.patch.dict(os.environ, env):
            os.environ.pop("CADCACHE_DIR", None)
            out = cadcache.cached_map("bodies:build", ["one"], root=self.root, inputs=lambda item: item)
        meta = out["one"][1]
        self.assertEqual(meta["occ_threads"], 1)
        self.assertEqual(set(meta["env"].values()), {"1"}, meta["env"])

    def test_cadcache_self_check(self):
        done = subprocess.run([sys.executable, str(CADCACHE)], capture_output=True, text=True, timeout=600)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)


if __name__ == "__main__":
    unittest.main()
