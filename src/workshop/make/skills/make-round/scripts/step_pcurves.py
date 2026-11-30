#!/usr/bin/env python3
"""Whether a kit STEP written without pcurves reads back as the one with them.

    step_pcurves.py judge <with-pcurves.step> <without-pcurves.step>

A pcurve is an edge's 2D copy on each face it bounds. Open CASCADE writes
one per edge and face, each with its own representation context, and they
were 61% of Kyoto kit's whole-kit STEP (2026-11-30): 201.7 MB with them,
78.8 MB without, and its print STEP 270.9 MB, past Factory's 256 MiB per
file, against 106.2 MB. A reader rebuilds a missing pcurve by projecting
the 3D edge onto the face. On planes, cylinders, cones and B-spline
surfaces that rebuild lands within 0.04 µm of the edge; on a sphere bounded
by a B-spline edge it can land 0.13 mm off (the beaver coaster Proof),
which moves the face's area and flipped a wall-thickness verdict. So
``kit_print.py`` keeps a write without pcurves only when :func:`judge`
finds, reading both files back the way the host does:

- the same leaf bodies, by name and in order, each with the same face
  count, and each body's volume and area within the host's printed-scene
  tolerance (1e-5 relative, 1e-6 absolute; ``workshop.release.printed_primary``);
- every face boundary of the file without pcurves within 1 µm of its 3D
  edge, measured at 21 points along each rebuilt pcurve.

Otherwise it keeps the write with pcurves. This file must not import
``workshop``: it runs in a toy's project with only the CAD skill beside it.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

BOUNDARY_LIMIT_MM = 1e-3
RELATIVE_TOLERANCE = 1e-5
ABSOLUTE_TOLERANCE = 1e-6
SAMPLES = 21


def _ocp():
    from OCP.BRep import BRep_Tool
    from OCP.BRepAdaptor import BRepAdaptor_Curve2d, BRepAdaptor_Surface
    from OCP.BRepGProp import BRepGProp
    from OCP.GeomAPI import GeomAPI_ProjectPointOnCurve
    from OCP.GProp import GProp_GProps
    from OCP.IFSelect import IFSelect_RetDone
    from OCP.STEPCAFControl import STEPCAFControl_Reader
    from OCP.TCollection import TCollection_ExtendedString
    from OCP.TDataStd import TDataStd_Name
    from OCP.TDF import TDF_Label, TDF_LabelSequence
    from OCP.TDocStd import TDocStd_Document
    from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopLoc import TopLoc_Location
    from OCP.TopoDS import TopoDS
    from OCP.XCAFDoc import XCAFDoc_DocumentTool, XCAFDoc_ShapeTool

    return locals()


def _read(path: Path):
    x = _ocp()
    document = x["TDocStd_Document"](x["TCollection_ExtendedString"]("XmlXCAF"))
    reader = x["STEPCAFControl_Reader"]()
    reader.SetNameMode(True)
    reader.SetColorMode(True)
    reader.SetLayerMode(True)
    if reader.ReadFile(str(path)) != x["IFSelect_RetDone"] or not reader.Transfer(document):
        raise ValueError("%s cannot be read as STEP" % path.name)
    return document


def _name(label):
    x = _ocp()
    attribute = x["TDataStd_Name"]()
    if label.FindAttribute(x["TDataStd_Name"].GetID_s(), attribute):
        return attribute.Get().ToExtString() or None
    return None


def _leaf_shapes(document) -> list:
    """``(name, shape)`` for every leaf, in file order, placed as the file
    places it: the host's printed-scene walk."""

    x = _ocp()
    shape_tool = x["XCAFDoc_ShapeTool"]
    tool = x["XCAFDoc_DocumentTool"].ShapeTool_s(document.Main())
    found = []

    def visit(label):
        referred = label
        if shape_tool.IsReference_s(label):
            referred = x["TDF_Label"]()
            shape_tool.GetReferredShape_s(label, referred)
        if shape_tool.IsAssembly_s(referred):
            components = x["TDF_LabelSequence"]()
            shape_tool.GetComponents_s(referred, components, False)
            for index in range(1, components.Length() + 1):
                visit(components.Value(index))
            return
        found.append((_name(referred) or _name(label) or "(unnamed)", shape_tool.GetShape_s(label)))

    free = x["TDF_LabelSequence"]()
    tool.GetFreeShapes(free)
    for index in range(1, free.Length() + 1):
        visit(free.Value(index))
    return found


def _faces(shape) -> list:
    x = _ocp()
    found = []
    explorer = x["TopExp_Explorer"](shape, x["TopAbs_FACE"])
    while explorer.More():
        found.append(x["TopoDS"].Face_s(explorer.Current()))
        explorer.Next()
    return found


def _body(name, shape) -> tuple:
    x = _ocp()
    volume = x["GProp_GProps"]()
    x["BRepGProp"].VolumeProperties_s(shape, volume)
    area = x["GProp_GProps"]()
    x["BRepGProp"].SurfaceProperties_s(shape, area)
    return name, len(_faces(shape)), abs(volume.Mass()), area.Mass()


def bodies(path: Path) -> list:
    """``(name, faces, volume, area)`` for every leaf body of ``path``."""

    document = _read(path)
    return [_body(name, shape) for name, shape in _leaf_shapes(document)]


def boundary_gap(shape) -> float:
    """The largest distance, in mm, from a face's pcurve (on its surface) to
    the 3D edge it stands for, over every face and non-degenerate edge."""

    x = _ocp()
    worst = 0.0
    for face in _faces(shape):
        surface = x["BRepAdaptor_Surface"](face)
        explorer = x["TopExp_Explorer"](face, x["TopAbs_EDGE"])
        while explorer.More():
            edge = x["TopoDS"].Edge_s(explorer.Current())
            explorer.Next()
            if x["BRep_Tool"].Degenerated_s(edge):
                continue
            location = x["TopLoc_Location"]()
            curve = x["BRep_Tool"].Curve_s(edge, location, 0.0, 0.0)
            if curve is None:
                continue
            inverse = location.Transformation().Inverted()
            on_face = x["BRepAdaptor_Curve2d"](edge, face)
            first, last = on_face.FirstParameter(), on_face.LastParameter()
            for step in range(SAMPLES):
                uv = on_face.Value(first + (last - first) * step / (SAMPLES - 1))
                point = surface.Value(uv.X(), uv.Y()).Transformed(inverse)
                projected = x["GeomAPI_ProjectPointOnCurve"](point, curve)
                if projected.NbPoints():
                    gap = projected.LowerDistance()
                else:  # beyond the curve's ends: its nearer end
                    gap = min(point.Distance(curve.Value(curve.FirstParameter())),
                              point.Distance(curve.Value(curve.LastParameter())))
                worst = max(worst, gap)
    return worst


def _close(a: float, b: float) -> bool:
    return abs(a - b) <= max(ABSOLUTE_TOLERANCE, RELATIVE_TOLERANCE * max(abs(a), abs(b)))


def judge(reference: Path, candidate: Path) -> dict:
    """``{"ok", "max_boundary_mm", "bodies", "refused"}``: whether
    ``candidate`` (written without pcurves) reads back as ``reference``
    (the same scene written with them)."""

    expected = bodies(reference)
    document = _read(candidate)
    leaves = _leaf_shapes(document)
    found = [_body(name, shape) for name, shape in leaves]
    gap = max((boundary_gap(shape) for _name, shape in leaves), default=0.0)
    refused = None
    if [b[0] for b in found] != [b[0] for b in expected]:
        refused = "its leaf bodies are not the same bodies in the same order"
    else:
        for (name, faces, volume, area), (_n, want_faces, want_volume, want_area) in zip(found, expected):
            if faces != want_faces:
                refused = "body %s has %d faces, not %d" % (name, faces, want_faces)
                break
            if not (_close(volume, want_volume) and _close(area, want_area)):
                refused = ("body %s reads back with volume %.6g and area %.6g, not %.6g and %.6g"
                           % (name, volume, area, want_volume, want_area))
                break
    if refused is None and gap > BOUNDARY_LIMIT_MM:
        refused = ("a face boundary reads back %.3g mm from its edge, over the %.3g mm limit"
                   % (gap, BOUNDARY_LIMIT_MM))
    return {"ok": refused is None, "max_boundary_mm": float("%.3g" % gap), "bodies": len(found),
            "refused": refused}


def main(argv=None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) != 3 or args[0] != "judge":
        print("usage: step_pcurves.py judge <with-pcurves.step> <without-pcurves.step>", file=sys.stderr)
        return 2
    verdict = judge(Path(args[1]), Path(args[2]))
    print(json.dumps(verdict, sort_keys=True))
    return 0 if verdict["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
