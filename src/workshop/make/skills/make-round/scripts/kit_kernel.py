"""The kit tree's press kernel, run in a fresh canonical process (#395).

``kit_tree.py`` never runs this file as a script and never imports it: it
reads its bytes and runs them as ``python -s -P -c <source>`` in a new empty
directory, with a fixed environment, address-space randomisation off, and
one job, so that the job's outcome is a function of the job alone.

Why: OCCT keys its maps of shapes by the address of each shape's
TShape. The order in which BRepOffset and the booleans walk those maps,
and so whether an offset succeeds, fails, or returns a degenerate solid,
follows the process's heap layout. That layout differs between any two
CAD processes: ASLR, the argument and environment strings, the run's paths,
and the random bytes ``import build123d`` consumes (Python's ``random``,
SciPy, and libexpat's hash salts while fontconfig parses /etc/fonts) all
move it. Kyoto's L11-roof-1#1 offset by 0.1 mm gave "Null TopoDS_Shape", a
valid 0 mm3 solid or no smaller solid in different processes on the same
bytes, and its press verdict flipped between PASS and FAIL.

A process that imports OCP alone, reads its input from a file of known size
and starts from the same arguments, environment and addresses repeats the
same allocations, so every shape lands at the same address and every map is
walked in the same order: the same bytes in give the same bytes out. So
this file imports nothing but the standard library and OCP, and every
kernel operation a press shrink depends on runs here: the offset (arc or
sharp join, with ``_smaller``'s checks), the crop of an obstacle to its
sweep, the cut of a Part to a press window, and the boolean shrink.

The job is ``job.json`` in the working directory; the input shape is
``in.brep``. The answer is ``result.json``: ``{"ok": true, "outputs":
[names]}`` with each named BREP beside it, or ``{"ok": false, "reason":
text}``. A crash is reported by the exit status alone.
"""

import json
import math


def _ocp():
    from OCP.OSD import OSD_ThreadPool

    OSD_ThreadPool.DefaultPool_s(1)


def read(path):
    from OCP.BRep import BRep_Builder
    from OCP.BRepTools import BRepTools
    from OCP.TopoDS import TopoDS_Shape

    shape = TopoDS_Shape()
    BRepTools.Read_s(shape, path, BRep_Builder())
    if shape.IsNull():
        raise ValueError("cannot read %s" % path)
    return shape


def write(shape, path):
    from OCP.BRepTools import BRepTools

    BRepTools.Write_s(shape, path)


def solids(shape):
    from OCP.TopAbs import TopAbs_SOLID

    return subshapes(shape, TopAbs_SOLID)


def subshapes(shape, kind):
    """The distinct subshapes of ``kind`` in the order build123d lists them
    (``faces()``, ``edges()``, ``shells()``), each downcast."""

    from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE, TopAbs_SHELL, TopAbs_SOLID
    from OCP.TopExp import TopExp
    from OCP.TopoDS import TopoDS
    from OCP.TopTools import TopTools_IndexedMapOfShape

    cast = {TopAbs_EDGE: TopoDS.Edge_s, TopAbs_FACE: TopoDS.Face_s, TopAbs_SHELL: TopoDS.Shell_s,
            TopAbs_SOLID: TopoDS.Solid_s}[kind]
    found = TopTools_IndexedMapOfShape()
    TopExp.MapShapes_s(shape, kind, found)
    return [cast(found.FindKey(i)) for i in range(1, found.Extent() + 1)]


def volume(shape):
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps

    props = GProp_GProps()
    BRepGProp.VolumeProperties_s(shape, props)
    return props.Mass()


def area(shape):
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps

    props = GProp_GProps()
    BRepGProp.SurfaceProperties_s(shape, props)
    return props.Mass()


def solids_volume(shape):
    return 0.0 if shape is None else float(sum(volume(solid) for solid in solids(shape)))


def valid(shape):
    from OCP.BRepCheck import BRepCheck_Analyzer

    return BRepCheck_Analyzer(shape).IsValid()


def compound(shapes):
    from OCP.BRep import BRep_Builder
    from OCP.TopoDS import TopoDS_Compound

    builder, result = BRep_Builder(), TopoDS_Compound()
    builder.MakeCompound(result)
    for shape in shapes:
        builder.Add(result, shape)
    return result


def bounds(shape):
    """build123d's ``bounding_box()``: the optimal box, mesh removed first."""

    from OCP.Bnd import Bnd_Box
    from OCP.BRepBndLib import BRepBndLib
    from OCP.BRepTools import BRepTools

    BRepTools.Clean_s(shape)
    box = Bnd_Box()
    BRepBndLib.AddOptimal_s(shape, box)
    if box.IsVoid():
        return (0.0, 0.0, 0.0), (0.0, 0.0, 0.0)
    x0, y0, z0, x1, y1, z1 = box.Get()
    return (x0, y0, z0), (x1, y1, z1)


def box_solid(lo, hi):
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
    from OCP.gp import gp_Pnt

    return BRepPrimAPI_MakeBox(gp_Pnt(*lo), gp_Pnt(*hi)).Shape()


def clean(shape):
    """build123d's clean after a boolean: same-domain faces and edges merged."""

    from OCP.ShapeUpgrade import ShapeUpgrade_UnifySameDomain

    upgrader = ShapeUpgrade_UnifySameDomain(shape, True, True, True)
    upgrader.AllowInternalEdges(False)
    try:
        upgrader.Build()
        return upgrader.Shape()
    except Exception:  # noqa: BLE001 - build123d keeps an uncleaned result too
        return shape


def boolean(kind, shape, tool):
    """build123d's ``&`` / ``-``: one boolean, then cleaned. Raises when the
    kernel reports it failed."""

    from OCP.BRepAlgoAPI import BRepAlgoAPI_Common, BRepAlgoAPI_Cut
    from OCP.TopTools import TopTools_ListOfShape

    operation = BRepAlgoAPI_Common() if kind == "common" else BRepAlgoAPI_Cut()
    arguments, tools = TopTools_ListOfShape(), TopTools_ListOfShape()
    arguments.Append(shape)
    tools.Append(tool)
    operation.SetArguments(arguments)
    operation.SetTools(tools)
    operation.Build()
    if not operation.IsDone():
        raise RuntimeError("the kernel's boolean fails")
    return clean(operation.Shape())


def translated(shape, vector):
    from OCP.gp import gp_Trsf, gp_Vec
    from OCP.TopLoc import TopLoc_Location

    move = gp_Trsf()
    move.SetTranslation(gp_Vec(*vector))
    return shape.Moved(TopLoc_Location(move))


# ---------------------------------------------------------------------------
# offset: CadGeometry._offset's kernel half


def smaller(result, whole, inside_mm3, depth=None, skin=None):
    """Whether ``result`` is valid, smaller than ``whole`` and inside it to
    ``inside_mm3``. The kernel's offset can return a valid, smaller solid
    that fills a hole of ``whole`` (#392): its material outside ``whole``
    would be checked as an obstacle it is not.

    With ``depth`` and ``skin``, it must also keep all but ``skin`` times
    ``whole``'s area by ``depth`` (#395): an inward offset by ``depth``
    removes only the points within ``depth`` of the faces, about the area
    by ``depth``, plus beside a concave edge at most its length by
    ``depth`` squared by pi/2. Kyoto's L11-roof-1#1 came back a valid
    0 mm3 solid, and its sweep could not be measured."""

    # Solids only (#395): a closed shell has a volume too, but no sweep can
    # take it ("motion operand contains no solid"), so it shrinks nothing.
    # Nor one holding a solid of no positive volume, such as a -5e-14 mm3
    # sliver beside the real piece (Kyoto S107): the sweep refuses it.
    if not solids(result) or any(not volume(solid) > 0 for solid in solids(result)):
        return False
    size, whole_size = solids_volume(result), volume(whole)
    if not (valid(result) and 0 < size < whole_size):
        return False
    if depth is not None and skin is not None and size < whole_size - skin * area(whole) * depth:
        return False
    try:
        outside = boolean("cut", result, whole)
    except Exception:  # noqa: BLE001 - a shrink the kernel cannot compare is not taken
        return False
    return solids_volume(outside) <= inside_mm3


def offset(shape, job):
    """``shape`` offset inward by ``depth`` with the arc or the sharp
    (intersection) join, each solid as build123d's ``offset`` does it, and
    taken only when ``_smaller``'s checks hold: one valid solid, smaller
    than ``shape`` and inside it to ``inside_mm3``."""

    from OCP.BRepOffsetAPI import BRepOffsetAPI_MakeThickSolid
    from OCP.GeomAbs import GeomAbs_JoinType
    from OCP.ShapeFix import ShapeFix_Shape
    from OCP.TopTools import TopTools_ListOfShape

    depth = float(job["depth"])
    join = GeomAbs_JoinType.GeomAbs_Intersection if job["join"] == "intersection" else GeomAbs_JoinType.GeomAbs_Arc
    made = []
    try:
        for solid in solids(shape):
            builder = BRepOffsetAPI_MakeThickSolid()
            builder.MakeThickSolidByJoin(solid, TopTools_ListOfShape(), -depth, 1e-4, Intersection=True,
                                         RemoveIntEdges=True, Join=join)
            builder.Build()
            result = builder.Shape()
            if result.IsNull():
                raise ValueError("Null TopoDS_Shape object")   # build123d's words for it
            if volume(result) < 0:
                result.Reverse()
            if not valid(result):
                fix = ShapeFix_Shape(result)
                fix.Perform()
                result = fix.Shape()
            if not solids(result):
                raise ValueError("the offset holds no solid")
            made.append(result)
    except Exception as exc:  # noqa: BLE001 - an offset the kernel refuses is a refusal
        return {"ok": False, "refused": True, "reason": str(exc) or type(exc).__name__}
    result = compound(made)
    if not smaller(result, shape, float(job["inside_mm3"]), depth, job.get("skin")):
        return {"ok": False, "refused": False, "reason": "no valid smaller solid"}
    write(result, "out0.brep")
    # What the tree reads is the written shape: one the file does not give
    # back valid and of the same volume is no shrink either.
    back = read("out0.brep")
    if not (valid(back) and abs(solids_volume(back) - solids_volume(result)) <= 1e-9 * max(1.0, solids_volume(result))):
        return {"ok": False, "refused": False, "reason": "no valid smaller solid once written"}
    return {"ok": True, "outputs": ["out0.brep"]}


# ---------------------------------------------------------------------------
# crop: check_motion's crop_to_sweep


def crop(shape, job):
    """check_motion's ``crop_to_sweep`` with its window already grown:
    ``kept`` is ``"whole"``, ``"none"`` or ``"crop"`` (written)."""

    from OCP.TopAbs import TopAbs_FACE

    lo, hi = tuple(job["lo"]), tuple(job["hi"])
    if len(subshapes(shape, TopAbs_FACE)) <= int(job["local_faces"]):
        return {"ok": True, "kept": "whole", "outputs": []}
    own_lo, own_hi = bounds(shape)
    if any(h < l or o > w for l, w, o, h in zip(lo, hi, own_lo, own_hi)):
        return {"ok": True, "kept": "none", "outputs": []}
    if all(l <= o and h <= w for l, w, o, h in zip(lo, hi, own_lo, own_hi)):
        return {"ok": True, "kept": "whole", "outputs": []}
    window = box_solid(lo, hi)
    try:
        local = boolean("common", shape, window)
        outside = boolean("cut", shape, window)
    except Exception:  # noqa: BLE001 - a crop that throws keeps the whole obstacle
        return {"ok": True, "kept": "whole", "outputs": []}
    total = solids_volume(shape)
    if abs(solids_volume(local) + solids_volume(outside) - total) > max(1e-3, 1e-6 * total):
        return {"ok": True, "kept": "whole", "outputs": []}
    if not solids(local):
        return {"ok": True, "kept": "none", "outputs": []}
    if not valid(local):
        return {"ok": True, "kept": "whole", "outputs": []}
    write(local, "out0.brep")
    return {"ok": True, "kept": "crop", "outputs": ["out0.brep"]}


# ---------------------------------------------------------------------------
# cut: a solid cut to a press window


def cut(shape, job):
    """``shape & window``: each piece of positive volume, written in order."""

    try:
        common = boolean("common", shape, box_solid(tuple(job["lo"]), tuple(job["hi"])))
    except Exception as exc:  # noqa: BLE001 - a window the kernel cannot cut is a refusal
        return {"ok": False, "reason": "the kernel cannot cut the Part to it: %s" % (str(exc) or type(exc).__name__)}
    names = []
    for piece in solids(common):
        if volume(piece) <= 0:
            continue
        names.append("out%d.brep" % len(names))
        write(piece, names[-1])
    return {"ok": True, "outputs": names}


# ---------------------------------------------------------------------------
# erode: CadGeometry.eroded and _deep_point_missing


def _plane(face):
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.GeomAbs import GeomAbs_SurfaceType

    return BRepAdaptor_Surface(face).GetType() == GeomAbs_SurfaceType.GeomAbs_Plane


def _normal(face, u=0.5, v=0.5):
    """build123d's ``Face.normal_at(u, v)``: None for a zero normal."""

    from OCP.BRepGProp import BRepGProp_Face
    from OCP.BRepTools import BRepTools
    from OCP.gp import gp_Pnt, gp_Vec

    u0, u1, v0, v1 = BRepTools.UVBounds_s(face)
    point, normal = gp_Pnt(), gp_Vec()
    BRepGProp_Face(face).Normal(u0 + u * (u1 - u0), v0 + v * (v1 - v0), point, normal)
    length = normal.Magnitude()
    if not length > 0:
        return None
    return (normal.X() / length, normal.Y() / length, normal.Z() / length)


def _unit(vector):
    length = math.sqrt(sum(c * c for c in vector))
    return tuple(c / length for c in vector)


def _dot(a, b):
    return sum(x * y for x, y in zip(a, b))


def _flat_face_pairs(faces):
    from OCP.TopAbs import TopAbs_EDGE

    flat = [face for face in faces if _plane(face)]
    edges = [subshapes(face, TopAbs_EDGE) for face in flat]
    found = []
    for i in range(len(flat)):
        for j in range(i + 1, len(flat)):
            if not any(a.IsSame(b) for a in edges[i] for b in edges[j]):
                continue
            a, b = _normal(flat[i]), _normal(flat[j])
            if a is None or b is None:
                continue
            if abs(_dot(a, b)) < 1.0 - 1e-9:
                found.append((a, b))
    return found


def _deep_point_missing(shape, kept, depth, per_axis):
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeVertex
    from OCP.BRepClass3d import BRepClass3d_SolidClassifier
    from OCP.BRepExtrema import BRepExtrema_DistShapeShape
    from OCP.gp import gp_Pnt
    from OCP.TopAbs import TopAbs_IN, TopAbs_SHELL

    lo, hi = bounds(shape)
    skin = subshapes(shape, TopAbs_SHELL)
    for i in range(per_axis):
        for j in range(per_axis):
            for k in range(per_axis):
                point = gp_Pnt(*(a + (b - a) * (n + 0.5) / per_axis for a, b, n in zip(lo, hi, (i, j, k))))
                if BRepClass3d_SolidClassifier(shape, point, 1e-7).State() != TopAbs_IN:
                    continue
                vertex = BRepBuilderAPI_MakeVertex(point).Vertex()
                deep = min(BRepExtrema_DistShapeShape(vertex, shell).Value() for shell in skin)
                if deep <= depth + 1e-3:
                    continue
                if not any(BRepClass3d_SolidClassifier(solid, point, 1e-7).State() == TopAbs_IN
                           for solid in kept):
                    return deep, "(%.3f, %.3f, %.3f)" % (point.X(), point.Y(), point.Z())
    return None


def erode(shape, job):
    """CadGeometry.eroded: ``shape`` shrunk by booleans alone, the common
    of it with copies of itself moved ``depth`` along each face normal (both
    ways; nine per curved face, merged within ``curved``) and along the
    bisector of each two flat faces sharing an edge; refused when a boolean
    fails, a solid is invalid or larger, or a deep sampled point is lost."""

    from OCP.BRepAlgoAPI import BRepAlgoAPI_Common
    from OCP.TopAbs import TopAbs_FACE

    depth, same, curved = float(job["depth"]), float(job["same"]), float(job["curved"])
    directions = []
    try:
        faces = subshapes(shape, TopAbs_FACE)
        faces = sorted(faces, key=lambda face: not _plane(face))
        for face in faces:
            flat = _plane(face)
            samples = ((0.5, 0.5),) if flat else tuple((u, v) for u in (0.1, 0.5, 0.9) for v in (0.1, 0.5, 0.9))
            for u, v in samples:
                normal = _normal(face, u, v)
                if normal is None:
                    continue
                for sign in (1.0, -1.0):
                    direction = tuple(c * sign for c in normal)
                    near = same if flat else curved
                    if all(_dot(direction, other) < near for other in directions):
                        directions.append(direction)
        for first, second in _flat_face_pairs(faces):
            for sign in (1.0, -1.0):
                middle = tuple(a + b for a, b in zip(first, second))
                if math.sqrt(_dot(middle, middle)) <= 1e-6:
                    continue
                direction = _unit(tuple(c * sign for c in middle))
                if all(_dot(direction, other) < same for other in directions):
                    directions.append(direction)
        kept = shape
        for direction in directions:
            common = BRepAlgoAPI_Common(kept, translated(shape, tuple(c * depth for c in direction)))
            if not common.IsDone():
                return {"ok": False, "reason": "the kernel's boolean fails"}
            kept = common.Shape()
        kept = clean(kept)
        found, whole = [], volume(shape)
        for solid in solids(kept):
            size = volume(solid)
            if size > 0:
                if not valid(solid) or size > whole:
                    return {"ok": False, "reason": "the kernel's boolean gives no valid smaller solid"}
                found.append(solid)
    except Exception as exc:  # noqa: BLE001 - a shrink the kernel cannot make is a refusal
        return {"ok": False, "reason": "the kernel's boolean fails: %s" % exc}
    missing = _deep_point_missing(shape, found, depth, int(job["samples"]))
    if missing is not None:
        return {"ok": False, "reason": "its shrink drops a point %.3f mm deep at %s" % missing}
    names = []
    for solid in found:
        names.append("out%d.brep" % len(names))
        write(solid, names[-1])
    return {"ok": True, "outputs": names}


OPERATIONS = {"offset": offset, "crop": crop, "cut": cut, "erode": erode}


def main():
    _ocp()
    with open("job.json", encoding="utf-8") as handle:
        job = json.load(handle)
    result = OPERATIONS[job["op"]](read("in.brep"), job)
    with open("result.json", "w", encoding="utf-8") as handle:
        json.dump(result, handle, sort_keys=True)


if __name__ == "__main__":
    main()
