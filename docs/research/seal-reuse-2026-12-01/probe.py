"""Build one Component in this process and print every key earlier reuse attempts hashed.

usage: probe.py PROJECT PART_FILE [--parallel]
"""
import hashlib, importlib.util, json, os, sys, tempfile, time
from pathlib import Path

REPO = Path("/home/loginuserxx/harnesses/autonomous-workshop")
SCRIPTS = REPO / "src/workshop/make/skills/cad/scripts"
sys.path[:0] = [str(SCRIPTS), str(SCRIPTS / "packages/cadgen/src")]

project = Path(sys.argv[1]).resolve()
part = sys.argv[2]
parallel = "--parallel" in sys.argv
os.chdir(project)
sys.path.insert(0, str(project))

from cadgen.booleans import serial_booleans  # noqa: E402
if not parallel:
    serial_booleans()

t0 = time.time()
spec = importlib.util.spec_from_file_location("probe_part", project / part)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
shape = module.gen_step()
build_s = time.time() - t0
wrapped = getattr(shape, "wrapped", shape)

from cadgen.inspection_runtime import shape_identity  # noqa: E402
from OCP.BinTools import BinTools  # noqa: E402
from OCP.BRepTools import BRepTools  # noqa: E402
from OCP.GProp import GProp_GProps  # noqa: E402
from OCP.BRepGProp import BRepGProp  # noqa: E402
from OCP.Bnd import Bnd_Box  # noqa: E402
from OCP.BRepBndLib import BRepBndLib  # noqa: E402
from OCP.TopExp import TopExp_Explorer  # noqa: E402
from OCP.TopAbs import TopAbs_SOLID  # noqa: E402


def sha(b):
    return hashlib.sha256(b).hexdigest()


out = {"part": part, "parallel_booleans": parallel, "build_s": round(build_s, 1)}
out["shape_identity"] = shape_identity(wrapped)

with tempfile.TemporaryDirectory() as tmp:
    p = os.path.join(tmp, "s.bin")
    BinTools.Write_s(wrapped, p)
    out["bintools_sha256"] = sha(open(p, "rb").read())
    q = os.path.join(tmp, "s.brep")
    BRepTools.Write_s(wrapped, q)
    out["breptools_sha256"] = sha(open(q, "rb").read())

props = GProp_GProps()
BRepGProp.VolumeProperties_s(wrapped, props)
vol = props.Mass()
box = Bnd_Box()
BRepBndLib.AddOptimal_s(wrapped, box, False, False)
bb = box.Get()
out["volume_repr"] = repr(vol)
out["bbox_repr"] = [repr(v) for v in bb]
out["volume_full_sha256"] = sha(repr(vol).encode())
out["bbox_full_sha256"] = sha(json.dumps([repr(v) for v in bb]).encode())
out["volume_round3"] = round(vol, 3)
out["bbox_round3"] = [round(v, 3) for v in bb]
solids = []
ex = TopExp_Explorer(wrapped, TopAbs_SOLID)
while ex.More():
    g = GProp_GProps()
    BRepGProp.VolumeProperties_s(ex.Current(), g)
    solids.append(repr(g.Mass()))
    ex.Next()
out["solid_count"] = len(solids)
out["solid_volumes_sha256"] = sha(json.dumps(sorted(solids)).encode())
print(json.dumps(out))
