"""Give the STEP colour block one canonical record order.

Open CASCADE 7.9's ``STEPCAFControl_Writer`` adds every
MECHANICAL_DESIGN_GEOMETRIC_PRESENTATION_REPRESENTATION (MDGPR) last, by
iterating ``myMapCompMDGPR``: a map hashed on shape addresses
(``STEPCAFControl_Writer.cxx``, "register all MDGPRs in model"). The B-rep
records before them come out identical on every build, but the MDGPRs and
the styled items, styles and colours they pull in are numbered in a different
order each time. One unchanged multi-colour model then writes different bytes
on every build, and a check on exact bytes, such as ``seal_proof``'s, refuses
a faithful rebuild (Kyoto kit, 2026-11-29; the same address-order family as
#395).

``canonicalize_step_style_block`` rewrites only that trailing block. It sorts
the MDGPRs by a structural key that holds no tail record number, then numbers
the block again from the same first number in the order Open CASCADE's own
``AddWithRefs`` uses: each record, then the records it references, in field
order. The colours the MDGPRs share are therefore numbered by the first MDGPR
in canonical order that reaches them. Everything before the block keeps its
bytes. The records keep their content; only their numbers, their order and
the whitespace outside strings change.

Any file that does not have that structure is left exactly as written: no
MDGPR, a single one (its order is already fixed), a block whose numbers are
not consecutive, a reference to a number nobody defines, or a record before
the block that references into it.
"""

from __future__ import annotations

import hashlib
import os
import re
from pathlib import Path

_MDGPR = "MECHANICAL_DESIGN_GEOMETRIC_PRESENTATION_REPRESENTATION"
_FIRST_MDGPR_RE = re.compile(rb"^#(\d+)[ \t]*=[ \t]*" + _MDGPR.encode() + rb"\(", re.MULTILINE)
_ID_RE = re.compile(r"#(\d+)\s*=\s*", re.ASCII)
_REF_RE = re.compile(r"#(\d+)", re.ASCII)


def _statements(text: str) -> list[str] | None:
    """Split records on ``;`` outside strings, dropping whitespace outside strings."""

    statements: list[str] = []
    current: list[str] = []
    in_string = False
    for char in text:
        if in_string:
            current.append(char)
            # A doubled quote closes and reopens: the next quote reopens it.
            if char == "'":
                in_string = False
        elif char == "'":
            in_string = True
            current.append(char)
        elif char == ";":
            statements.append("".join(current))
            current = []
        elif not char.isspace():
            current.append(char)
    if in_string or "".join(current):
        return None
    return statements


def _parts(body: str) -> list[tuple[bool, str]]:
    """Split a record body into (is_string, text) runs."""

    parts: list[tuple[bool, str]] = []
    index = 0
    while index < len(body):
        if body[index] == "'":
            end = index + 1
            while True:
                end = body.index("'", end)
                if end + 1 < len(body) and body[end + 1] == "'":
                    end += 2
                    continue
                break
            parts.append((True, body[index : end + 1]))
            index = end + 1
        else:
            end = body.find("'", index)
            end = len(body) if end < 0 else end
            parts.append((False, body[index:end]))
            index = end
    return parts


def _refs(parts: list[tuple[bool, str]]) -> list[int]:
    return [int(match.group(1)) for quoted, text in parts if not quoted for match in _REF_RE.finditer(text)]


def _with_refs(parts: list[tuple[bool, str]], replace) -> str:
    return "".join(
        text if quoted else _REF_RE.sub(lambda match: replace(int(match.group(1))), text)
        for quoted, text in parts
    )


def _prefix_references(prefix: bytes, first: int) -> bool:
    """True when a record before the block may reference a block number.

    A match inside a string also counts; that only leaves the file as written.
    """

    width = len(str(first))
    for match in re.finditer(rb"#(\d{%d,})" % width, prefix):
        if int(match.group(1)) >= first:
            return True
    return False


def canonical_style_block(data: bytes) -> bytes | None:
    """Return ``data`` with its trailing MDGPR block in canonical order.

    Returns ``None`` when the file is left as written (see the module doc).
    """

    found = _FIRST_MDGPR_RE.search(data)
    if found is None:
        return None
    start = found.start()
    end = data.rfind(b"ENDSEC;")
    if end <= start:
        return None
    statements = _statements(data[start:end].decode("latin-1"))
    if statements is None:
        return None

    records: dict[int, list[tuple[bool, str]]] = {}
    order: list[int] = []
    for statement in statements:
        head = _ID_RE.match(statement)
        if head is None:
            return None
        number = int(head.group(1))
        if number in records:
            return None
        records[number] = _parts(statement[head.end() :])
        order.append(number)

    first = order[0]
    if order != list(range(first, first + len(order))):
        return None
    roots = [number for number in order if records[number][0][1].startswith(_MDGPR + "(")]
    if len(roots) < 2:
        return None
    for number in order:
        for ref in _refs(records[number]):
            if ref >= first and ref not in records:
                return None
    if _prefix_references(data[:start], first):
        return None

    keys: dict[int, str] = {}
    visiting: set[int] = set()

    def key(number: int) -> str | None:
        # Every block reference is replaced by its record's own key, so the
        # key holds the referenced prefix numbers and the literals, never a
        # block number. Identical keys mean identical subgraphs.
        cached = keys.get(number)
        if cached is not None:
            return cached
        if number in visiting:
            return None
        visiting.add(number)
        failed = False

        def child(ref: int) -> str:
            nonlocal failed
            if ref < first:
                return "#%d" % ref
            sub = key(ref)
            if sub is None:
                failed = True
                return ""
            return "{%s}" % sub

        text = _with_refs(records[number], child)
        visiting.discard(number)
        if failed:
            return None
        keys[number] = hashlib.sha256(text.encode("latin-1")).hexdigest()
        return keys[number]

    for number in order:
        if key(number) is None:
            return None

    renumbered: dict[int, int] = {}

    def visit(number: int) -> None:
        stack = [number]
        while stack:
            current = stack.pop()
            if current in renumbered:
                continue
            renumbered[current] = first + len(renumbered)
            # Children in field order, the first one numbered next.
            stack.extend(ref for ref in reversed(_refs(records[current])) if ref >= first)

    for root in sorted(roots, key=lambda number: keys[number]):
        visit(root)
    # Records no MDGPR reaches, such as metadata appended after the write,
    # follow in the order they were written.
    for number in order:
        visit(number)

    by_new = sorted(order, key=lambda number: renumbered[number])
    lines = [
        "#%d = %s;\n" % (renumbered[number], _with_refs(records[number], lambda ref: "#%d" % renumbered.get(ref, ref)))
        for number in by_new
    ]
    return data[:start] + "".join(lines).encode("latin-1") + data[end:]


def canonicalize_step_style_block(path: Path) -> bool:
    """Rewrite ``path`` with its colour block in canonical order; True if rewritten."""

    path = Path(path)
    data = path.read_bytes()
    canonical = canonical_style_block(data)
    if canonical is None or canonical == data:
        return False
    temporary = path.with_name(path.name + ".canonical.tmp")
    temporary.write_bytes(canonical)
    os.replace(temporary, path)
    return True
