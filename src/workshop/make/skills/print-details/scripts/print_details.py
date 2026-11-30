#!/usr/bin/env python3
"""Printable decorative detail: rivets, bosses, low domes, bands, rims, pipe
ribs, inset panels, lancet windows, grille slits and teardrop bores -- and the
blunt free edge every point, chisel, keel or rib end needs.

A Component Worker adds requested surface detail with these instead of
modelling it by hand. Every feature

- refuses a size below the wiki's limit for the run's nozzle, naming the limit
  and the page it comes from (`limits()` lists them all);
- grows a root into the host, so it never stands on a feather edge where the
  host curves away under it;
- gives every face that would look down a 52 deg slope in the declared print
  direction: a cone of material under a rivet or boss on a wall, a drafted
  flank on the low side of a band or rib, a sloped roof over a recess, a
  pointed top on a window (the overhangs page's 52 deg rule, 7 deg inside the
  45 deg gate), and checks every new face of its own tessellation for it;
- ends in a step or a chamfer whose flat stays at least one minimum wall wide;
- returns one valid solid, or raises `PrintLimitError` naming a value that
  would pass at that spot (its `passing`);
- tags what it made in `PRINT_DETAIL_TAGS`, so a print gate that fails a
  region on or beside it names the feature and the line that made it.

Inside a build (`gen` and the print gates set `WORKSHOP_PRINT_DETAILS_BUILD`
while `gen_step()` runs) a refused feature returns its host unchanged and its
Detail Refusal is recorded in `DETAIL_REFUSALS`, so the rest of the build
still runs. The build then fails once, with `DetailRefusals` listing every
refusal: its feature, call site, reason and passing value (issue #86). A
detail is never left out silently; outside a build every refusal raises at
once.

A part entry uses it after the Workshop Manager has copied it into the CAD
project (`print_details.py --install <cad-project>` writes
`features/print_details.py`, so the sealed project stays self-contained):

    from build123d import Axis
    from features import print_details
    pd = print_details.Details(nozzle=0.4)        # up=(0, 0, 1): the print stance
    body = pd.rivets(body, pd.around(Axis.Z, 12.0, 8, z=6.0), d=2.4, h=0.8)
    body = pd.band(body, pd.ring(Axis((0, 0, 4), (0, 0, 1)), 12.0), width=2.0, height=1.0)
    body = pd.window(body, (0, -12, 8), width=4, height=10, depth=1.6)

A point is on the host's surface; the outward normal there is read from the
nearest face. `up` is the direction the print grows in the generator's own
coordinates: +Z for an entry already in its print stance.

    python print_details.py --limits [--nozzle 0.4]
    python print_details.py --install <cad-project>
    python print_details.py --self-check [--nozzle 0.4] [--overhang-angle 45]

The self-check builds every feature at its minimum and default sizes, on a
top face and on a side wall, and runs the cad skill's own `check_thickness`
and `check_overhang` on each. It exits non-zero on any failure.
"""

from __future__ import annotations

import functools
import json
import math
import os
from dataclasses import dataclass

__all__ = ["Details", "DetailRefusals", "PrintLimitError", "Ring", "Segment", "limits",
           "PRINT_DETAIL_TAGS", "DETAIL_REFUSALS"]

# Every feature this library made in this process, oldest first: `kind`,
# `name` (`rivet-2`), `site` (`part_x.step.py:42`, the line that asked for it)
# and `shape` (what it added, cut, or the land it left, in the generator's
# coordinates). `check_thickness` and `check_overhang` read it after building
# the entry and name the feature nearest each failing region (issue #82).
PRINT_DETAIL_TAGS: list = []

# Every Detail Refusal of the build in progress (issue #86): `feature`,
# `site`, `reason` and `passes`, the value that would pass at that spot. The
# build boundary reads it after `gen_step()` and raises `refusal_error()`.
DETAIL_REFUSALS: list = []
BUILD_ENV = "WORKSHOP_PRINT_DETAILS_BUILD"
# The marker a refusal line carries in the build's error, for make_round.
REFUSAL_LINE = "detail-refusal "

WIKI = ".agents/skills/wiki/pages/"
WALL_PAGE = "printing/wall-thickness-and-hollowing.md"
FEATURE_PAGE = "printing/fdm-minimum-feature-sizes.md"
OVERHANG_PAGE = "printing/overhangs-and-print-orientation.md"

# A face designed at the gate's limit fails it: tessellated, its facets land
# just past the angle (overhangs page, "Do not design at the limit": a 52 deg
# rise passes at any tolerance). Design 7 deg inside. The check reads the
# gates' own tessellation, whose facets on a small round stray a few degrees
# past the design angle, so it holds them to 1 deg inside the gate.
_DESIGN_MARGIN = 7.0
_VERIFY_MARGIN = 1.0
# A host face that looks further down than this already hangs over the bed.
_MIN_ELEVATION = -10.0
_CHAMFER_ANGLE = 60.0          # a chamfer's generatrix from the feature axis
_TESSELLATION = (0.02, 0.2)    # the print gates' own deviation (printlib)
# check_overhang lets a down-facing region under 1 mm2 pass as a trace; a
# sliver facet where two faces are trimmed is one. Allow a quarter of that.
_TRACE_AREA = 0.25             # mm2
_ROOT = 0.15                   # how far a raised root reaches below contact
_LIFT = 0.3                    # how far a cut starts outside the surface

# Print Pieces (ADR 0091). The Workshop Manager installs the sealed contract's
# print section and art under <cad-project>/print/ (`--install-print`); the
# calls below read each piece's sizes from there, so a part cannot receive a
# piece at any size but the contract's.
PRINT_DIR = "print"
PRINT_PIECES_FILE = "pieces.json"
PRINT_ART_DIR = "art"
RECESS_DEPTH = 0.6             # mm; above min_cut_depth, so the floor prints
PRINT_CLEARANCE = 0.2          # mm a recess or slot is longer than its piece
SLOT_CLEARANCE = 0.3           # mm a card slot is wider than the card
# A kit panel's tab in its slot (owner decision Q35, 2026-10-26): press-fit and
# glue-free, one printer parameter shared by every toy, never set per contract.
# Per side: 0.05, the owner's fixed fit (2026-11-13), slot = tab + 0.1 mm
# total. Still an ESTIMATE until a printed fit coupon (tab/slot pairs at
# stepped clearances) proves it in the pilot.
TAB_SLOT_CLEARANCE = 0.05
TAB_SLOT_CLEARANCE_IS_ESTIMATE = True
STAND_TAB = 5.0                # mm of tab under a standing card (print_sheets.py)
WRAP_OVERLAP = 5.0             # mm of glue overlap on a band (print_sheets.py)
SLOT_DEPTH = STAND_TAB + 0.5
PRINT_SIZE_TOLERANCE = 0.5     # mm a block, ball or face may differ from the contract
# The tag a print call records names its piece and the digest of the piece's
# contract entry: `<kind>:<piece>:<digest>`, read back by check_print_pieces.
PRINT_TAG_KINDS = ("print-recess", "print-slot", "print-block", "print-sphere", "print-fold")


class PrintLimitError(ValueError):
    """A detail that cannot print at this nozzle, or cannot print here.

    `passing` names what would pass at that spot: a size (`d <= 1.90 mm`), a
    spacing, or the kind of spot.
    """

    def __init__(self, message: str, passing: str | None = None):
        super().__init__(message)
        self.passing = passing


class DetailRefusals(PrintLimitError):
    """Every Detail Refusal of one build, raised once when it ends.

    `refusals` holds each one's `feature`, `site`, `reason` and `passes`;
    `after` is the error that stopped the build early, if one did.
    """

    def __init__(self, refusals: list, after: BaseException | None = None):
        self.refusals = [dict(item) for item in refusals]
        self.after = after
        count = len(self.refusals)
        lines = [f"{count} Detail Refusal{'s' if count != 1 else ''} in this build; each detail was "
                 f"left out of this build, which fails until every one passes:"]
        lines += [REFUSAL_LINE + json.dumps(item, sort_keys=True) for item in self.refusals]
        if after is not None:
            lines.append(f"then the build stopped: {type(after).__name__}: {after} (it may stand "
                         f"on a detail refused above)")
        super().__init__("\n".join(lines))


def building() -> bool:
    """True while a build boundary collects Detail Refusals."""
    return os.environ.get(BUILD_ENV) == "1"


def refusal_error(after: BaseException | None = None) -> DetailRefusals | None:
    """The build's `DetailRefusals`, emptying the registry; None if there
    were none. The build boundary raises it."""
    if not DETAIL_REFUSALS:
        return None
    error = DetailRefusals(DETAIL_REFUSALS, after)
    DETAIL_REFUSALS.clear()
    return error


def _collecting(method):
    """Inside a build, record a feature's refusal and return its host
    unchanged, so the build goes on to the next detail; outside one, raise."""
    @functools.wraps(method)
    def call(self, *args, **kwargs):
        outer = not self._depth
        self._depth += 1
        try:
            return method(self, *args, **kwargs)
        except PrintLimitError as error:
            if not outer or not building():
                raise
            # the solid the feature was made on: `host`, or `rib` for rib_end
            host = args[0] if args else kwargs.get("host", kwargs.get("rib"))
            DETAIL_REFUSALS.append({
                "feature": method.__name__.replace("_", " "), "site": _call_site(),
                "reason": str(error), "passes": error.passing or "no size: another spot"})
            return host
        finally:
            self._depth -= 1
    return call


def _up(value: float) -> float:
    """Rounded up to 0.01 mm: a minimum that still passes when printed."""
    return math.ceil(value * 100 - 1e-6) / 100


def _down(value: float) -> float:
    """Rounded down to 0.01 mm: a maximum that still passes."""
    return math.floor(value * 100 + 1e-6) / 100


def _call_site() -> str:
    """`file.py:line` of the first caller outside this library."""
    import os
    import sys
    here = os.path.normcase(os.path.abspath(__file__))
    frame = sys._getframe(1)
    while frame is not None and os.path.normcase(os.path.abspath(frame.f_code.co_filename)) == here:
        frame = frame.f_back
    if frame is None:
        return "unknown"
    return f"{os.path.basename(frame.f_code.co_filename)}:{frame.f_lineno}"


def _tag(kind: str, shapes, name: str | None = None) -> None:
    """Record one feature for the print gates; see PRINT_DETAIL_TAGS."""
    b = _b3d()
    shapes = [shape for shape in shapes if shape is not None]
    if not shapes:
        return
    shape = shapes[0] if len(shapes) == 1 else b.Compound(children=shapes)
    number = 1 + sum(1 for tag in PRINT_DETAIL_TAGS if tag["kind"] == kind)
    PRINT_DETAIL_TAGS.append({"kind": kind, "name": name or f"{kind}-{number}", "site": _call_site(),
                              "shape": shape})


def piece_digest(spec: dict) -> str:
    """The first 12 hex digits of a piece's canonical contract entry."""
    import hashlib
    return hashlib.sha256(json.dumps(spec, sort_keys=True, separators=(",", ":")).encode()).hexdigest()[:12]


def print_pieces(project=None) -> dict:
    """The installed print section, ``{"title", "print": {...}}``: from
    `project`, else from the CAD project this copy of the library sits in."""
    from pathlib import Path
    root = Path(project) if project is not None else Path(__file__).resolve().parents[1]
    path = root / PRINT_DIR / PRINT_PIECES_FILE
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        data["print"]["pieces"]
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise PrintLimitError(
            f"no Print Pieces are installed at {path} ({exc})",
            "the Workshop Manager installs them: print_details.py --install-print") from exc
    return data


def _piece(piece: str, ways: tuple) -> tuple:
    """The contract entry of Print Piece `piece` and its stock, refusing a
    piece this call cannot place."""
    section = print_pieces()["print"]
    spec = next((item for item in section["pieces"] if item.get("id") == piece), None)
    if spec is None:
        raise PrintLimitError(f"print piece {piece!r} is not in the Design Contract's print section",
                              "a piece id from print/pieces.json")
    if spec["way"] not in ways:
        raise PrintLimitError(f"print piece {piece!r} is a {spec['way']} piece; this call places "
                              f"{' or '.join(ways)} pieces", f"pd.{_PRINT_CALLS[spec['way']]}(...)")
    return spec, section["stocks"][spec["stock"]]


# A decal is where a piece's art shows on the finished part, for the review
# renders (ADR 0091 decision 8). Each is tagged `print-decal`, its frame in
# the tag's name so it survives a round's kept B-rep: `print-decal:<piece>:
# <mode>:<s0,s1,t0,t1>:<origin>:<u>:<v>`, the art from s0..s1 across and
# t0..t1 up drawn on the parallelogram origin + a*u + b*v (`quad`, `oval`,
# or `card`; every one is drawn from both sides, a `card`'s art unmirrored), or `print-decal:<piece>:sphere:<gores>:
# <centre>:<pole>:<x>` for a gore strip round a ball (pole's length is the
# radius; x points at the first gore's west edge).
DECAL_KIND = "print-decal"
DECAL_MODES = ("quad", "oval", "card", "sphere")


def _numbers(values) -> str:
    return ",".join("%.4f" % float(v) for v in values)


def _decal(piece: str, mode: str, head, *vectors) -> None:
    """Tag one decal; see DECAL_KIND."""
    b = _b3d()
    fields = [DECAL_KIND, piece, mode, _numbers(head) if mode != "sphere" else str(int(head))]
    fields += [_numbers(tuple(vector)) for vector in vectors]
    if mode == "sphere":
        centre, pole = _vec(vectors[0]), _vec(vectors[1])
        shape = b.Pos(*tuple(centre)) * b.Sphere(max(pole.length, 1e-3))
    else:
        origin, u, v = (_vec(vector) for vector in vectors)
        shape = b.Face(b.Wire.make_polygon([origin, origin + u, origin + u + v, origin + v], close=True))
    _tag(DECAL_KIND, [shape], ":".join(fields))


def read_decal(name: str) -> dict | None:
    """The decal a `print-decal` tag's name encodes, as plain numbers, or None."""
    parts = str(name).split(":")
    try:
        if len(parts) != 7 or parts[0] != DECAL_KIND or parts[2] not in DECAL_MODES:
            return None
        vectors = [tuple(float(v) for v in part.split(",")) for part in parts[4:]]
        if any(len(vector) != 3 for vector in vectors):
            return None
        if parts[2] == "sphere":
            return {"piece": parts[1], "mode": "sphere", "gores": int(parts[3]),
                    "centre": vectors[0], "pole": vectors[1], "x": vectors[2]}
        crop = tuple(float(v) for v in parts[3].split(","))
        if len(crop) != 4:
            return None
        return {"piece": parts[1], "mode": parts[2], "crop": crop,
                "origin": vectors[0], "u": vectors[1], "v": vectors[2]}
    except ValueError:
        return None


def move_decal(decal: dict, location) -> dict:
    """``decal`` moved by a build123d Location, as a part's Display Pose moves
    the part it is on."""
    b = _b3d()
    point = lambda p: tuple((location * b.Location(tuple(float(c) for c in p))).position)
    origin = point((0, 0, 0))
    direction = lambda d: tuple(a - o for a, o in zip(point(d), origin))
    if decal["mode"] == "sphere":
        return {**decal, "centre": point(decal["centre"]), "pole": direction(decal["pole"]),
                "x": direction(decal["x"])}
    return {**decal, "origin": point(decal["origin"]), "u": direction(decal["u"]), "v": direction(decal["v"])}


_PRINT_CALLS = {"flat": "print_recess", "sticker": "print_recess", "stand": "print_slot",
                "wrap": "print_block", "sphere": "print_sphere", "fold": "print_fold"}


def _line(nozzle: float) -> float:
    if not nozzle > 0:
        raise ValueError(f"nozzle must be positive, got {nozzle}")
    return float(nozzle)


def limits(nozzle: float = 0.4, overhang_angle: float = 45.0) -> dict:
    """Every limit the features enforce: name -> (value, unit, wiki page, why)."""
    line = _line(nozzle)
    return {
        "min_wall": (2 * line, "mm", WALL_PAGE,
                     "two extruded lines; a flat, crest or web narrower than this is dropped"),
        "min_feature": (max(2.0, 4 * line), "mm", FEATURE_PAGE,
                        "a rivet, boss or dome across: 2 mm (3D Hubs), 4 line widths (Hydra Research)"),
        "min_relief_width": (2.25 * line, "mm", FEATURE_PAGE,
                             "a raised band, rim or rib across: > 0.9 mm at 0.4 mm lines (Hydra Research)"),
        "min_relief_height": (0.5, "mm", FEATURE_PAGE,
                              "raised detail out of the surface: 0.5 mm (Forge Labs)"),
        "min_cut_width": (1.25 * line, "mm", FEATURE_PAGE,
                          "an engraved groove, slit or gap: > 0.5 mm at 0.4 mm lines (Hydra Research, Forge Labs)"),
        "min_cut_depth": (0.5, "mm", FEATURE_PAGE,
                          "an engraved or inset cut: >= 0.5 mm deep (HLH Rapid)"),
        "min_web": (4 * line, "mm", WALL_PAGE,
                    "material between two cut copies: twice the minimum wall, the gate reads low by a step"),
        "overhang_angle": (float(overhang_angle), "deg", OVERHANG_PAGE,
                           "no face may look down more than this from vertical"),
        "design_overhang": (overhang_angle - _DESIGN_MARGIN, "deg", OVERHANG_PAGE,
                            "the most any face is designed to look down: a 52 deg rise"),
    }


def _refuse(feature: str, what: str, value: float, name: str, table: dict,
            passing: str | None = None) -> None:
    """Refuse a value below a limit; `passing` defaults to the limit itself."""
    limit, unit, page, why = table[name]
    raise PrintLimitError(
        f"{feature}: {what} {value:.2f} {unit} is below the {name.replace('_', ' ')} "
        f"of {limit:.2f} {unit} ({why}; {WIKI}{page})",
        passing or f"{what} >= {_up(limit):.2f} {unit}")


@dataclass(frozen=True)
class Segment:
    """A straight path on one host face, from `start` to `end` (both on it)."""
    start: tuple
    end: tuple


@dataclass(frozen=True)
class Ring:
    """A circle of `radius` about `axis`, in the plane through its origin.

    `normal="radial"` runs it round a wall (a band on a cylinder);
    `normal="axial"` stands it on a face across the axis (a rim on a disc),
    on the side the axis direction points to.
    """
    axis: object
    radius: float
    normal: str = "radial"


# ---------------------------------------------------------------- geometry ---

def _b3d():
    import build123d
    return build123d


def _vec(value):
    b = _b3d()
    return value if isinstance(value, b.Vector) else b.Vector(*value)


def _unit(v):
    if v.length < 1e-9:
        raise ValueError("zero-length direction")
    return v / v.length


def _elevation(normal, up) -> float:
    """Degrees a direction points above level."""
    return math.degrees(math.asin(max(-1.0, min(1.0, normal.dot(up)))))


def _side_beta(across: float, out: float, design: float):
    """The least lean off the outward axis, in degrees, that keeps a flank
    within `design` deg of looking down.

    The flank's outward normal is `cos(beta) * side + sin(beta) * normal`;
    `across` and `out` are the up-components of `side` and `normal`. None
    when no lean below 85 deg is enough.
    """
    limit = math.sin(math.radians(design))
    for tenth in range(0, 851):
        beta = math.radians(tenth / 10)
        if -(math.cos(beta) * across + math.sin(beta) * out) <= limit + 1e-12:
            return tenth / 10
    return None


def _profile_face(items):
    """A closed face in the local XZ plane from (u, w) items: a point, or
    ("arc", (u_mid, w_mid), (u_end, w_end)). The first item is a point."""
    b = _b3d()
    edges = []
    cursor = b.Vector(items[0][0], 0, items[0][1])
    for item in list(items[1:]) + [items[0]]:
        if isinstance(item[0], str):
            mid = b.Vector(item[1][0], 0, item[1][1])
            end = b.Vector(item[2][0], 0, item[2][1])
            edges.append(b.Edge.make_three_point_arc(cursor, mid, end))
        else:
            end = b.Vector(item[0], 0, item[1])
            if (end - cursor).length < 1e-9:
                continue
            edges.append(b.Edge.make_line(cursor, end))
        cursor = end
    return b.Face(b.Wire(edges))


def _end(item):
    return item[2] if isinstance(item[0], str) else item


def _join(right, left):
    """A closed profile from two halves, each running from the axis at the
    bottom, out, up and back to the axis at the top; `left` is drawn on +u
    and mirrored."""
    back = []
    for index in range(len(left) - 1, 0, -1):
        item = left[index]
        target = _end(left[index - 1])
        if isinstance(item[0], str):
            back.append(("arc", (-item[1][0], item[1][1]), (-target[0], target[1])))
        else:
            back.append((-target[0], target[1]))
    return list(right) + back


def _half_flat(a, h, beta, chamfer, root):
    """One half of a relief `h` high whose shoulder is `a` out from its axis,
    with a chamfer `chamfer` high on top and its flank leaning `beta`, so
    its foot spreads past `a`: (items, top half-width)."""
    t = math.tan(math.radians(beta))
    foot = a + (h - chamfer) * t
    items = [(0.0, -root), (foot + root * t, -root), (foot, 0.0), (a, h - chamfer)]
    top = a
    if chamfer > 0:
        top = a - chamfer * math.tan(math.radians(max(_CHAMFER_ANGLE, beta)))
        items.append((top, h))
    items.append((0.0, h))
    return items, top


def _half_round(r, beta, root):
    """One half of a round relief of radius `r`; where its arc would lean less
    than `beta` off vertical it continues down its tangent instead."""
    th = math.radians(90.0 - beta)
    t = math.tan(math.radians(beta))
    a = r if beta <= 1e-3 else r / math.sin(th)
    items = [(0.0, -root), (a + root * t, -root), (a, 0.0)]
    if beta > 1e-3:
        items.append((r * math.sin(th), r * math.cos(th)))
    items.append(("arc", (r * math.sin(th / 2), r * math.cos(th / 2)), (0.0, r)))
    return items, a


def _half_dome(a, h, root):
    """One half of a spherical cap: (items, rim angle in degrees)."""
    radius = (a * a + h * h) / (2 * h)
    centre = h - radius
    alpha = math.asin(min(1.0, a / radius))
    mid = alpha / 2
    items = [(0.0, -root), (a, -root), (a, 0.0),
             ("arc", (radius * math.sin(mid), centre + radius * math.cos(mid)), (0.0, h))]
    return items, math.degrees(alpha)


def _revolved(half):
    b = _b3d()
    return b.revolve(_profile_face(half), b.Axis.Z, 360)


def _as_face(outline):
    b = _b3d()
    if isinstance(outline, b.Face):
        return outline
    faces = outline.faces()
    if len(faces) != 1:
        raise ValueError("an outline is one face")
    return faces[0]


@dataclass(frozen=True)
class _Spot:
    point: object
    normal: object
    x: object

    def plane(self):
        b = _b3d()
        return b.Plane(origin=self.point, x_dir=self.x, z_dir=self.normal)


# ----------------------------------------------------------------- details ---

def _on_surface(surface, face, vertices, triangles) -> bool:
    """Whether `face` lies on the host's own `surface` (a raised feature's
    contact or a cut's mouth). It is read at points that are on the face:
    a mouth with holes in it (a recess over a part's openings) has parameter
    points that fall in a hole, off the face, which must not make it new
    surface. Triangle centroids stand in when no parameter point is on it."""
    import numpy as np

    points = [face.position_at(u, v) for u, v in ((0.5, 0.5), (0.2, 0.2), (0.8, 0.8), (0.2, 0.8), (0.8, 0.2))]
    points = [point for point in points if face.is_inside(point, 1e-4)]
    if not points:
        centroids = vertices[triangles].mean(axis=1)
        step = max(1, len(centroids) // 5)
        points = [tuple(c) for c in centroids[::step][:5]]
    return all(surface.distance_to(point) < 1e-4 for point in points)


class Details:
    """The feature library bound to one nozzle and one print direction."""

    def __init__(self, nozzle: float = 0.4, up=(0, 0, 1), overhang_angle: float = 45.0):
        self.nozzle = _line(nozzle)
        self.up = _unit(_vec(up))
        self.overhang_angle = float(overhang_angle)
        self.design = self.overhang_angle - _DESIGN_MARGIN
        self.table = limits(self.nozzle, self.overhang_angle)
        self._depth = 0            # a feature calling another records once

    def limit(self, name: str) -> float:
        return self.table[name][0]

    def _at_least(self, feature, what, value, name, arg):
        """Refuse `arg` (the keyword the caller passed) below a limit."""
        if value < self.limit(name) - 1e-9:
            _refuse(feature, what, value, name, self.table, f"{arg} >= {_up(self.limit(name)):.2f} mm")

    # -- placement ------------------------------------------------------------

    def spot(self, host, point, angle: float = 0.0) -> _Spot:
        """The host's outward normal at `point`, and the feature's local X.

        Local Y runs uphill on the face (the print direction projected onto
        it), so an arch or a gable points up; `angle` turns the feature about
        the normal from there.
        """
        b = _b3d()
        p = _vec(point)
        face = min(host.faces(), key=lambda f: f.distance_to(p))
        if face.distance_to(p) > 0.05:
            raise ValueError(f"point {tuple(round(c, 3) for c in p)} is not on the host's surface")
        n = _unit(face.normal_at(p))
        if host.is_inside(p + n * 0.02) and not host.is_inside(p - n * 0.02):
            n = -n
        uphill = self.up - n * self.up.dot(n)
        if uphill.length < 1e-6:
            ref = b.Vector(1, 0, 0) if abs(n.X) < 0.9 else b.Vector(0, 1, 0)
            x = _unit(ref - n * ref.dot(n))
        else:
            x = _unit(_unit(uphill).cross(n))
        if angle:
            x = _unit(x.rotate(b.Axis((0, 0, 0), tuple(n)), angle))
        return _Spot(p, n, x)

    def around(self, axis, radius: float, count: int, z: float = 0.0, phase: float = 0.0) -> list:
        """`count` points evenly round a circle of `radius` about `axis`, `z`
        along it: on a cylinder wall of that radius, or on a face across it."""
        origin = axis.position + axis.direction * z
        e1, e2 = self._across(axis.direction)
        return [origin + (e1 * math.cos(a) + e2 * math.sin(a)) * radius
                for a in (math.radians(phase) + 2 * math.pi * i / count for i in range(count))]

    @staticmethod
    def along(start, end, count: int) -> list:
        """`count` points evenly from `start` to `end`, both included."""
        s, e = _vec(start), _vec(end)
        if count == 1:
            return [(s + e) * 0.5]
        return [s + (e - s) * (i / (count - 1)) for i in range(count)]

    @staticmethod
    def ring(axis, radius: float, normal: str = "radial") -> Ring:
        return Ring(axis, radius, normal)

    @staticmethod
    def segment(start, end) -> Segment:
        return Segment(tuple(start), tuple(end))

    @staticmethod
    def _across(direction):
        b = _b3d()
        d = _unit(direction)
        ref = b.Vector(1, 0, 0) if abs(d.X) < 0.9 else b.Vector(0, 1, 0)
        e1 = _unit(ref - d * ref.dot(d))
        return e1, d.cross(e1)

    # -- point features, revolved about the surface normal --------------------

    @_collecting
    def boss(self, host, at, d: float = 4.0, h: float = 1.5):
        """A round boss ending in a step: a flat top. `at` may be a list."""
        return self._relief_points(host, at, "boss", d, h, chamfer=0.0)

    @_collecting
    def rivet(self, host, at, d: float = 3.0, h: float = 1.0):
        """A rivet: a round boss with its top edge chamfered. `at` may be a
        list of points (a ring, a row), placed in one operation."""
        return self._relief_points(host, at, "rivet", d, h, chamfer=self._chamfer(d, h * 0.4))

    rivets = rivet

    @_collecting
    def dome(self, host, at, d: float = 8.0, h: float = 1.2):
        """A low dome: a spherical cap `d` across and `h` high. Off a top face
        its rim must meet the surface within the design angle, so it is lower
        there; the error names the height that fits."""
        name = "dome"
        self._at_least(name, "diameter", d, "min_feature", "d")
        self._at_least(name, "height", h, "min_relief_height", "h")
        if h > d / 2:
            raise PrintLimitError(f"{name}: height {h:.2f} mm is more than a hemisphere {d:.2f} mm across",
                                  f"h <= {_down(d / 2):.2f} mm, or d >= {_up(2 * h):.2f} mm")

        def build(elevation, root, buttress):
            half, alpha = _half_dome(d / 2, h, root)
            allowed = min(90.0, self.design + elevation)
            if alpha > allowed + 1e-6:
                lower = d / 2 * math.tan(math.radians(allowed) / 2)
                raise PrintLimitError(
                    f"{name}: its rim meets the surface at {alpha:.1f} deg, more than the "
                    f"{allowed:.1f} deg this face allows before its lower edge looks down past "
                    f"{self.design:.0f} deg; make it at most {lower:.2f} mm high here "
                    f"({WIKI}{OVERHANG_PAGE})",
                    f"h <= {_down(lower):.2f} mm here" if lower >= self.limit("min_relief_height")
                    else "no height here: a face nearer level")
            return _revolved(half)
        return self._place_points(host, at, name, build, d, h, buttressed=False)

    def _chamfer(self, across, wanted):
        """The largest chamfer up to `wanted` that leaves a top flat at least
        one minimum wall across; none when that is under 0.05 mm."""
        room = (across - self.limit("min_wall")) / (2 * math.tan(math.radians(_CHAMFER_ANGLE)))
        chamfer = min(wanted, room)
        return chamfer if chamfer >= 0.05 else 0.0

    def _relief_points(self, host, at, name, d, h, chamfer):
        self._at_least(name, "diameter", d, "min_feature", "d")
        self._at_least(name, "height", h, "min_relief_height", "h")
        _, top = _half_flat(d / 2, h, 0.0, chamfer, _ROOT)
        if 2 * top < self.limit("min_wall") - 1e-9:
            _refuse(name, "top flat", 2 * top, "min_wall", self.table,
                    f"d >= {_up(d + self.limit('min_wall') - 2 * top):.2f} mm")

        def build(elevation, root, buttress):
            body = _revolved(_half_flat(d / 2, h, 0.0, chamfer, root)[0])
            if buttress is not None:
                supported = body + self._support(d / 2, h - chamfer, root, buttress)
                if len(supported.solids()) != 1 or supported.volume < body.volume + 1e-3:
                    raise PrintLimitError(f"{name}: its support did not join it",
                                          "a spot on a face nearer vertical or nearer level")
                body = supported
            return body
        return self._place_points(host, at, name, build, d, h, buttressed=True)

    @staticmethod
    def _support(radius, height, root, gamma):
        """Material under a round relief on a wall: its shoulder disc swept
        down into the host along a 52 deg slope (overhangs page: put material
        under the feature), so its lower flank never faces down."""
        b = _b3d()
        g = math.radians(gamma)
        # sunk past the root's floor: coincident faces would drop the fuse
        reach = (height + root + 0.1) / math.sin(g)
        # a hair outside the relief's own radius: two equal round flanks
        # would touch along a line, and that tangency tessellates open
        disc = b.Plane.XY.offset(height) * b.Circle(radius + 0.03)
        return b.extrude(disc, reach, dir=(0, -math.cos(g), -math.sin(g)))

    def _gamma(self, elevation):
        """How steeply material under a wall feature dives into the host, or
        None where the face is steep enough to need none."""
        gamma = elevation + self.design
        return None if gamma >= 89.999 else gamma

    # -- path features --------------------------------------------------------

    @_collecting
    def band(self, host, path, width: float = 2.0, height: float = 1.0):
        """A raised band, chamfered on top, along a `Segment` or round a `Ring`."""
        name = "band"
        self._at_least(name, "width", width, "min_relief_width", "width")
        self._at_least(name, "height", height, "min_relief_height", "height")
        chamfer = self._chamfer(width, min(height * 0.4, width * 0.15))

        def top_flat(w, beta):
            c = self._chamfer(w, min(height * 0.4, w * 0.15))
            return 2 * _half_flat(w / 2, height, beta, c, 0.0)[1]

        def half(beta, root):
            items, top = _half_flat(width / 2, height, beta, chamfer, root)
            if 2 * top < self.limit("min_wall") - 1e-9:
                wider = next((width + i / 100 for i in range(1, 2001)
                              if top_flat(width + i / 100, beta) >= self.limit("min_wall")), None)
                _refuse(name, "top flat after its draft on this face", 2 * top, "min_wall", self.table,
                        f"width >= {wider:.2f} mm on this face" if wider else "a face nearer level")
            return items, top
        return self._place_path(host, path, name, half, width / 2, height,
                                ("width", width, self.limit("min_relief_width"), lambda w: w / 2,
                                 lambda w: height), taller="height")

    @_collecting
    def rim(self, host, axis, radius: float, width: float = 2.0, height: float = 1.0):
        """A raised rim standing on the face across `axis`: a band on an
        axial `Ring`."""
        return self.band(host, Ring(axis, radius, "axial"), width, height)

    @_collecting
    def pipe(self, host, path, d: float = 1.5):
        """A half-round pipe rib `d` across along a `Segment` or round a
        `Ring`. Where its underside would look down it continues as a drafted
        flank instead, so it is wider at its foot on that side."""
        name = "pipe"
        self._at_least(name, "diameter", d, "min_relief_width", "d")
        if d / 2 < self.limit("min_relief_height") - 1e-9:
            _refuse(name, "height", d / 2, "min_relief_height", self.table,
                    f"d >= {_up(2 * self.limit('min_relief_height')):.2f} mm")

        def half(beta, root):
            return _half_round(d / 2, beta, root)
        least = max(self.limit("min_relief_width"), 2 * self.limit("min_relief_height"))
        return self._place_path(host, path, name, half, d / 2, d / 2,
                                ("d", d, least, lambda v: v / 2, lambda v: v / 2))

    # -- cut features: an outline cut into the host ---------------------------

    @_collecting
    def panel(self, host, at, width: float = 8.0, height: float = 12.0,
              depth: float = 0.8, arch: str = "flat", angle: float = 0.0):
        """An inset panel: a blind recess, `flat` or `lancet` (pointed arch)
        topped. On a wall its roof rises outward at 52 deg."""
        name = "panel"
        self._at_least(name, "width", width, "min_cut_width", "width")
        self._at_least(name, "depth", depth, "min_cut_depth", "depth")
        return self._place_cuts(host, at, name, (width, height, arch), depth, False, angle)

    @_collecting
    def window(self, host, at, width: float = 4.0, height: float = 10.0,
               depth: float = 2.0, arch: str = "lancet", angle: float = 0.0):
        """A window through a wall `depth` thick, `lancet`, `gable` or `flat`
        topped. Off a top face only a pointed top prints: a flat one roofs it."""
        name = "window"
        self._at_least(name, "width", width, "min_cut_width", "width")
        return self._place_cuts(host, at, name, (width, height, arch), depth, True, angle)

    @_collecting
    def slit(self, host, at, width: float = 1.2, length: float = 8.0,
             depth: float = 1.0, through: bool = False, angle: float = 0.0):
        """A grille slit `length` long running uphill (turn it with `angle`).
        A blind slit's upper end is roofed at 52 deg; a through slit has
        pointed ends. `at` may be a list of points: a grille in one operation."""
        name = "slit"
        self._at_least(name, "width", width, "min_cut_width", "width")
        if not through:
            self._at_least(name, "depth", depth, "min_cut_depth", "depth")
        shape = (width, length, "pointed" if through else "flat")
        return self._place_cuts(host, at, name, shape, depth, through, angle)

    slits = slit

    @_collecting
    def bore(self, host, at, d: float = 3.0, depth: float = 2.0, through: bool = True):
        """A round bore `d` across into the host at `at`, `depth` deep (the
        wall's thickness when `through`). On a wall its roof runs straight to a
        point at 52 deg where the circle would look down (a teardrop), so a
        bore through a wall, a vault or a pointed roof needs no support."""
        name = "bore"
        self._at_least(name, "diameter", d, "min_cut_width", "d")
        if not through:
            self._at_least(name, "depth", depth, "min_cut_depth", "depth")
        rise = d / 2 * (1 + 1 / math.cos(math.radians(90.0 - self.design)))
        return self._place_cuts(host, at, name, (d, rise, "teardrop"), depth, through, 0.0)

    # -- blunt free edges ------------------------------------------------------

    @_collecting
    def blunt_tip(self, host, tip, toward, reach: float = 6.0, back: float = 12.0):
        """End a point, chisel, keel or V underside in a flat land one print
        minimum across (the nozzle's `min_wall` limit, 0.8 mm at a 0.4 nozzle;
        never a geometry's `wall_min_mm`), which is what `check_thickness`
        needs: it counts every straight knife edge as a wall.

        `tip` is the sharpest point of the host (a point, or one point on a
        chisel edge or ridge), `toward` the direction it points, out of the
        material. The host is cut square to `toward` where its section within
        `reach` of the tip first spans a minimum wall in every direction, at
        most `back` behind the tip; only material within `reach` of the tip,
        sideways, is removed. A land that
        faces down must rest on the bed: a flat underside in the air is an
        overhang."""
        b = _b3d()
        name = "blunt tip"
        p, axis = _vec(tip), _unit(_vec(toward))
        if host.distance_to(b.Vertex(p)) > 0.05:
            raise ValueError(f"{name}: {tuple(round(c, 3) for c in p)} is not on the host")
        land = self.limit("min_wall")

        def width(depth):
            return self._section_width(host, p - axis * depth, axis, reach)
        step, depth = 0.05, 0.0
        while width(depth) < land:
            depth += step
            if depth > back:
                raise PrintLimitError(
                    f"{name}: the host never spans {land:.2f} mm across within {back:.1f} mm of "
                    f"the tip; give it a fuller tip or a larger `back` ({WIKI}{WALL_PAGE})",
                    f"back > {back:.1f} mm, or a tip {land:.2f} mm across within {back:.1f} mm")
        low, high = max(0.0, depth - step), depth
        for _ in range(6):
            middle = (low + high) / 2
            low, high = (middle, high) if width(middle) < land else (low, middle)
        origin = p - axis * high
        self._land_faces_down(name, host, origin, axis)
        result = self._trim(host, origin, axis, reach, name)
        _tag("blunt-tip", [self._section(result, origin, axis, reach + 1.0)])
        return result

    @_collecting
    def rib_end(self, rib, end, toward, reach: float | None = None):
        """End a rib, fin or offset layer you built yourself cleanly at `end`,
        before you fuse it: everything of `rib` past the plane through `end`
        square to `toward` (the direction the rib runs out) is cut away, so
        no sliver is left where an offset or a trim ran out. The end face must
        span a minimum wall in every direction. An end that would look down
        past 52 deg is ramped back instead, like a band's downhill end.

        `reach` bounds the cut sideways (default: the whole rib); do not pass
        the fused host, or the cut takes the host with it."""
        name = "rib end"
        p, axis = _vec(end), _unit(_vec(toward))
        if reach is None:
            reach = rib.bounding_box().diagonal
        if -axis.dot(self.up) > math.sin(math.radians(self.design)) + 1e-9:
            # turn the end face up until it looks down only the design angle:
            # a ramp, not a ceiling. Straight down, any level direction will do.
            level = axis - self.up * axis.dot(self.up)
            level = _unit(level) if level.length > 1e-9 else self._across(self.up)[0]
            lean = math.radians(self.design)
            axis = _unit(level * math.cos(lean) - self.up * math.sin(lean))
        section = self._section(rib, p, axis, reach)
        if section is None:
            raise ValueError(f"{name}: the plane through {tuple(round(c, 3) for c in p)} misses the rib")
        across = min(self._min_width(face, p, axis) for face in section.faces())
        if across < self.limit("min_wall") - 1e-9:
            _refuse(name, "end face across", across, "min_wall", self.table,
                    f"a rib at least {_up(self.limit('min_wall')):.2f} mm across at `end`")
        result = self._trim(rib, p, axis, reach, name)
        _tag("rib-end", [section])
        return result

    def _land_faces_down(self, name, host, origin, axis):
        """Refuse a land that looks down past the design angle off the bed."""
        if -axis.dot(self.up) <= math.sin(math.radians(self.design)) + 1e-9:
            return
        box = host.bounding_box()
        bed = min(corner.dot(self.up) for corner in (
            _vec((x, y, z)) for x in (box.min.X, box.max.X)
            for y in (box.min.Y, box.max.Y) for z in (box.min.Z, box.max.Z)))
        if origin.dot(self.up) - bed > 0.2 + 1e-9:
            raise PrintLimitError(
                f"{name}: its land would face down {origin.dot(self.up) - bed:.2f} mm above "
                f"the bed, a flat ceiling with nothing under it; print the part so the tip rests on "
                f"the bed or points up or sideways ({WIKI}{OVERHANG_PAGE})",
                "a print stance with the tip on the bed, or pointing up or sideways")

    def _cutter(self, origin, axis, reach):
        """The half-space past the plane through `origin` square to `axis`,
        `reach` either side of it."""
        b = _b3d()
        plane = b.Plane(origin=origin, z_dir=axis)
        return plane.location * b.Box(2 * reach, 2 * reach, 4 * reach,
                                      align=(b.Align.CENTER, b.Align.CENTER, b.Align.MIN))

    def _trim(self, solid, origin, axis, reach, name):
        return self._one_solid(solid.cut(self._cutter(origin, axis, reach)), name)

    @staticmethod
    def _section(solid, origin, axis, reach):
        """The faces where the plane through `origin` square to `axis` cuts
        `solid` within `reach` of `origin`, or None."""
        b = _b3d()
        plane = b.Plane(origin=origin, z_dir=axis)
        window = plane.location * b.Face(b.Wire.make_rect(2 * reach, 2 * reach))
        try:
            cut = solid & window
        except Exception:
            return None
        faces = cut.faces() if cut is not None else []
        if not faces:
            return None
        return faces[0] if len(faces) == 1 else b.Compound(children=faces)

    def _section_width(self, solid, origin, axis, reach):
        """The narrowest the section through `origin` spans, in any direction
        across `axis`: 0 where the plane misses the solid."""
        section = self._section(solid, origin, axis, reach)
        if section is None:
            return 0.0
        return min(self._min_width(face, origin, axis) for face in section.faces())

    @staticmethod
    def _min_width(face, origin, axis):
        """A planar face's least caliper width: the narrowest gap between two
        parallel lines that hold it, over every direction in its plane."""
        import numpy as np
        b = _b3d()
        vertices, _ = face.tessellate(0.005, 0.05)
        points = [tuple(v) for v in vertices] + [tuple(v.center()) for v in face.vertices()]
        if len(points) < 3:
            return 0.0
        plane = b.Plane(origin=origin, z_dir=axis)
        local = np.array([tuple(plane.to_local_coords(b.Vector(*q)))[:2] for q in points])
        angles = np.radians(np.arange(0.0, 180.0, 0.5))
        directions = np.stack([np.cos(angles), np.sin(angles)], axis=1)
        spans = local @ directions.T
        return float((spans.max(axis=0) - spans.min(axis=0)).min())

    def _outline(self, name, width, height, arch, angle=0.0, stretch=0.0, roofed=False):
        """The outline face in the local XY plane, centred, +Y uphill, turned
        `angle` about the normal, its top raised `stretch` with its bottom kept.

        A roofed outline (a blind cut on a wall) is turned only in quarter
        turns of a flat outline, so it can be stretched uphill as one shape.
        """
        b = _b3d()
        quarter = abs(angle / 90.0 - round(angle / 90.0)) < 1e-9
        if roofed and (not quarter or (arch != "flat" and round(angle / 90.0) % 4)):
            raise PrintLimitError(
                f"{name}: on a wall a recess is roofed at 52 deg uphill, so only a flat outline turns, "
                f"in quarter turns, and an arch points up ({WIKI}{OVERHANG_PAGE})",
                "arch='flat' with angle a multiple of 90, or an arch at angle=0")
        if arch == "flat" and quarter and round(angle / 90.0) % 2:
            width, height, angle = height, width, 0.0
        elif quarter and arch == "flat":
            angle = 0.0
        if height < self.limit("min_cut_width") - 1e-9:
            _refuse(name, "height", height, "min_cut_width", self.table,
                    f"{'length' if name == 'slit' else 'height'} >= {_up(self.limit('min_cut_width')):.2f} mm")
        face = self._shape(name, width, height + stretch, arch, roofed)
        face = face.moved(b.Location((0, stretch / 2, 0)))
        return face.rotate(b.Axis.Z, angle) if angle else face

    def _shape(self, name, width, height, arch, jambs):
        b = _b3d()
        w2, y0, y1 = width / 2, -height / 2, height / 2
        if arch == "flat":
            return _as_face(b.Rectangle(width, height))
        if arch == "oval":
            # an oval Print Piece's recess (ADR 0091): its lower half faces up
            return _as_face(b.Ellipse(width / 2, height / 2))
        if arch == "lancet":
            # a pointed arch: each side an arc of radius `width` from its
            # springing point until it leans 52 deg, then straight to the apex,
            # so no part of its roof is flatter than the overhang rule allows
            lean = math.radians(self.design)
            x_end = w2 - width * (1 - math.cos(lean))
            arc_rise = width * math.sin(lean)
            rise = arc_rise + x_end * math.tan(math.pi / 2 - lean)
            if height < rise or (jambs and height - rise < 0.05):
                raise PrintLimitError(
                    f"{name}: a {width:.2f} mm lancet needs more than {rise:.2f} mm of height for its arch",
                    f"height >= {_up(rise + (0.06 if jambs else 0.0)):.2f} mm")
            ys = y1 - rise
            half = lean / 2
            mid_x = w2 - width * (1 - math.cos(half))
            mid_y = ys + width * math.sin(half)
            edges = [b.Edge.make_line((-w2, y0, 0), (w2, y0, 0))]
            if ys - y0 > 1e-6:
                edges.append(b.Edge.make_line((w2, y0, 0), (w2, ys, 0)))
            edges += [
                b.Edge.make_three_point_arc((w2, ys, 0), (mid_x, mid_y, 0), (x_end, ys + arc_rise, 0)),
                b.Edge.make_line((x_end, ys + arc_rise, 0), (0, y1, 0)),
                b.Edge.make_line((0, y1, 0), (-x_end, ys + arc_rise, 0)),
                b.Edge.make_three_point_arc((-x_end, ys + arc_rise, 0), (-mid_x, mid_y, 0), (-w2, ys, 0)),
            ]
            if ys - y0 > 1e-6:
                edges.append(b.Edge.make_line((-w2, ys, 0), (-w2, y0, 0)))
            return b.Face(b.Wire(edges))
        if arch == "teardrop":
            # a round bore whose roof runs straight to a point once the circle
            # looks down past the design angle: the classic printable hole
            r = w2
            phi = math.radians(90.0 - self.design)       # tangent point from the top
            tx, ty = r * math.sin(phi), r * math.cos(phi)
            apex = r / math.cos(phi)
            cy = -height / 2 + r                         # the circle's centre
            # counter-clockwise, so the face's normal is the local +Z a cut extrudes along
            return b.Face(b.Wire([
                b.Edge.make_line((0, cy + apex, 0), (-tx, cy + ty, 0)),
                b.Edge.make_three_point_arc((-tx, cy + ty, 0), (-r, cy, 0), (0, cy - r, 0)),
                b.Edge.make_three_point_arc((0, cy - r, 0), (r, cy, 0), (tx, cy + ty, 0)),
                b.Edge.make_line((tx, cy + ty, 0), (0, cy + apex, 0)),
            ]))
        if arch in ("gable", "pointed"):
            rise = w2 * math.tan(math.radians(60))
            low = rise if arch == "pointed" else 0.0
            if height < rise + low or (jambs and height - rise - low < 0.05):
                raise PrintLimitError(
                    f"{name}: a {width:.2f} mm pointed end needs more than {rise + low:.2f} mm of length",
                    f"{'length' if name == 'slit' else 'height'} >= "
                    f"{_up(rise + low + (0.06 if jambs else 0.0)):.2f} mm")
            bottom = [(0, y0)] if low else [(-w2, y0), (w2, y0)]
            points = [*bottom, (w2, y0 + low), (w2, y1 - rise), (0, y1), (-w2, y1 - rise), (-w2, y0 + low)]
            unique = []
            for point in points:
                if not unique or math.dist(unique[-1], point) > 1e-9:
                    unique.append(point)
            if math.dist(unique[0], unique[-1]) < 1e-9:
                unique.pop()
            return _as_face(b.Polygon(*unique, align=None))
        raise ValueError("arch is 'flat', 'lancet', 'gable', 'teardrop' or 'oval'")

    # -- engines --------------------------------------------------------------

    @staticmethod
    def _points(at):
        if isinstance(at, (list, tuple)) and at and not isinstance(at[0], (int, float)):
            return [_vec(p) for p in at]
        return [_vec(at)]

    def _face_allows(self, name, elevation):
        if elevation < _MIN_ELEVATION:
            raise PrintLimitError(
                f"{name}: this face looks {-elevation:.0f} deg down in the print direction; "
                f"detail on it hangs over the bed ({WIKI}{OVERHANG_PAGE})",
                f"a spot whose face looks at most {-_MIN_ELEVATION:.0f} deg down")

    def _sag(self, host, plane, offsets):
        """(below, above): how far the host's surface falls below the tangent
        plane, and rises above it, at the footprint's boundary points."""
        b = _b3d()
        surface = b.Compound(host.faces())
        below = above = 0.0
        for u, v in offsets:
            p = plane.from_local_coords(b.Vector(u, v, 0))
            distance = surface.distance_to(p)
            if host.is_inside(p):
                above = max(above, distance)
            else:
                below = max(below, distance)
        return below, above

    def _relief_root(self, name, below, above, height, taller=None, smaller=None):
        """The root depth that reaches the host everywhere under a relief.

        A refusal's passing value is the least height that clears this spot,
        from `taller`: (the caller's height keyword, and the sag at a height
        when the footprint grows with it, else None), and the largest size
        that does, from `smaller(fits)`: text, or None when no size fits.
        """
        least = self.limit("min_relief_height")

        def fits(sag, h):
            return sag[1] <= h - least + 1e-9 and sag[0] <= h

        def tallest_needed():
            keyword, sag_at = taller
            sag = (below, above)
            for _ in range(6):
                h = _up(max(sag[1] + least, sag[0] + 0.01))
                if sag_at is None:
                    return h
                sag = sag_at(h)
                if fits(sag, h):
                    return h
            return None

        def passing():
            options = []
            needed = tallest_needed() if taller else None
            if needed is not None:
                options.append(f"{taller[0]} >= {needed:.2f} mm")
            found = smaller(fits) if smaller else None
            if found:
                options.append(found)
            return (" or ".join(options) + " at this spot") if options else "a flatter spot"
        if height - above < least - 1e-9:
            _refuse(name, "height left above this concave surface", height - above,
                    "min_relief_height", self.table, passing())
        if below > height:
            raise PrintLimitError(
                f"{name}: the host falls {below:.2f} mm away under its edge, more than its "
                f"{height:.2f} mm height; place it on a flatter spot or make it smaller "
                f"({WIKI}{WALL_PAGE}, 'A groove through a rounded rim leaves a sliver')", passing())
        return max(_ROOT, below + 0.1)

    @staticmethod
    def _largest(low, high, ok):
        """The largest size in [low, high] that is `ok`, assuming a smaller
        one fits wherever a larger one does; None when even `low` fails."""
        if high < low or not ok(low):
            return None
        good, bad = low, high
        for _ in range(10):
            middle = (good + bad) / 2
            good, bad = (middle, bad) if ok(middle) else (good, middle)
        return good

    def _spacing(self, name, spots, extent, raised, size=None):
        """The gap (raised) or web (cut) between neighbouring copies.

        A refusal passes with the closest pair moved apart by what is
        missing, or, for `size` (keyword, value, minimum), copies that much
        smaller where that stays above the minimum.
        """
        if len(spots) < 2:
            return
        between, pitch = min(
            ((a.point - c.point).length - extent(a, _unit(c.point - a.point)) / 2
             - extent(c, _unit(a.point - c.point)) / 2, (a.point - c.point).length)
            for i, a in enumerate(spots) for c in spots[i + 1:])
        limit, what = (("min_cut_width", "gap between copies") if raised
                       else ("min_web", "web between copies"))
        missing = self.limit(limit) - between
        if missing <= 1e-9:
            return
        options = [f"copies at least {_up(pitch + missing):.2f} mm apart, centre to centre "
                   f"(now {pitch:.2f} mm)"]
        if size is not None and size[1] - missing >= size[2] - 1e-9:
            options.append(f"{size[0]} <= {_down(size[1] - missing):.2f} mm")
        _refuse(name, what, between, limit, self.table, " or ".join(options))

    def _place_points(self, host, at, name, build, d, h, buttressed):
        spots = [self.spot(host, p) for p in self._points(at)]
        solids = []
        reach = 0.0
        for spot in spots:
            elevation = _elevation(spot.normal, self.up)
            self._face_allows(name, elevation)
            gamma = self._gamma(elevation) if buttressed else None
            if gamma is not None:
                reach = (h + 1.0) / math.tan(math.radians(gamma))

            def footprint(size, height, gamma=gamma):
                points = [(size / 2 * math.cos(t), size / 2 * math.sin(t))
                          for t in (math.pi * k / 4 for k in range(8))]
                if gamma is not None:
                    span = (height + 1.0) / math.tan(math.radians(gamma))
                    points += [(0.0, -size / 2 - span * f) for f in (0.5, 1.0)]
                return points

            def smaller(fits, spot=spot, footprint=footprint):
                found = self._largest(self.limit("min_feature"), d - 0.01, lambda size: fits(
                    self._sag(host, spot.plane(), footprint(size, h)), h))
                return None if found is None else f"d <= {_down(found):.2f} mm"
            root = self._relief_root(
                name, *self._sag(host, spot.plane(), footprint(d, h)), h,
                taller=("h", lambda height, spot=spot, footprint=footprint:
                        self._sag(host, spot.plane(), footprint(d, height))), smaller=smaller)
            solids.append(spot.plane().location * build(elevation, root, gamma))
        self._spacing(name, spots, lambda s, direction: d + reach * abs(direction.dot(
            _unit(s.normal.cross(s.x)))), raised=True, size=("d", d, self.limit("min_feature")))
        result = self._fuse(host, solids, name)
        _tag(name, solids)
        return result

    def _place_cuts(self, host, at, name, shape, depth, through, angle, tag=None):
        b = _b3d()
        spots = [self.spot(host, p) for p in self._points(at)]
        tools = []
        roof = 0.0
        box = None
        for spot in spots:
            elevation = _elevation(spot.normal, self.up)
            self._face_allows(name, elevation)
            # a teardrop's roof is already pointed: it needs no sloped roof
            gamma = None if through or shape[2] == "teardrop" else self._gamma(elevation)
            outline = self._outline(name, *shape, angle=angle, roofed=gamma is not None)
            box = outline.bounding_box()
            corners = [(box.min.X, box.min.Y), (box.max.X, box.min.Y), (box.max.X, box.max.Y),
                       (box.min.X, box.max.Y), (0, box.min.Y), (0, box.max.Y), (box.min.X, 0), (box.max.X, 0)]
            below, above = self._sag(host, spot.plane(), corners)
            lift = above + _LIFT
            if through:
                tool = b.Pos(0, 0, -depth - _LIFT) * b.extrude(outline, depth + _LIFT + lift)
            else:
                if depth - below < self.limit("min_cut_depth") - 1e-9:
                    _refuse(name, "depth left where the host curves away", depth - below,
                            "min_cut_depth", self.table,
                            f"depth >= {_up(below + self.limit('min_cut_depth')):.2f} mm here")
                if gamma is None:
                    tool = b.Pos(0, 0, -depth) * b.extrude(outline, depth + lift)
                else:
                    # the recess's upper wall would be a roof: slope it so it
                    # rises outward at 52 deg (overhangs page: roof a slot)
                    shift = (depth + lift) / math.tan(math.radians(gamma))
                    roof = max(roof, shift * depth / (depth + lift))   # at the surface
                    mouth = self._outline(name, *shape, angle=angle, stretch=shift, roofed=True)
                    tool = b.Solid.make_loft([
                        outline.outer_wire().moved(b.Location((0, 0, -depth))),
                        mouth.outer_wire().moved(b.Location((0, 0, lift)))], ruled=True)
            tools.append(spot.plane().location * tool)

        def extent(spot, direction):
            y = spot.normal.cross(spot.x)
            return abs(direction.dot(spot.x)) * box.size.X + abs(direction.dot(y)) * (box.size.Y + roof)
        self._spacing(name, spots, extent, raised=False)
        self._check_overhang(name, tools, host, cut=True)
        result = self._one_solid(host.cut(*tools), name)
        # A recess's tag is the material its cut removed, the host's own volume
        # under the surface: the cutter's _LIFT start above the face is no recess,
        # so a Part that only covers the mouth does not read as filling it.
        _tag(name, [host & tool for tool in tools] if name == "print-recess" else tools, tag)
        return result

    def _flank_betas(self, frames):
        """(+u, -u) leans for a profile whose (u, n) frames are `frames`."""
        betas = [0.0, 0.0]
        for u, n in frames:
            for index, sign in enumerate((1.0, -1.0)):
                beta = _side_beta(sign * u.dot(self.up), n.dot(self.up), self.design)
                if beta is None:
                    return None
                betas[index] = max(betas[index], beta)
        return betas

    def _place_path(self, host, path, name, half_for, a0, height, size, taller=None):
        """`size` is (keyword, value, minimum, half-width of, height of): what
        a refusal's search shrinks to find the largest that fits here."""
        b = _b3d()
        keyword, value, minimum, a0_of, height_of = size

        def smaller(fits, plane, footprint_of):
            found = self._largest(minimum, value - 0.01, lambda v: fits(
                self._sag(host, plane, footprint_of(a0_of(v), height_of(v))), height_of(v)))
            return None if found is None else f"{keyword} <= {_down(found):.2f} mm"
        if isinstance(path, Segment):
            start, end = _vec(path.start), _vec(path.end)
            mid = (start + end) * 0.5
            n = self.spot(host, mid).normal
            run = end - start
            run = run - n * run.dot(n)
            length = run.length
            if length < 1e-6:
                raise ValueError(f"{name}: the segment is empty")
            s = _unit(run)
            x = s.cross(n)
            plane = b.Plane(origin=mid, x_dir=x, z_dir=n)
            elevation = min(_elevation(self.spot(host, p).normal, self.up) for p in (start, mid, end))
            self._face_allows(name, elevation)
            betas = self._flank_betas([(x, n)])
            ends = [_side_beta(sign * s.dot(self.up), n.dot(self.up), self.design) for sign in (1.0, -1.0)]
            if betas is None or None in ends:
                raise PrintLimitError(f"{name}: this face leans too far over the bed ({WIKI}{OVERHANG_PAGE})",
                                      "a path on a face nearer vertical or nearer level")
            def footprint(a, h):
                reach = max(a + h * math.tan(math.radians(beta)) for beta in betas)
                return [(u, v) for u in (-reach, reach) for v in (-length / 2, 0, length / 2)]
            root = self._relief_root(name, *self._sag(host, plane, footprint(a0, height)), height,
                                     taller and (taller, lambda h: self._sag(host, plane, footprint(a0, h))),
                                     lambda fits: smaller(fits, plane, footprint))
            (right, _), (left, _) = half_for(betas[0], root), half_for(betas[1], root)
            extra = height + root + 1.0
            body = b.extrude(_profile_face(_join(right, left)), length / 2 + extra, dir=(0, 1, 0), both=True)
            for sign, beta in zip((1.0, -1.0), ends):
                # a ramped end: a plane through the path's end leaning `beta`
                # back from it, so an end that faces downhill rises at 52 deg
                normal = b.Vector(0, sign * math.cos(math.radians(beta)), math.sin(math.radians(beta)))
                origin = b.Vector(0, sign * length / 2, 0)
                keep = b.Plane(origin=origin, z_dir=-normal)
                body = body.split(keep, keep=b.Keep.TOP)
            solid = plane.location * body
        elif isinstance(path, Ring):
            if path.normal not in ("radial", "axial"):
                raise ValueError("a Ring's normal is 'radial' or 'axial'")
            axis = path.axis
            d = _unit(axis.direction)
            origin = axis.position
            e1, _e2 = self._across(d)
            frames = []
            for p in self.around(axis, path.radius, 24):
                radial = _unit(p - origin)
                frames.append((d, radial) if path.normal == "radial" else (radial, d))
            u0, n0 = (d, e1) if path.normal == "radial" else (e1, d)
            p0 = origin + e1 * path.radius
            self.spot(host, p0)                       # on the host, or raise
            elevation = min(_elevation(n, self.up) for _, n in frames)
            self._face_allows(name, elevation)
            betas = self._flank_betas(frames)
            if betas is None:
                raise PrintLimitError(f"{name}: this ring leans too far over the bed ({WIKI}{OVERHANG_PAGE})",
                                      "a ring on a face nearer vertical or nearer level")
            plane = b.Plane(origin=p0, x_dir=u0, z_dir=n0)
            def footprint(a, h):
                reach = [a + h * math.tan(math.radians(beta)) for beta in betas]
                return [(reach[0], 0), (-reach[1], 0)]
            root = self._relief_root(name, *self._sag(host, plane, footprint(a0, height)), height,
                                     taller and (taller, lambda h: self._sag(host, plane, footprint(a0, h))),
                                     lambda fits: smaller(fits, plane, footprint))
            (right, _), (left, _) = half_for(betas[0], root), half_for(betas[1], root)
            face = plane.location * _profile_face(_join(right, left))
            solid = b.revolve(face, b.Axis(tuple(origin), tuple(d)), 360)
        else:
            raise TypeError(f"{name}: a path is a Segment or a Ring")
        result = self._fuse(host, [solid], name)
        _tag(name, [solid])
        return result

    def _fuse(self, host, solids, name):
        self._check_overhang(name, solids, host, cut=False)
        return self._one_solid(host.fuse(*solids).clean(), name)

    @staticmethod
    def _one_solid(result, name):
        solids = result.solids()
        if len(solids) != 1 or not solids[0].is_valid:
            raise PrintLimitError(
                f"{name}: the result is {len(solids)} solid(s); a detail must join its host as "
                f"one valid solid (a detached or overlapping feature)",
                "a spot where its whole footprint sits on the host, clear of other detail")
        return solids[0]

    def _check_overhang(self, name, shapes, host, cut):
        """Refuse a feature with any new face that looks down past the limit.

        A face on the host's own surface is contact (raised) or mouth (cut),
        not new surface. A cut's faces are read with their normals turned: the
        part's surface there faces into the void.
        """
        import numpy as np
        b = _b3d()
        surface = b.Compound(host.faces())
        limit = self.overhang_angle - _VERIFY_MARGIN
        up = np.array(tuple(self.up))
        worst, steep_area = 0.0, 0.0
        for shape in shapes:
            region = (shape & host) if cut else (shape - host)
            for face in region.faces():
                vertices, triangles = face.tessellate(*_TESSELLATION)
                if not triangles:
                    continue
                v = np.array([tuple(p) for p in vertices])
                t = np.array(triangles)
                if _on_surface(surface, face, v, t):
                    continue
                normals = np.cross(v[t[:, 1]] - v[t[:, 0]], v[t[:, 2]] - v[t[:, 0]])
                lengths = np.linalg.norm(normals, axis=1)
                keep = lengths > 1e-12
                normals = normals[keep] / lengths[keep, None]
                if cut:
                    normals = -normals
                if len(normals):
                    down = np.degrees(np.arcsin(np.clip(-(normals @ up), -1, 1)))
                    steep = down > limit
                    steep_area += float(lengths[keep][steep].sum()) / 2
                    if steep.any():
                        worst = max(worst, float(down[steep].max()))
        if steep_area > _TRACE_AREA:
            raise PrintLimitError(
                f"{name}: {steep_area:.2f} mm2 of it would look down as far as {worst:.1f} deg in the "
                f"print direction, past the {limit:.0f} deg allowed under the {self.overhang_angle:.0f} "
                f"deg gate; place it on a face nearer the print direction or choose a pointed shape "
                f"({WIKI}{OVERHANG_PAGE})",
                "a spot on a face nearer the print direction, or a pointed shape")


    # -- Print Pieces (ADR 0091) ----------------------------------------------

    @_collecting
    def print_recess(self, host, piece: str, at, angle: float = 0.0):
        """The recess a `flat` or `sticker` Print Piece lies in: the piece's
        contract size plus PRINT_CLEARANCE, RECESS_DEPTH deep, rect or oval.
        On a wall its roof rises outward at 52 deg. `at` may be a list: one
        recess per copy."""
        spec, _stock = _piece(piece, ("flat", "sticker"))
        width, height = (float(v) + PRINT_CLEARANCE for v in spec["size_mm"])
        arch = "oval" if spec.get("outline") == "oval" else "flat"
        result = self._place_cuts(host, at, "print-recess", (width, height, arch), RECESS_DEPTH,
                                  False, angle, f"print-recess:{piece}:{piece_digest(spec)}")
        art_w, art_h = (float(v) for v in spec["size_mm"])
        for point in self._points(at):
            spot = self._turned(host, point, angle)
            up = spot.normal.cross(spot.x)
            floor = spot.point - spot.normal * RECESS_DEPTH
            _decal(piece, "oval" if arch == "oval" else "quad", (0, 1, 0, 1),
                   floor - spot.x * (art_w / 2) - up * (art_h / 2), spot.x * art_w, up * art_h)
        return result

    def _turned(self, host, point, angle):
        """The spot at `point` with its local X turned `angle` about the
        normal, as a cut's outline is turned."""
        b = _b3d()
        spot = self.spot(host, point)
        if angle:
            spot = _Spot(spot.point, spot.normal,
                         _unit(spot.x.rotate(b.Axis((0, 0, 0), tuple(spot.normal)), angle)))
        return spot

    @_collecting
    def print_slot(self, host, piece: str, at, angle: float = 0.0):
        """The slot a `stand` card's tab goes into: `slot_mm` plus
        PRINT_CLEARANCE long (local X; turn it with `angle`), the card's
        caliper plus SLOT_CLEARANCE wide, SLOT_DEPTH deep."""
        spec, stock = _piece(piece, ("stand",))
        length = float(spec["slot_mm"]) + PRINT_CLEARANCE
        across = float(stock["caliper_mm"]) + SLOT_CLEARANCE
        result = self._place_cuts(host, at, "print-slot", (length, across, "flat"), SLOT_DEPTH,
                                  False, angle, f"print-slot:{piece}:{piece_digest(spec)}")
        card_w, card_h = (float(v) for v in spec["size_mm"])
        tab = STAND_TAB / (card_h + STAND_TAB)
        for point in self._points(at):
            spot = self._turned(host, point, angle)
            _decal(piece, "card", (0, 1, tab, 1), spot.point - spot.x * (card_w / 2),
                   spot.x * card_w, spot.normal * card_h)
        return result

    def _measured(self, kind, piece, solid, want):
        size = sorted(solid.bounding_box().size)
        if any(abs(a - b) > PRINT_SIZE_TOLERANCE for a, b in zip(size, sorted(want))):
            shown = " x ".join(f"{v:.2f}" for v in size)
            wanted = " x ".join(f"{float(v):g}" for v in sorted(want))
            raise PrintLimitError(
                f"{kind} {piece}: it measures {shown} mm; the contract's piece needs {wanted} mm "
                f"within {PRINT_SIZE_TOLERANCE:g} mm", f"a solid of {wanted} mm")

    @_collecting
    def print_block(self, block, piece: str, spine=None):
        """Check and tag the block a `wrap` piece wraps: `block` is the solid
        you built for it, before you fuse it to the part; its box must match
        `block_mm` within PRINT_SIZE_TOLERANCE. Returns `block` unchanged.
        `spine` is the direction the spine faces, along the block's width
        axis (default: toward the width axis's minimum); the cover's art is
        drawn on the block for the review renders."""
        spec, stock = _piece(piece, ("wrap",))
        self._measured("print-block", piece, block, spec["block_mm"])
        _tag("print-block", [block], f"print-block:{piece}:{piece_digest(spec)}")
        self._wrap_decals(piece, spec, stock, block, spine)
        return block

    def _wrap_decals(self, piece, spec, stock, block, spine):
        """The cover's panels on the block's faces: back, spine, front left to
        right, as print_sheets.py lays the art; a band adds the far side."""
        import itertools
        b = _b3d()
        box = block.bounding_box()
        size = (box.size.X, box.size.Y, box.size.Z)
        axes = [b.Vector(1, 0, 0), b.Vector(0, 1, 0), b.Vector(0, 0, 1)]
        want = [float(v) for v in spec["block_mm"]]
        order = min(itertools.permutations(range(3)),
                    key=lambda p: sum(abs(size[p[k]] - want[k]) for k in range(3)))
        height_axis, width_axis, depth_axis = (axes[k] for k in order)
        h, w, d = (size[k] for k in order)
        up = height_axis
        s = _unit(_vec(spine)) if spine is not None else -width_axis
        if abs(s.dot(width_axis)) < 0.99:
            raise PrintLimitError(f"print-block {piece}: spine must point along the block's width "
                                  f"axis {tuple(width_axis)}", f"spine={tuple(-width_axis)}")
        normal = s.cross(up)                    # the back cover's outward normal
        panels = [w, d, w] if spec["around"] == "cover" else [w, d, w, d]
        caliper = float(stock["caliper_mm"])
        total = sum(panels) + caliper * (len(panels) - 1)
        if spec["around"] == "band":
            total += WRAP_OVERLAP
        centre = box.center()
        start = 0.0
        for length in panels:
            right = (-normal).cross(up)
            # a cover faces along the depth axis, d/2 out; a spine w/2 out
            half = (d if abs(normal.dot(depth_axis)) > 0.5 else w) / 2
            face = centre + normal * half
            _decal(piece, "quad", (start / total, (start + length) / total, 0, 1),
                   face - right * (length / 2) - up * (h / 2), right * length, up * h)
            start += length + caliper
            normal = right

    @_collecting
    def print_sphere(self, ball, piece: str, pole=(0, 0, 1)):
        """Check and tag the ball a `sphere` gore strip wraps: its box must be
        `diameter_mm` every way within PRINT_SIZE_TOLERANCE. Returns `ball`."""
        spec, _stock = _piece(piece, ("sphere",))
        self._measured("print-sphere", piece, ball, [spec["diameter_mm"]] * 3)
        _tag("print-sphere", [ball], f"print-sphere:{piece}:{piece_digest(spec)}")
        b = _b3d()
        axis = _unit(_vec(pole))
        reference = b.Vector(1, 0, 0) if abs(axis.X) < 0.9 else b.Vector(0, 1, 0)
        west = _unit(reference - axis * reference.dot(axis))
        _decal(piece, "sphere", int(spec["gores"]), ball.bounding_box().center(),
               axis * (float(spec["diameter_mm"]) / 2), west)
        return ball

    @_collecting
    def print_fold(self, host, piece: str, at):
        """Check and tag the flat face a `fold` piece's pages are glued on:
        the face of `host` at `at` must hold one page, `page_mm`, within
        PRINT_SIZE_TOLERANCE. Returns `host` unchanged."""
        spec, _stock = _piece(piece, ("fold",))
        b = _b3d()
        point = _vec(at)
        face = min(host.faces(), key=lambda f: f.distance_to(point))
        if face.distance_to(point) > 0.05:
            raise ValueError(f"point {tuple(round(c, 3) for c in point)} is not on the host's surface")
        if not str(face.geom_type).upper().endswith("PLANE"):
            raise PrintLimitError(f"print-fold {piece}: pages are glued on a flat face, not a "
                                  f"{face.geom_type} one", "a flat face of the part")
        spot = self.spot(host, point)
        across = spot.normal.cross(spot.x)
        corners = [b.Vector(*vertex.to_tuple()) - spot.point for vertex in face.vertices()]
        held = sorted(max(c.dot(axis) for c in corners) - min(c.dot(axis) for c in corners)
                      for axis in (spot.x, across))
        page = sorted(float(v) for v in spec["page_mm"])
        if any(h < p - PRINT_SIZE_TOLERANCE for h, p in zip(held, page)):
            raise PrintLimitError(
                f"print-fold {piece}: the face is {held[0]:.2f} x {held[1]:.2f} mm; one "
                f"{page[0]:g} x {page[1]:g} mm page must fit on it",
                f"a face of at least {page[0]:g} x {page[1]:g} mm")
        _tag("print-fold", [face], f"print-fold:{piece}:{piece_digest(spec)}")
        page_w, page_h = (float(v) for v in spec["page_mm"])
        up = spot.normal.cross(spot.x)
        _decal(piece, "quad", (0, 1 / int(spec["pages"]), 0, 1),
               spot.point - spot.x * (page_w / 2) - up * (page_h / 2), spot.x * page_w, up * page_h)
        return host


# -------------------------------------------------------------- self-check ---

def _cad_scripts():
    from pathlib import Path
    return Path(__file__).resolve().parents[2] / "cad" / "scripts"


def install(project) -> str:
    """Copy this library into `project/features/print_details.py`, so a part
    entry imports it from inside the sealed CAD project. Returns its sha256.
    An existing copy with other bytes is refused: the copy is never edited."""
    import hashlib
    from pathlib import Path
    source = Path(__file__).resolve()
    data = source.read_bytes()
    project = Path(project)
    if not project.is_dir():
        raise SystemExit(f"{project}: not a CAD project directory")
    target = project / "features" / "print_details.py"
    if target.exists() and target.read_bytes() != data:
        raise SystemExit(f"{target}: exists with other bytes; the library is copied, never edited")
    target.parent.mkdir(exist_ok=True)
    target.write_bytes(data)
    return hashlib.sha256(data).hexdigest()


def install_print_contract(project, contract) -> dict:
    """Install a Design Contract file's Print Sheets outside a run (the
    Contract Proof, ADR 0096 decision 1b): the same `print/pieces.json`
    bytes `install_print` writes from a sealed Wish, and each art file read
    from beside the contract. Nothing is sealed yet, so no art hash is
    checked; an existing install with other bytes is still refused."""
    import re
    from pathlib import Path
    project, contract_path = Path(project), Path(contract)
    if not project.is_dir():
        raise SystemExit(f"{project}: not a CAD project directory")
    text = contract_path.read_text(encoding="utf-8")
    match = re.search(r"```design-contract\s*\n(.*?)```", text, re.DOTALL)
    try:
        block = json.loads(match.group(1) if match else text)
    except ValueError as exc:
        raise SystemExit(f"{contract_path}: holds no design-contract JSON block ({exc})")
    section = block.get("print") if isinstance(block, dict) else None
    if not isinstance(section, dict):
        raise SystemExit(f"{contract_path}: the Design Contract declares no Print Sheets")
    files = {PRINT_PIECES_FILE: (json.dumps({"title": block.get("title"), "print": section},
                                            indent=2, sort_keys=True) + "\n").encode()}
    for item in section["art"]:
        name = item["file"]
        art = contract_path.parent / name
        if Path(name).name != name or not art.is_file():
            raise SystemExit(f"{name}: no such print art file beside {contract_path}")
        files[f"{PRINT_ART_DIR}/{name}"] = art.read_bytes()
    _write_print_install(project, files)
    return {"pieces": len(section["pieces"]), "art": len(section["art"])}


def _write_print_install(project, files) -> None:
    root = project / PRINT_DIR
    for name, data in files.items():
        target = root / name
        if target.exists() and target.read_bytes() != data:
            raise SystemExit(f"{target}: exists with other bytes; the print install is never edited")
    for name, data in files.items():
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)


def install_print(project, wish) -> dict:
    """Install the sealed Design Contract's Print Sheets into `project`
    (ADR 0091): `print/pieces.json` holds the title and the contract's print
    section, byte for byte as JSON, and `print/art/` a copy of every print art
    file, each checked against the sha256 the Wish sealed. Refuses a Wish
    without a print section, art whose bytes differ from the seal, and an
    existing install with other bytes."""
    import hashlib
    from pathlib import Path
    project, wish = Path(project), Path(wish)
    if not project.is_dir():
        raise SystemExit(f"{project}: not a CAD project directory")
    document = json.loads(wish.read_text(encoding="utf-8"))
    contract = (document.get("context") or {}).get("design_contract") or {}
    section = contract.get("print")
    if not isinstance(section, dict):
        raise SystemExit(f"{wish}: the sealed Design Contract declares no Print Sheets")
    sealed = {item["name"]: item["sha256"] for item in document.get("references") or ()}
    files = {PRINT_PIECES_FILE: (json.dumps({"title": contract.get("title"), "print": section},
                                            indent=2, sort_keys=True) + "\n").encode()}
    for item in section["art"]:
        name = item["file"]
        data = (wish.parent / "wish-references" / name).read_bytes()
        if sealed.get(name) != hashlib.sha256(data).hexdigest():
            raise SystemExit(f"{name}: its bytes are not the ones the Wish sealed")
        files[f"{PRINT_ART_DIR}/{name}"] = data
    _write_print_install(project, files)
    return {"pieces": len(section["pieces"]), "art": len(section["art"])}


# Each case: (name, host, call). `host` is a build123d expression standing on
# the bed; `call` uses `pd` and `host` and the sizes in `S`. Sizes are given
# at the minimum the limits allow and at the defaults.
_HOSTS = {
    "block": "Pos(0, 0, 6) * Box(24, 24, 12)",
    "drum": "Pos(0, 0, 8) * Cylinder(10, 16)",
    "tray": "Pos(0, 0, 7) * Box(24, 24, 14) - Pos(0, 0, 9) * Box(20, 20, 14)",
    # a wing tip printed flat: a 30 mm chisel whose knife edge lies on the bed
    "chisel": "extrude(Plane.XZ * Polygon((0, 0), (30, 0), (30, 3), align=None), 10, both=True)",
    # a spike on a post, pointing up
    "spike": "Pos(0, 0, 2) * Cylinder(4, 4) + Pos(0, 0, 10) * Cone(4, 0, 12)",
    # a pointed vault: 50 deg flanks to a knife ridge at VAULT
    "vault": "extrude(Plane.XZ * Polygon((-5, 0), (5, 0), (5, 4), (0, VAULT), (-5, 4), align=None), 10, both=True)",
}
_TOP, _WALL = "(0, 0, 12)", "(0, -12, 6)"
_CASES = (
    ("boss-top", "block", "pd.boss(host, %s, **S)" % _TOP, {"min": "d=MF, h=MH", "default": ""}),
    ("boss-wall", "block", "pd.boss(host, %s, **S)" % _WALL, {"min": "d=MF, h=MH", "default": ""}),
    ("rivet-top", "block", "pd.rivet(host, %s, **S)" % _TOP, {"min": "d=MF, h=MH", "default": ""}),
    ("rivet-wall", "block", "pd.rivet(host, %s, **S)" % _WALL, {"min": "d=MF, h=MH", "default": ""}),
    ("rivet-ring", "drum", "pd.rivets(host, pd.around(Axis.Z, 10, 12, z=8), **S)",
     {"min": "d=MF, h=MH", "default": ""}),
    ("dome-top", "block", "pd.dome(host, %s, **S)" % _TOP, {"min": "d=MF, h=MH", "default": ""}),
    ("dome-wall", "block", "pd.dome(host, %s, **S)" % _WALL, {"min": "d=3.0, h=MH", "default": ""}),
    ("band-top", "block", "pd.band(host, pd.segment((-8, 0, 12), (8, 0, 12)), **S)",
     {"min": "width=MRW, height=MH", "default": ""}),
    ("band-wall-level", "block", "pd.band(host, pd.segment((-8, -12, 6), (8, -12, 6)), **S)",
     {"min": "width=MRW, height=MH", "default": ""}),
    ("band-wall-rising", "block", "pd.band(host, pd.segment((-4, -12, 2), (4, -12, 10)), **S)",
     {"min": "width=MRW, height=MH", "default": ""}),
    ("band-ring", "drum", "pd.band(host, pd.ring(Axis((0, 0, 8), (0, 0, 1)), 10), **S)",
     {"min": "width=MRW, height=MH", "default": ""}),
    ("rim", "drum", "pd.rim(host, Axis((0, 0, 16), (0, 0, 1)), 7, **S)",
     {"min": "width=MRW, height=MH", "default": ""}),
    ("pipe-wall-level", "block", "pd.pipe(host, pd.segment((-8, -12, 6), (8, -12, 6)), **S)",
     {"min": "d=max(MRW, 2 * MH)", "default": ""}),
    ("pipe-ring", "drum", "pd.pipe(host, pd.ring(Axis((0, 0, 5), (0, 0, 1)), 10), **S)",
     {"min": "d=max(MRW, 2 * MH)", "default": ""}),
    ("panel-top", "block", "pd.panel(host, %s, **S)" % _TOP, {"min": "width=MCW, height=MCW, depth=MCD", "default": ""}),
    ("panel-wall", "block", "pd.panel(host, %s, **S)" % _WALL, {"min": "width=MCW, height=MCW, depth=MCD", "default": ""}),
    ("panel-lancet-wall", "block", "pd.panel(host, %s, arch='lancet', **S)" % _WALL,
     {"min": "width=MCW, height=2 * MCW, depth=MCD", "default": ""}),
    ("window-wall", "tray", "pd.window(host, (0, -12, 8), **S)", {"min": "width=MCW, height=2 * MCW", "default": ""}),
    ("window-floor", "tray", "pd.window(host, (0, 0, 2), arch='flat', **S)",
     {"min": "width=MCW, height=MCW", "default": ""}),
    ("grille-wall", "block", "pd.slits(host, pd.along((-6, -12, 6), (6, -12, 6), 5), **S)",
     {"min": "width=MCW, length=4 * MCW, depth=MCD", "default": ""}),
    ("slits-level-wall", "block", "pd.slits(host, pd.along((0, -12, 3), (0, -12, 8), 2), angle=90, **S)",
     {"min": "width=MCW, length=4 * MCW, depth=MCD", "default": ""}),
    ("slit-through-wall", "tray", "pd.slit(host, (0, -12, 8), through=True, depth=2.0, **S)",
     {"min": "width=MCW, length=4 * MCW", "default": ""}),
    ("bore-wall", "tray", "pd.bore(host, (0, -12, 8), **S)", {"min": "d=MCW", "default": ""}),
    ("bore-blind-wall", "block", "pd.bore(host, %s, depth=3, through=False, **S)" % _WALL,
     {"min": "d=MCW", "default": ""}),
    ("blunt-chisel", "chisel", "pd.blunt_tip(host, (0, 0, 0), (-1, 0, 0), reach=12)", {"default": ""}),
    ("blunt-spike", "spike", "pd.blunt_tip(host, (0, 0, 16), (0, 0, 1))", {"default": ""}),
    ("blunt-vault", "vault", "pd.blunt_tip(host, (0, 0, VAULT), (0, 0, 1), reach=12)", {"default": ""}),
    ("bore-vault", "vault",
     "pd.bore(pd.blunt_tip(host, (0, 0, VAULT), (0, 0, 1), reach=12), (0, -10, 3.5), depth=20, **S)",
     {"min": "d=MCW", "default": ""}),
    # an offset rib whose trim ran out in a sliver, ended square and ramped
    # where it runs down a wall
    ("rib-end-wall", "block",
     "host + pd.rib_end(Pos(0, -12.6, 6) * Box(2, 1.2, 10) - Pos(0, -12.6, 1) * Rot(30, 0, 0) * Box(4, 6, 2), "
     "(0, -12.6, 3), (0, 0, -1))", {"default": ""}),
)


def _entry(nozzle, overhang_angle, host, call, sizes):
    return f"""import math

from build123d import *
from features import print_details

pd = print_details.Details(nozzle={nozzle!r}, overhang_angle={overhang_angle!r})
MF, MH = pd.limit("min_feature"), pd.limit("min_relief_height")
MRW, MCW, MCD = pd.limit("min_relief_width"), pd.limit("min_cut_width"), pd.limit("min_cut_depth")
VAULT = 4 + 5 * math.tan(math.radians(50))


def gen_step():
    host = {_HOSTS[host]}
    S = dict({sizes})
    return {call}
"""


def _build_mode(on: bool):
    """Set or clear the build flag for a self-check probe; returns a restore."""
    previous = os.environ.get(BUILD_ENV)
    if on:
        os.environ[BUILD_ENV] = "1"
    else:
        os.environ.pop(BUILD_ENV, None)

    def restore():
        if previous is None:
            os.environ.pop(BUILD_ENV, None)
        else:
            os.environ[BUILD_ENV] = previous
    return restore


def _refusals(pd):
    """Every size below a limit is refused, naming the limit and its page."""
    restore = _build_mode(False)
    try:
        return _probe(pd) + _collected(pd)
    finally:
        restore()


def _probe(pd):
    b = _b3d()
    host = b.Pos(0, 0, 6) * b.Box(24, 24, 12)
    top = (0, 0, 12)
    eps = 0.01
    probes = (
        ("rivet", lambda: pd.rivet(host, top, d=pd.limit("min_feature") - eps), "min feature", FEATURE_PAGE),
        ("boss", lambda: pd.boss(host, top, h=pd.limit("min_relief_height") - eps), "min relief height", FEATURE_PAGE),
        ("dome", lambda: pd.dome(host, top, d=pd.limit("min_feature") - eps, h=0.6), "min feature", FEATURE_PAGE),
        ("band", lambda: pd.band(host, pd.segment((-5, 0, 12), (5, 0, 12)),
                                 width=pd.limit("min_relief_width") - eps), "min relief width", FEATURE_PAGE),
        ("pipe", lambda: pd.pipe(host, pd.segment((-5, 0, 12), (5, 0, 12)),
                                 d=pd.limit("min_relief_width") - eps), "min relief width", FEATURE_PAGE),
        ("slit", lambda: pd.slit(host, top, width=pd.limit("min_cut_width") - eps), "min cut width", FEATURE_PAGE),
        ("panel", lambda: pd.panel(host, top, depth=pd.limit("min_cut_depth") - eps), "min cut depth", FEATURE_PAGE),
        ("grille", lambda: pd.slits(host, pd.along((-2, 0, 12), (2, 0, 12), 3), width=1.2),
         "min web", WALL_PAGE),
        ("rivets", lambda: pd.rivets(host, pd.along((-2, 0, 12), (2, 0, 12), 3), d=2.0, h=0.6),
         "min cut width", FEATURE_PAGE),
        ("bore", lambda: pd.bore(host, top, d=pd.limit("min_cut_width") - eps), "min cut width", FEATURE_PAGE),
        ("rib end", lambda: pd.rib_end(b.Box(10, pd.limit("min_wall") - eps, 2), (3, 0, 0), (1, 0, 0)),
         "min wall", WALL_PAGE),
        ("hanging tip", lambda: pd.blunt_tip(host + b.Pos(0, 0, 30) * b.Cone(0, 3, 8), (0, 0, 26), (0, 0, -1)),
         "face down", OVERHANG_PAGE),
    )
    failures = []
    for name, probe, limit, page in probes:
        try:
            probe()
        except PrintLimitError as error:
            if limit not in str(error) or page not in str(error):
                failures.append(f"{name}: refused without naming {limit} and {page}: {error}")
            if not error.passing:
                failures.append(f"{name}: refused without a passing value: {error}")
        else:
            failures.append(f"{name}: a size below its {limit} was accepted")
    return failures


def _collected(pd):
    """Inside a build three bad details are refused once, together, each with
    a passing value, and the good detail between them is still made."""
    b = _b3d()
    host = b.Pos(0, 0, 6) * b.Box(24, 24, 12)
    restore = _build_mode(True)
    DETAIL_REFUSALS.clear()
    try:
        body = pd.rivet(host, (0, 0, 12), d=pd.limit("min_feature") - 0.5)
        body = pd.band(body, pd.segment((-5, 6, 12), (5, 6, 12)), width=pd.limit("min_relief_width") - 0.2)
        body = pd.boss(body, (6, -6, 12))
        body = pd.rivets(body, pd.along((-2, -6, 12), (2, -6, 12), 3), d=2.0, h=0.6)
        error = refusal_error()
    finally:
        restore()
    if not isinstance(error, DetailRefusals) or len(error.refusals) != 3:
        return [f"collected: a build with three refused details did not fail once with all three: {error!r}"]
    failures = [f"collected: {item['feature']} refused without a passing value"
                for item in error.refusals if not item.get("passes")]
    if [item["feature"] for item in error.refusals] != ["rivet", "band", "rivet"]:
        failures.append(f"collected: refused {[item['feature'] for item in error.refusals]}")
    if not body.volume > host.volume + 1.0 or DETAIL_REFUSALS:
        failures.append("collected: the good boss was not made, or the registry was not emptied")
    return failures


def _run_gate(command, cwd, timeout):
    import subprocess
    try:
        done = subprocess.run(command, cwd=cwd, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return 1, "timed out"
    tail = [line for line in done.stdout.splitlines() if line.strip().startswith(("FAIL", "RESULT"))]
    return done.returncode, " | ".join(tail) or (done.stderr.strip().splitlines() or ["no output"])[-1]


def self_check(nozzle=0.4, overhang_angle=45.0, jobs=None, keep=None, only=None) -> int:
    import os
    import sys
    import tempfile
    from concurrent.futures import ThreadPoolExecutor
    from pathlib import Path

    failures = _refusals(Details(nozzle=nozzle, overhang_angle=overhang_angle))
    for failure in failures:
        print("FAIL  " + failure)
    cad = _cad_scripts()
    if not (cad / "check_thickness").is_file() or not (cad / "check_overhang").is_file():
        print(f"FAIL  the cad skill's print gates are not at {cad}")
        return 1
    temporary = None if keep else tempfile.TemporaryDirectory(prefix="print-details-")
    project = Path(keep or temporary.name)
    project.mkdir(parents=True, exist_ok=True)
    install(project)
    jobs = jobs or max(1, min(8, (os.cpu_count() or 2) // 2))

    def one(case, size):
        name, host, call, sizes = case
        entry = project / f"part_{name}-{size}.step.py"
        entry.write_text(_entry(nozzle, overhang_angle, host, call, sizes[size]), encoding="utf-8")
        results = []
        for gate, extra in (("check_thickness", ["--nozzle", str(nozzle)]),
                            ("check_overhang", ["--angle", str(overhang_angle)])):
            code, detail = _run_gate([sys.executable, str(cad / gate), entry.name, *extra], project, 600)
            results.append((gate, code, detail))
        return f"{name}-{size}", results

    work = [(case, size) for case in _CASES for size in ("min", "default")
            if size in case[3] and (not only or case[0] in only)]
    try:
        with ThreadPoolExecutor(max_workers=jobs) as pool:
            for label, results in pool.map(lambda item: one(*item), work):
                for gate, code, detail in results:
                    verdict = "PASS" if code == 0 else "FAIL"
                    print(f"{verdict}  {label:28s} {gate:16s} {detail if code else ''}".rstrip())
                    if code:
                        failures.append(f"{label} {gate}")
    finally:
        if temporary is not None:
            temporary.cleanup()
    total = 2 * len(work)
    if failures:
        print(f"print-details self-check: {len(failures)} failure(s) of {total} gate runs and the limit probes")
        return 1
    print(f"print-details self-check: all {len(work)} features pass both print gates, and every limit refuses")
    return 0


def main(argv=None) -> int:
    import argparse
    parser = argparse.ArgumentParser(description="Printable decorative detail for Component Workers.")
    parser.add_argument("--nozzle", type=float, default=0.4, help="mm (default 0.4)")
    parser.add_argument("--overhang-angle", type=float, default=45.0, help="deg (default 45)")
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--limits", action="store_true", help="print every limit with its wiki page")
    action.add_argument("--install", metavar="CAD_PROJECT",
                        help="copy the library to CAD_PROJECT/features/print_details.py")
    action.add_argument("--self-check", action="store_true",
                        help="build every feature and run the real print gates on it")
    action.add_argument("--install-print", metavar="CAD_PROJECT",
                        help="install the sealed contract's Print Sheets (with --wish) into "
                             "CAD_PROJECT/print/")
    parser.add_argument("--wish", default=None, help="--install-print: the run's WISH.json")
    parser.add_argument("--contract", default=None,
                        help="--install-print outside a run: the Design Contract file, its art "
                             "beside it (the Contract Proof, ADR 0096)")
    parser.add_argument("--jobs", type=int, default=None, help="self-check: parallel entries")
    parser.add_argument("--keep", default=None, help="self-check: build the entries in this directory")
    parser.add_argument("--only", action="append", default=None, help="self-check: one case by name")
    args = parser.parse_args(argv)
    if args.limits:
        for name, (value, unit, page, why) in limits(args.nozzle, args.overhang_angle).items():
            print(f"{name:18s} {value:6.2f} {unit:3s}  {why}  ({WIKI}{page})")
        estimate = " ESTIMATE until the pilot's fit coupon" if TAB_SLOT_CLEARANCE_IS_ESTIMATE else ""
        print(f"{'tab_slot_clearance':18s} {TAB_SLOT_CLEARANCE:6.2f} mm   a kit panel's tab in its "
              f"slot, per side, press-fit and glue-free; one printer setting, never per "
              f"contract{estimate}")
        return 0
    if args.install:
        digest = install(args.install)
        print(f"installed features/print_details.py sha256 {digest}")
        return 0
    if args.install_print:
        if (args.wish is None) == (args.contract is None):
            parser.error("--install-print needs exactly one of --wish <run>/WISH.json "
                         "or --contract CONTRACT.md")
        counts = (install_print(args.install_print, args.wish) if args.wish
                  else install_print_contract(args.install_print, args.contract))
        print(f"installed print/pieces.json ({counts['pieces']} piece(s)) and {counts['art']} art file(s)")
        return 0
    return self_check(args.nozzle, args.overhang_angle, args.jobs, args.keep, args.only)


if __name__ == "__main__":
    raise SystemExit(main())
