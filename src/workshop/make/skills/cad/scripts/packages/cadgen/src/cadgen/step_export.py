from __future__ import annotations

import os
from contextlib import nullcontext
from pathlib import Path
from typing import Any

from cadgen._internal.step_scene import LoadedStepScene, load_step_scene_from_xcaf_doc, step_file_hash
from cadgen._internal.step_metadata import TEXT_TO_CAD_GENERATOR, inject_text_to_cad_step_metadata
from cadgen._internal.step_style_order import canonicalize_step_style_block


CANONICAL_STEP_TIMESTAMP = "1970-01-01T00:00:00"


def _collect_assembly_mates(shape: Any) -> list[dict[str, Any]]:
    mates: list[dict[str, Any]] = []
    seen: set[str] = set()

    def visit(node: Any) -> None:
        raw_mates = getattr(node, "assembly_mates", None)
        if isinstance(raw_mates, list):
            for raw_mate in raw_mates:
                if not isinstance(raw_mate, dict):
                    continue
                key = repr(raw_mate)
                if key in seen:
                    continue
                seen.add(key)
                mate = dict(raw_mate)
                mate_id = f"m{len(mates) + 1}"
                source_label = str(
                    mate.get("sourceLabel") or
                    mate.get("name") or
                    mate.get("label") or
                    mate.get("id") or
                    ""
                ).strip()
                mate["id"] = mate_id
                mate["label"] = mate_id
                if source_label and source_label != mate_id:
                    mate["sourceLabel"] = source_label
                mates.append(mate)
        for child in list(getattr(node, "children", []) or []):
            visit(child)

    visit(shape)
    return mates


def _attach_assembly_mates(scene: LoadedStepScene, shape: Any) -> LoadedStepScene:
    assembly_mates = _collect_assembly_mates(shape)
    if assembly_mates:
        scene.assembly_mates = assembly_mates
    return scene


def create_bin_xcaf_doc() -> Any:
    from OCP.BinXCAFDrivers import BinXCAFDrivers
    from build123d.exporters3d import (
        TCollection_ExtendedString,
        TDocStd_Document,
        UNITS_PER_METER,
        Unit,
        XCAFApp_Application,
        XCAFDoc_DocumentTool,
    )

    doc = TDocStd_Document(TCollection_ExtendedString("BinXCAF"))
    application = XCAFApp_Application.GetApplication_s()
    BinXCAFDrivers.DefineFormat_s(application)
    application.NewDocument(TCollection_ExtendedString("BinXCAF"), doc)
    application.InitDocument(doc)
    XCAFDoc_DocumentTool.SetLengthUnit_s(doc, 1 / UNITS_PER_METER[Unit.MM])
    return doc


def quantity_color_rgba_from_color(color: object) -> object | None:
    """Return a Quantity_ColorRGBA with explicit linear RGB semantics.

    build123d.Color exposes its values through Quantity_ColorRGBA.GetRGB().
    Different OCP versions can serialize that wrapped color with different
    implicit color-space assumptions, so normalize through Quantity_TOC_RGB
    before writing XCAF labels.
    """
    if color is None:
        return None

    if isinstance(color, tuple):
        values = tuple(max(0.0, min(1.0, float(component))) for component in color)
        if len(values) == 3:
            rgba = (values[0], values[1], values[2], 1.0)
        elif len(values) >= 4:
            rgba = (values[0], values[1], values[2], values[3])
        else:
            return None
    else:
        wrapped = getattr(color, "wrapped", None)
        if wrapped is None:
            return None
        try:
            rgb = wrapped.GetRGB()
            rgba = (
                max(0.0, min(1.0, float(rgb.Red()))),
                max(0.0, min(1.0, float(rgb.Green()))),
                max(0.0, min(1.0, float(rgb.Blue()))),
                max(0.0, min(1.0, float(wrapped.Alpha()))),
            )
        except Exception:  # noqa: BLE001 - OCP Quantity color reads can raise C++ exceptions; fall back to the wrapped color
            return wrapped

    from OCP.Quantity import Quantity_Color, Quantity_ColorRGBA, Quantity_TOC_RGB

    rgb_color = Quantity_Color(rgba[0], rgba[1], rgba[2], Quantity_TOC_RGB)
    wrapped_rgba = Quantity_ColorRGBA(rgb_color)
    wrapped_rgba.SetAlpha(rgba[3])
    return wrapped_rgba


def _create_bin_xcaf_doc(to_export: Any) -> Any:
    from OCP.TopLoc import TopLoc_Location
    from build123d.exporters3d import (
        Compound,
        Curve,
        Part,
        PreOrderIter,
        Sketch,
        TCollection_ExtendedString,
        TDataStd_Name,
        TopExp_Explorer,
        XCAFDoc_ColorType,
        XCAFDoc_DocumentTool,
        ta,
    )

    doc = create_bin_xcaf_doc()
    shape_tool = XCAFDoc_DocumentTool.ShapeTool_s(doc.Main())
    color_tool = XCAFDoc_DocumentTool.ColorTool_s(doc.Main())
    is_assembly = isinstance(to_export, Compound) and len(to_export.children) > 0
    shape_definitions: dict[int, object] = {}
    definition_names: dict[int, str] = {}

    def set_label_name(label: object, name: str | None) -> None:
        if name and not label.IsNull():
            TDataStd_Name.Set_s(label, TCollection_ExtendedString(str(name)))

    def set_label_color(label: object, color: object | None) -> None:
        if color is None or label.IsNull():
            return
        wrapped = quantity_color_rgba_from_color(color)
        if wrapped is None:
            return
        color_tool.SetColor(
            label,
            wrapped,
            XCAFDoc_ColorType.XCAFDoc_ColorSurf,
        )

    def shape_location(shape: object) -> object:
        wrapped = getattr(shape, "wrapped", None)
        if wrapped is None:
            return TopLoc_Location()
        location = getattr(wrapped, "Location", None)
        if not callable(location):
            return TopLoc_Location()
        try:
            return location()
        except Exception:  # noqa: BLE001 - OCP Location() can raise; degrade to the identity location
            return TopLoc_Location()

    def shape_without_location(shape: object) -> object:
        wrapped = getattr(shape, "wrapped", None)
        if wrapped is None:
            return shape
        located = getattr(wrapped, "Located", None)
        if not callable(located):
            return wrapped
        try:
            return located(TopLoc_Location())
        except Exception:  # noqa: BLE001 - OCP Located() can raise on unusual shapes; keep the unlocated shape
            return wrapped

    def shape_definition_for_tree(shape: object) -> object:
        key = id(shape)
        cached = shape_definitions.get(key)
        if cached is not None:
            return cached

        children = list(getattr(shape, "children", []) or [])
        if children:
            definition_label = shape_tool.NewShape()
            shape_definitions[key] = definition_label
            set_label_name(definition_label, getattr(shape, "label", None))
            set_label_color(definition_label, getattr(shape, "color", None))
            for child in children:
                child_definition = shape_definition_for_tree(child)
                child_component = shape_tool.AddComponent(
                    definition_label,
                    child_definition,
                    shape_location(child),
                )
                set_label_name(child_component, getattr(child, "label", None))
                set_label_color(child_component, getattr(child, "color", None))
            return definition_label

        name = getattr(shape, "label", None) or None
        unlocated = shape_without_location(shape)
        definition_label = shape_tool.AddShape(unlocated, False)
        tag = definition_label.Tag()
        if name and definition_names.get(tag, name) != name:
            # Instances of one solid share its definition, and the STEP
            # writer gives a shared solid one PRODUCT. Naming it after each
            # instance in turn left every instance reading back the last
            # one's name (Workshop ADR 0096 pilot, B13). An instance named
            # differently gets its own copy of the B-rep, and so its own
            # PRODUCT and name; instances named alike still share one.
            from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy

            definition_label = shape_tool.AddShape(BRepBuilderAPI_Copy(unlocated, True, False).Shape(), False)
            tag = definition_label.Tag()
        if name:
            definition_names[tag] = name
        shape_definitions[key] = definition_label
        set_label_name(definition_label, name)
        set_label_color(definition_label, getattr(shape, "color", None))
        return definition_label

    if is_assembly:
        shape_definition_for_tree(to_export)
        shape_tool.UpdateAssemblies()
        return doc

    shape_tool.AddShape(to_export.wrapped, is_assembly)

    for node in PreOrderIter(to_export):
        if not node.label and node.color is None:
            continue

        node_label = shape_tool.FindShape(node.wrapped, findInstance=False)
        sub_node_labels = []
        if node.color is not None and isinstance(node, Compound) and not node.children:
            sub_nodes = []
            if isinstance(node, Part):
                explorer = TopExp_Explorer(node.wrapped, ta.TopAbs_SOLID)
            elif isinstance(node, Sketch):
                explorer = TopExp_Explorer(node.wrapped, ta.TopAbs_FACE)
            elif isinstance(node, Curve):
                explorer = TopExp_Explorer(node.wrapped, ta.TopAbs_EDGE)
            else:
                # A bare `Compound` leaf (a boolean/chamfer chain that came
                # back as plain Compound rather than Part/Sketch/Curve) still
                # holds valid colored geometry. Warning and skipping here
                # silently exported it uncolored — the per-component doc path
                # ships each leaf alone, so the model rendered washed-out.
                # Color whatever the compound actually contains, most solid
                # content first.
                explorer = TopExp_Explorer(node.wrapped, ta.TopAbs_SOLID)
                if not explorer.More():
                    explorer = TopExp_Explorer(node.wrapped, ta.TopAbs_FACE)
                if not explorer.More():
                    explorer = TopExp_Explorer(node.wrapped, ta.TopAbs_EDGE)

            while explorer.More():
                sub_nodes.append(explorer.Current())
                explorer.Next()

            sub_node_labels = [
                shape_tool.FindShape(sub_node, findInstance=False)
                for sub_node in sub_nodes
            ]
        set_label_name(node_label, node.label)

        if node.color is not None:
            for label in [node_label] + sub_node_labels:
                set_label_color(label, node.color)

    shape_tool.UpdateAssemblies()
    return doc


def _all_faces_planar(doc: Any) -> bool:
    """True when every face in the document lies on a plane.

    That is the shape a converted mesh arrives as: tens of thousands of planar
    facets. A pcurve on a plane is an exact projection any reader recomputes,
    and writing two of them per edge more than doubles such a file for nothing.
    Anything with a curved face keeps its pcurves.
    """
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.GeomAbs import GeomAbs_Plane
    from OCP.TDF import TDF_LabelSequence
    from OCP.TopAbs import TopAbs_FACE
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopoDS import TopoDS
    from OCP.XCAFDoc import XCAFDoc_DocumentTool, XCAFDoc_ShapeTool

    shape_tool = XCAFDoc_DocumentTool.ShapeTool_s(doc.Main())
    labels = TDF_LabelSequence()
    shape_tool.GetFreeShapes(labels)
    faces = 0
    for index in range(1, labels.Length() + 1):
        explorer = TopExp_Explorer(XCAFDoc_ShapeTool.GetShape_s(labels.Value(index)), TopAbs_FACE)
        while explorer.More():
            if BRepAdaptor_Surface(TopoDS.Face_s(explorer.Current())).GetType() != GeomAbs_Plane:
                return False
            faces += 1
            explorer.Next()
    return faces > 0


def write_xcaf_doc_step_file(
    doc: Any,
    output_path: Path,
    *,
    label: str | None = None,
    originating_system: str = "build123d",
    text_to_cad_entry_kind: str | None = None,
    source_path: str | None = None,
    source_hash: str | None = None,
    logger: object | None = None,
    pcurves: bool | None = None,
) -> str:
    """Write ``doc`` as text STEP to ``output_path`` and return its hash.

    ``pcurves`` chooses whether each edge also carries its 2D copy on every
    face it bounds: None keeps them unless every face is planar, True always
    writes them, False never does. Workshop (2026-11-30): only a kit's two
    whole-kit STEPs ask for False, and only keep that write when it reads
    back to the same boundaries and bodies; a reader rebuilds a dropped
    pcurve, and on a sphere bounded by a B-spline edge the rebuilt one can
    sit 0.1 mm off it.
    """
    from build123d.exporters3d import (
        APIHeaderSection_MakeHeader,
        IFSelect_ReturnStatus,
        IGESControl_Controller,
        Interface_Static,
        Message,
        Message_Gravity,
        PrecisionMode,
        STEPCAFControl_Controller,
        STEPCAFControl_Writer,
        STEPControl_Controller,
        STEPControl_StepModelType,
        TCollection_HAsciiString,
        XSControl_WorkSession,
    )

    output_path = output_path.expanduser().resolve()
    output_path.parent.mkdir(parents=True, exist_ok=True)

    messenger = Message.DefaultMessenger_s()
    for printer in messenger.Printers():
        printer.SetTraceLevel(Message_Gravity(Message_Gravity.Message_Fail))

    session = XSControl_WorkSession()
    writer = STEPCAFControl_Writer(session, False)
    writer.SetColorMode(True)
    writer.SetLayerMode(True)
    writer.SetNameMode(True)

    STEPCAFControl_Controller.Init_s()
    STEPControl_Controller.Init_s()
    IGESControl_Controller.Init_s()
    if pcurves is None:
        pcurves = not _all_faces_planar(doc)
    Interface_Static.SetIVal_s("write.surfacecurve.mode", 1 if pcurves else 0)
    Interface_Static.SetIVal_s("write.precision.mode", PrecisionMode.AVERAGE.value)
    with (logger.timed(f"transfer XCAF to STEP model {output_path.name}") if logger is not None else nullcontext()):
        writer.Transfer(doc, STEPControl_StepModelType.STEPControl_AsIs)

    # Transfer creates the model header. Configure and apply a fresh header
    # afterwards: setters on a pre-transfer APIHeaderSection_MakeHeader are
    # discarded when Open CASCADE replaces that header during Transfer().
    # A canonical timestamp keeps equivalent fresh exports byte-for-byte
    # reproducible instead of encoding wall-clock time in FILE_NAME.
    model = writer.Writer().Model()
    header = APIHeaderSection_MakeHeader(model)
    if label:
        header.SetName(TCollection_HAsciiString(label))
    header.SetOriginatingSystem(
        TCollection_HAsciiString(TEXT_TO_CAD_GENERATOR if text_to_cad_entry_kind else originating_system)
    )
    header.SetTimeStamp(TCollection_HAsciiString(CANONICAL_STEP_TIMESTAMP))
    header.Apply(model)

    with (logger.timed(f"write STEP file {output_path.name}") if logger is not None else nullcontext()):
        if writer.Write(os.fspath(output_path)) != IFSelect_ReturnStatus.IFSelect_RetDone:
            raise RuntimeError(f"Failed to write STEP file: {output_path}")
    if not output_path.exists() or output_path.stat().st_size <= 0:
        raise RuntimeError(f"STEP export did not create {output_path}")
    # Open CASCADE numbers the colour block in shape-address order, so an
    # unchanged multi-colour model wrote different bytes on every build.
    with (logger.timed(f"canonical colour order {output_path.name}") if logger is not None else nullcontext()):
        canonicalize_step_style_block(output_path)
    if text_to_cad_entry_kind:
        with (logger.timed(f"inject STEP metadata {output_path.name}") if logger is not None else nullcontext()):
            inject_text_to_cad_step_metadata(
                output_path,
                entry_kind=text_to_cad_entry_kind,
                source_path=source_path,
                source_hash=source_hash,
            )
    return step_file_hash(output_path)


def build_build123d_step_scene(
    to_export: Any,
    output_path: Path,
    *,
    source_kind: str = "step",
    source_hash: str | None = None,
) -> LoadedStepScene:
    doc = _create_bin_xcaf_doc(to_export)
    scene = load_step_scene_from_xcaf_doc(
        output_path,
        doc,
        source_kind=source_kind,
        source_hash=source_hash,
    )
    return _attach_assembly_mates(scene, to_export)


def export_build123d_step_file(
    to_export: Any,
    output_path: Path,
    *,
    text_to_cad_entry_kind: str | None = None,
    source_path: str | None = None,
    source_hash: str | None = None,
    logger: object | None = None,
    pcurves: bool | None = None,
) -> str:
    """Write a build123d shape to a text STEP file (no scene), returning its hash.

    Used by ``scripts/gen --write``: the build already holds the in-memory scene/compound,
    so the STEP write only needs to serialize the shape, not rebuild a scene."""
    doc = _create_bin_xcaf_doc(to_export)
    return write_xcaf_doc_step_file(
        doc,
        output_path,
        label=getattr(to_export, "label", None),
        text_to_cad_entry_kind=text_to_cad_entry_kind,
        source_path=source_path,
        source_hash=source_hash,
        logger=logger,
        pcurves=pcurves,
    )
