# ADR 0104: A printed kit ships its sheets, its Bought Parts and its approved Manual

- **Status:** Accepted (builder, 2026-11-14), for the Amsterdam kit pilot. All
  five decisions are implemented with deterministic tests; the pilot (step 6)
  has not run.
  Each decision below says what is implemented on main and what no live run
  has exercised yet; this header is updated as each step lands.
  - Decision 2 (Bought Parts, tools and packaging billed): implemented,
    deterministic tests only; no kit has been published with it.
  - Decision 1, loose Parts only (`loose_reason`, one loose letter across
    filaments): implemented, deterministic tests only.
  - Decision 1 (Sheets) and decision 3 (the Sheet gate, `small_reason`,
    spares): implemented, deterministic tests only. No Amsterdam Sheet
    has been checked by it yet, and no printed test Sheet confirms its
    constants.
  - Decision 4 (the print layout is the Factory primary, and the
    not-printed `bodies` key fix): implemented, deterministic tests only.
    No kit layout has crossed to Factory yet, and whether Factory prints
    one layout STEP as several plates is still open.
  - The 2026-11-16 amendment (a loose Part's `spares`): implemented,
    deterministic tests only. No kit contract declares it yet.
  - The second 2026-11-16 amendment (every kit Part is one connected
    solid): implemented, deterministic tests only. No kit has re-run its
    gates under it yet.
  - Decision 5 (the owner-approved Manual sealed and shipped byte for
    byte): implemented, deterministic tests only. No Proof has sealed a
    Manual yet. `kit_manual` is an optional APPROVAL field and the schema
    stays 4, as with ADR 0105's `fit_table`.
  - The 2026-11-23 amendment (the printed-only scene is the viewer model,
    the layout ships under `parts/`, and the printed piece count is sent):
    implemented, deterministic tests only, until the Amsterdam Listing
    Update below records its live result.
  - The 2026-11-26 amendment (a kit may declare it ships no spares,
    `"spares": "none"`): implemented, deterministic tests only. Its first
    user, the New York mini-city kit, has not sealed it yet.
- **Date:** 2026-11-14
- **Amends:** ADR 0092 (what a kit prints, which Manual ships, a kit's
  Bought Parts block), ADR 0095's 2026-11-07 amendment (the Bought Parts
  block was refused for kits; the printed-only primary was powered non-kits
  only), ADR 0096 (the Approved Proof may seal an owner-approved Manual).
- **Unchanged:** every non-kit, every kit sealed without the new fields, and
  every frozen run. No existing gate is relaxed.
- **Relates to:** `docs/agents/owner-rules.md` "Assembly kits",
  `toys-spec/mini-city-organizer/amsterdam-kit/` (not in git: `cad/sheets.py`,
  `cad/audit_steps.py`, `cad/manual_build.py`, `research/MIN-PART-SIZE.md`).

## Context

The Amsterdam canal tray exists as a user-assembled kit outside Workshop: a
CAD project whose printed Parts sit on FDM sprue sheets (a frame, runners,
break-off gates and debossed part numbers), checked by the project's own
nipper-access, fragile-tip and minimum-size code, with an owner-approved
35-page Manual. The owner wants Workshop to carry such a kit from contract
to publish. A product agent mapped four gaps, each confirmed in the code:

1. **Factory refuses a kit with Bought Parts.** Factory bills every solid of
   the one primary STEP as filament. `_assert_printed_bodies_only`
   (`src/workshop/integrations/factory.py`) refuses a primary with a
   `bought_` body, a magenta body or a `not-printed.json` listing. A kit's
   `assembled.step` must carry its Bought Parts in magenta (ADR 0092
   decision 5), and the printed-only primary that removes them
   (`measure/electrical/printed.step`) is sealed only for powered non-kits:
   `draws_bought_parts` returns False for any Assembly Tree. Separately, the
   adapter reads `not-printed.json`'s `not_printed` key while `kit_tree.py`
   writes `bodies`, so that branch never fired on a real kit.
2. **A kit's Bought Parts are never billed.** `sealed_bought_lines` read the
   electrical section and the `bought-parts` block, and the block was refused
   for any kit (`bought_list.py`). So a kit bills nothing for its pins, and
   the catalogue had no nipper. The Amsterdam kit ships 7 steel pins Ø1.5, a
   glue tube and a mini nipper.
3. **Workshop has no FDM sheet.** ADR 0091's Print Sheet is paper. Each
   printed Part is gated alone in its print stance (ADR 0092 decision 11),
   but nothing lays Parts on a frame, and the owner's sheet rules (gates cut
   by nippers, fragile tips facing open space, a minimum loose-part size,
   spares for small Parts) live only in the project's code.
4. **The approved Manual cannot ship.** Make writes its own Manual from the
   tree (`kit_manual.py`), and the host binds that file's hash. The owner
   approved a different, hand-directed 35-page Manual
   (`manual/AMSTERDAM-KIT-MANUAL-standalone.pdf`). The box also ships it
   printed, with packing, and neither was billed.

## Decision

### 1. A kit may declare FDM Sheets (`assembly_tree.sheets`)

- **Term.** A **Sheet** is one printed plate of one filament: a frame of
  runners carrying printed Parts by break-off gates, each Part's id
  debossed on the runner. It is not a Print Sheet (paper, ADR 0091).
- **Contract.** A kit tree may add `sheets`, each
  `{id, filament, parts: [{id, count}]}`. A Sheet id is the filament's Part
  letter and a number (`A1`, `B2`). Each listed Part is a printed Part of
  that filament. Over all Sheets a Part's `count` is its tree total plus its
  spares, never less. A printed Part on no Sheet is a **loose Part** and
  states `loose_reason` (owner rule: a part that cannot be flat leaves the
  sheet with a written reason). A tree without `sheets` is unchanged.
- **Loose letters** (pilot finding L06, implemented). Loose Parts may share
  one Part letter across filaments, as the Amsterdam kit's T01-T15 do on
  its sheets and in its approved Manual; a letter is either wholly loose
  or wholly one filament. `loose_reason` is accepted on any kit's printed
  Part now; the rule that a Part on no Sheet needs one lands with Sheets.
- **Why not a Sheet Part and a "cut from sheet" step in the tree.** That was
  the first proposal. ADR 0092's tree holds each Part as one leaf and makes
  every step produce one Sub-assembly; a cut step would turn one leaf into
  many, which the counting, reconciliation, insertion and Manual code all
  assume cannot happen, and a Sheet has no body in `assembled.step` to
  reconcile. A Sheet is a print form of Parts, like `print_parts()` (ADR
  0092 decision 11), so it sits beside the tree, as Check Steps do. The
  Manual's "cut from the sheet" instruction is read from it.
- **Geometry.** Each Sheet is a CAD file `sheet_<id>.py` in the project
  (so in an Approved Proof's manifest) defining `sheet()`, which returns
  `{"frame": shape, "parts": [{"id", "shape", "gates": [{"shape", "x", "y",
  "d"}]}]}`: the frame with its runners and tags; every Part copy in its
  print stance at its place on the plate; and each copy's gate bars, each
  with its cut point on the Part outline and `d` = +1 (runner below) or -1
  (runner above). The name is not `*.step.py`, so cadgen never builds a
  Sheet as a project entry. The project's `sheets.py` packs and gates the
  Amsterdam sheets this way already; only its return shape is new.

### 2. A kit's Bought Parts, tools and packaging are sealed and billed (implemented)

- The `bought-parts` block (ADR 0095 amendment) is allowed in a schema 10 or
  later kit. Its parser holds it to the tree: every catalogue entry a tree
  leaf names, unless the electrical section counts it, is listed with at
  least the tree's count (more are spares); any other entry is a tool or
  consumable the tree's `materials` lists, such as the nippers and glue the
  box includes, or **packaging** (below). Self-prepared materials are
  left out of the block.
- **Packaging** (owner and leader, 2026-11-14). A kit's box also carries a
  printed Manual and its packing (small-part bags, a liner between
  sheets), and both are billed as priced extras like the pins. They are a
  new catalogue category, `packaging`, which is never a tree leaf and never
  a Manual material (the tree parser refuses both); the block names them.
- `sealed_bought_lines` bills the block as before. A kit whose tree holds
  Bought Parts but whose Wish sealed no block now bills them unpriced, by
  the tree's count, so `factory_extra_materials` refuses the publication
  instead of leaving their cost out. This is a stricter Release; it relaxes
  nothing.
- The catalogue adds `nipper-mini` (tool, 150 US cents, the owner's own
  estimate on the kit proposal page), `kit-manual-print-a5` (packaging, 120
  cents) and `kit-packing` (packaging, 50 cents), the owner's estimates of
  2026-11-14, and the kit's two pin lengths, `steel-pin-1.5x20.6` and
  `steel-pin-1.5x4.3` (fasteners, 6 cents each like the 29.5 mm pin),
  bought at length so the buyer cuts nothing (leader, 2026-11-14). All are
  unconfirmed estimates, not supplier quotes. The Amsterdam kit's extras
  are therefore 3 pins 1.5 x 20.6 and 5 pins 1.5 x 4.3 (each with one
  spare), a glue tube, a mini nipper, a printed Manual and its packing.
- The block stays out of the Proof's seed hash, so the owner can price a
  sealed kit without re-sealing its Proof.

### 3. Sheet checks are deterministic print gates in `make_round`

A new gate, `kit_sheets.py check` (beside `make_round`), runs on every
Sheet of a kit with Sheets in assembly rounds, `--print-gates-only` and
final verification; never in a component round, since a Sheet spans
Components. It also fails a missing `sheet_<id>.py` and one the contract
does not name. It ports the project's
`sheets.py` checks, which the owner reviewed on the Amsterdam sheets, with
their constants:

- **Same Parts.** The Sheet holds exactly its contract's Part copies, each
  equal in volume and area to that Part's `print_parts()` shape (so a Sheet
  cannot carry a stale Part), on the bed, in the Sheet's filament.
- **Separable.** Each Part copy is at least 2.0 mm from the frame and every
  other Part, except at its own gates, and touches at least one gate.
- **Nipper access** (owner rule "every gate must be cut with nippers"). Each
  gate's jaw keep-out, 6.0 mm to each side of its centre line and 2.0 mm
  back from the cut point, is free of every Part, the frame and the other
  gate bars, and the cut lands on a straight or convex edge across the
  bar's width.
- **Fragile tips** (same rule). A tip narrower than 1.6 mm 0.3 mm behind its
  apex, or narrowing to under 0.6 of its width 1.5 mm behind, has no gate
  within 3 mm, no Part or frame within 3 mm, and no frame or gate within
  8 mm straight ahead.
- **Minimum size** (owner rule, MIN-PART-SIZE R1), on every printed Part
  of a kit with Sheets, loose or not, from its sorted print-stance size:
  thickness at least 1.6 mm, short side at least 4 mm, long side at least
  8 mm, footprint at least 35 mm², volume at least 50 mm³. A Part states
  `small_reason` to pass under it; the gate lists every such Part, the
  receipt carries them, and a Part with one still needs every other limit.
- **Spares.** A Part whose longest side is under 15 mm has at least one
  spare on its Sheets.
- **Sheets are flat plates** (owner rule): no Part copy on a Sheet is over
  3.0 mm tall.
- **One bed** (2026-11-14): the whole Sheet, frame, gate bars and copies,
  fits within 250 x 250 mm in plan. Factory prices and ops print on a
  Bambu A1, whose bed is 256 mm; 3 mm a side stays clear. A larger Sheet is
  measured by Factory on an unbounded bed and flagged `oversize_bed`, and
  no plate prints it. The eight Amsterdam kit Sheets measure 243.9 mm at
  most, and all pass.

The ordinary print gates (`check_mesh`, `check_overhang`,
`check_thickness`) still gate each Part alone; the Sheet gate adds to them.
A failing report fails the round and `verify_project`, so it blocks Spark
Make's finalizer, and the Proof's `--print-gates-only` runs it too. The
round summary records the report as `sheets`.

### 4. A kit's Factory primary is its print layout

- Final verification (`make-round/scripts/kit_print.py layout`, after the
  Sheet gate) seals `measure/kit/print.step` for every kit: every Sheet as
  `sheet()` builds it and one copy of every printed Part on no Sheet for
  each time the toy uses it, laid apart in rows; no Bought Part. Since
  2026-11-14 (record schema 2) each Sheet is one leaf, `<Sheet>`: its
  frame, runners, tags, gate bars and copies fused into one connected
  solid, as the plate leaves the printer. Each loose copy stays its own
  leaf, `loose/<Part>#n`, its own solid. Leaves keep their filament colours.
  A Sheet that does not fuse into one connected solid fails the layout.
  `measure/kit/print.json` records the STEP's hash, the tree it was laid
  out for, each Sheet's copies, the loose copies and the leaf names.
- Why fused: Factory's slicer (panda-social-backend `internal/slicer`,
  read 2026-11-14) splits the STEP into its solids, then auto-orients and
  auto-arranges each one onto 256 mm plates. An unfused Sheet was priced
  and arranged as loose frames, gate bars and Parts, so its plates were
  not the Sheets; a gate bar too thin to slice was counted at full volume.
  Fused, each Sheet is one flat object on one plate (the One bed rule of
  decision 3 keeps it within the bed). The grams change little.
- Before Make acceptance the host (`workshop.make.kit_print`) checks, on
  the sealed bytes, that the record is for the sealed tree and names the
  sealed STEP; that its Sheets and loose copies are exactly what the tree
  gives; and that the STEP's leaves are exactly those names, so no Bought
  Part body is in it. Each Sheet leaf must be one connected solid, meaning
  one solid with one outer shell (a void inside is allowed). Each loose
  leaf must hold a solid, and loose copies of one Part must match in volume
  and area. Only a schema 2 record is accepted. The unfused schema 1
  (`<Sheet>/frame`, `<Sheet>/<Part>#n`) was current for a few hours on
  2026-11-14 and no kit run wrote it; accepting it would let any run ship
  unfused Sheets. A kit with Sheets must have a layout. A kit without
  Sheets is checked when it wrote one (current tools always do); a frozen
  run that wrote none keeps its scene. The Make receipt records it as
  `kit_print`, in the printed-only primary's shape (ADR 0095, 2026-11-07)
  plus `layout_path` and `layout_sha256`.
- The Factory adapter ships that file as the root `assembled.step`, the
  only STEP that crosses, so Factory weighs the filament the maker prints,
  frames included; the scene stays in Made. Release refuses a layout record
  whose `print.json` is not sealed. The not-printed check of
  `_assert_printed_bodies_only` now reads the kit file's real `bodies` key
  (it read `not_printed`, which the file never had) and applies when the
  scene itself would cross; the magenta and `bought_` scans still run on
  whatever crosses.

- Amendment 2026-11-17: a seeded kit's batch (ADR 0098) exports no
  per-occurrence `parts/` in the run and runs no `package-check` at the
  seal. The print layout is the only STEP a kit ships, and the host checks
  it; the scene's assembly package keeps the kit's Part names (`T01-tray`),
  which the Factory path ignores as it ignores any package it cannot read.
  The Amsterdam kit's seal failed package-check on those names.

### 5. An owner-approved Manual is sealed with the Proof and shipped

- `seal_proof.py seal --kit-manual PDF` takes the owner-approved Manual,
  copies it to `approved/kit-manual.pdf` (so it is in the seed manifest)
  and records `kit_manual: {file, sha256}`. This is an optional field and
  APPROVAL stays schema 4. The seal refuses a contract without an Assembly
  Tree, a file that is not a PDF, and a re-seal that would drop a sealed
  Manual. `validate_seed` refuses a `kit_manual` that is not that sealed
  file, or one whose contract is not a kit.
- Make still plans the Manual from the tree (`manual.json`, all of its
  coverage checks). When the seed seals a Manual, `verify_project` passes
  it to `kit_manual.py --approved PDF --approved-sha256 HEX`, which writes
  those exact bytes as `manual/manual.pdf` without drawing anything and
  records `pdf.source: "owner-approved"`; otherwise the source is
  `"generated"`. `verify_made_manual` binds the PDF to the sealed hash. It
  refuses a seeded kit whose PDF is not the approved bytes, and a Manual
  that claims the owner approved it when no seal carries one.
- Release ships `manual/manual.pdf` as today (a Made file to Factory and the
  public archive). The approved Manual pictures the Approved Proof; a seed
  deviation that changes what it shows is reported, not redrawn.

## Amendment 2026-11-16: a loose Part declares its spares

- **Problem.** A Part on a Sheet carries spares in its Sheet counts, but a
  loose Part had no way to declare any. `kit_print.py` laid out exactly
  one copy per use, so the Factory primary shipped fewer Parts than an
  approved Manual promised. The Amsterdam kit's Manual promises five loose
  spares (T09 +1, T10 +1, T11 +2, T12 +1), which is 30 loose copies, but
  the layout held 25. The spare rule of decision 3 also checked only Parts
  on Sheets.
- **Contract.** A loose Part (one with `loose_reason`) may add
  `"spares": <positive integer>`: the copies printed beyond the toy's
  total. The field is optional, and leaving it out means none. A Part
  without `loose_reason` that declares it is refused, as is a value that is
  not a positive integer (`0`, `true`, `1.0`). A Part on a Sheet keeps
  taking its spares in its Sheet counts.
- **Layout and host check.** Decision 4's loose copies of a Part are its
  tree total plus its `spares`. This is so in `kit_print.py layout`
  (`loose`, `copies`, the `loose/<Part>#n` leaves of
  `measure/kit/print.step`, and so Factory's grams and price) and in the
  host's `workshop.make.kit_print`, which refuses a record or STEP without
  the declared spares.
- **Gate.** Decision 3's spare rule now covers loose Parts the same way.
  In a kit with Sheets, a loose Part whose longest print-stance side is
  under 15 mm fails `kit_sheets.py check` unless it declares
  `spares` of at least 1. The 15 mm limit, the one-spare minimum and the
  absence of any `small_reason` exemption are those of the Sheet rule.
  A kit without Sheets is not checked, as before.
- **Unchanged.** A contract without `spares` lays out, prices and passes
  the host check exactly as before. Frozen runs keep their run-local tool
  bytes. A kit with Sheets whose loose Part is under 15 mm now needs
  `spares` before its next round or Proof passes; this is the owner's rule
  that every Part under 15 mm has a spare, not a new limit.

## Amendment 2026-11-16: every kit Part is one connected solid

- **Problem.** The Amsterdam kit's loose Part T03, the rotating main plate,
  builds as 4 disjoint solids: 3 paving bars are cut free of the plate.
  Factory splits the print STEP by solid, so it would print 3 stray bars
  that no Manual step uses. Nothing checked this. A loose copy was its own
  leaf but could hold any number of solids. A Part on a Sheet was only
  caught if its stray piece also missed every gate, through the fused-Sheet
  rule of decision 4.
- **Gate.** Each printed Part's `print_parts()` shape must be exactly one
  connected solid: one solid with one outer shell, where a void inside does
  not count. The rule applies three times:
  - `kit_sheets.py check` (decision 3) applies it, in a kit with Sheets, to
    every printed Part, loose or not. It also applies it to every copy a
    Sheet places.
  - `kit_print.py layout` (decision 4) refuses a loose Part of several
    pieces in every kit, with or without Sheets, and writes nothing.
  - The host's `workshop.make.kit_print` refuses a sealed layout whose
    `loose/<Part>#n` leaf is not one connected solid, as it already refused
    such a Sheet leaf. It formerly required only that the leaf hold a solid.

  Each failure names the Part and its piece count.
- **Unchanged.** A kit whose Parts are each one body passes as before.
  Frozen runs keep their run-local tool bytes. The host check applies on
  Make acceptance; no kit layout has been accepted or published yet.

## Amendment 2026-11-17: a snap joint

- **Problem.** The Amsterdam kit fixes each canal house to quay-main T03
  with two split-arrow clips. Their barbs catch 0.35 mm a side under a
  sleeve at Z 3.5. The owner approved this as the house's knock-proof hold.
  The rigid insertion sweep of ADR 0092 decision 8 cannot pass a barb: at
  `kit_tree --final`, steps S72 to S74 fail with 0.82 mm3 at the first
  sample above the seat. The seated pose is clear. No joint kind
  (peg-socket, tab-slot, pin-hinge, foam-tape, glue) described a snap.
- **Contract.** A new joint kind, `snap`. A snap step names its snap:
  `{"part", "catch", "catch_mm", "region_mm"?}`.
  - `part` is the printed Part that carries the barb. It is a leaf of
    exactly one later input, never of the base, and that input's direction
    lies along one axis of the assembly frame.
  - `catch` is the printed Part the barb clicks past. It is a leaf of the
    base or of an input before the snapping one.
  - `catch_mm` is the barb's catch a side, above 0 and at most
    `MAX_SNAP_CATCH_MM` = 1.0 mm.
  - `region_mm` is optional: a box in the assembly frame where the overlap
    must lie.

  The host's contract parser refuses a field on any other joint, a missing
  or malformed snap, and a deeper catch.
- **Gate.** Each copy of the snapping input is checked by `kit_tree.py` in
  every scope that sweeps it: component rounds, assembly rounds and
  `--final`.
  - Its bodies are swept as before against everything already assembled
    except the catch, at 0.001 mm3.
  - Its bodies other than the snapping Part are swept against the catch at
    0.001 mm3.
  - The snapping Part's overlap with the catch is measured as solids at
    every sample, from the seat outward. Each solid's axis-aligned extent
    across the direction, its smaller side, is its depth. Each depth must
    be at most `catch_mm` (plus 0.001 mm of float noise), and each solid
    must lie inside `region_mm` when it is given. An axis-aligned box never
    reads a barb shallower than it is.
  - At the seat the pair must overlap no more than 0.001 mm3: the barb
    sits clear under its catch.
  - A declared snap whose pair never overlaps on the way in fails as no
    snap. The exemption cannot be declared where nothing needs it.

  Each pass is recorded in the report's `snaps` with its depth, overlap,
  overlapping samples and seated volume. `inspect interfere` (2026-11-16)
  is unchanged.
- **Host.** Before Make is accepted, `workshop.make.kit_tree.check_snaps`
  reads the final report without geometry. It requires:
  - one record for every copy of every snap step across Components, for
    the sealed Part, catch, depth and region;
  - each record passed, overlapped at least once, reached no deeper than
    the catch, and had a clear seat;
  - no record for a step that declares no snap.

  A snap wholly inside one Component is checked in that Component's rounds
  and is not in the final report, like any other step there.
- **Unchanged.** Every other joint and every contract without `snap` is
  swept exactly as before. Frozen runs keep their run-local tool bytes.
  Implemented and tested on deterministic fakes and one build123d probe;
  not yet run on a live kit seal.

## Amendment 2026-11-17 (later): several snap pairs, barb ramps, and a failed union

- **Problem.** The Miami Deco kit is the second kit with snaps. Its
  `kit_tree --final` failed 11 times with no visible defect:
  - The phone hotel snaps in on two keels, Q11 and Q12, and the pool hotel
    on two walls, A06 and A07. Each barb catches T01-tray, but a step could
    declare only one pair, so the second barb of each still blocked.
  - The barbs' 60 degree ramps, at the seat inside the declared region,
    read as non-parallel joints, four per step.
  - At the kiosk seat, the union of the moving group had an inconsistent
    volume. The drum and its stripe touch with no overlap, yet OCCT's fuse
    of the two came out 2.5 mm3 larger than their sum. Nothing could be
    swept.

  The owner approved all three changes on 2026-11-17.
- **Contract.** A snap step's `snap` is one pair, as before, or a
  non-empty list of pairs, each `{"part", "catch", "catch_mm",
  "region_mm"?}` with every rule of the single pair. A list may not name
  the same (part, catch) twice. The single-object form is unchanged.
- **Gate.** Every pair is checked like the single snap: its catch depth,
  its region, overlap somewhere on the way in, and a seat of 0.001 mm3 or
  less. Each pair is recorded in `snaps`, with id suffix `.snap` for a lone
  pair and `.snap1`, `.snap2`, and so on for a list. Every moving body is
  swept at 0.001 mm3 against every catch it is not declared to snap into.
  That includes a snapping Part against another pair's catch, and every
  other assembled Part, as before.
- **Barb ramps.** A flat face of a pair's snapping Part is exempt from the
  non-parallel joint check when both of these hold:
  - its bounding box lies wholly inside that pair's `region_mm` (plus
    0.001 mm);
  - it mates a face of that pair's catch.

  Such a face is recorded in the pair's `ramp_faces`. A pair without
  `region_mm` exempts nothing. Faces of other Parts, faces against other
  Parts, and faces reaching outside the region are judged as before.
- **Failed union.** When the moving group's solids cannot be fused into one
  material, the sweep falls back to one solid at a time. This covers an
  invalid union and a volume that is non-finite, negative or inconsistent
  (`check_motion.rigid_material` raises). Each solid is swept against every
  obstacle, held to the overlap limit divided by the number of solids.
  A solid's overlap with an obstacle is at least its share of the union's
  overlap, so the fallback passes nothing the fused sweep would refuse. Each
  fallback is recorded in the report's `fallbacks`, with the reason, the
  solid count, the limit per solid and the outcome.
- **Host.** `check_snaps` requires one record per copy for every declared
  pair across Components, matched by step, part and catch. It refuses a
  record for a pair the sealed tree does not declare.
- **Unchanged.** A contract with one snap object, and every other joint,
  are checked exactly as before. Frozen runs keep their run-local tool
  bytes. Implemented and tested on deterministic fakes and build123d boxes.

## Amendment 2026-11-19: press inputs and seat faces

- **Problem.** The Miami Deco kit's sealed Proof failed its per-Component
  tree steps in every Make component round. ADR 0098's 2026-11-18
  amendment makes the seal run those steps. Two groups of failures were
  no defects:
  - Press ribs: lounger tabs, umbrella canopies, palms, shrubs and the
    dish. Ribs 0.05 mm a side bite their sockets by design. The sweep read
    them as 0.085 to 1.37 mm3 of collision at the first step out of the
    seat.
  - Seat faces: the pen band and eyebrows, phone ledge ribs, front roof,
    bands and pool bay halves. Each slanted flat face (45 to 75 degrees),
    or round face whose axis is across the direction, rests on its stop.
    `nonparallel` judged them as non-parallel joints, though each sweep
    was clean.

  The owner approved both rules on 2026-11-19.
- **(d) Press input.** A moving input of a `peg-socket`, `tab-slot` or
  `pin-hinge` step may declare `press_mm`, above 0 and at most 0.1: its
  ribs' bite a side.
  - Its insertion sweep uses the Part offset inward by `press_mm`
    (`CadGeometry.pressed`, build123d `offset`). The 0.001 mm3 limit is
    unchanged.
  - A Part the kernel cannot offset into one valid, smaller solid is
    refused.
  - The condition carries `press_mm`, and each press is recorded in the
    report's `presses`.
- **(e) Seat face.** A flat joint face at an angle to the direction, or a
  round face whose axis is off it, is accepted only as a seat face. Both
  of these must hold:
  - the input's outward normal has n.d > 0 at each of 5 x 5 sample points
    over the face's parameter range. The face leads into its stop and parts
    from it as the input backs out;
  - the input's sweep is clean.

  A face the kernel cannot read is no seat. Each seat is recorded in the
  report's `seats`.
- **Evidence.** On the sealed Miami Proof, each failing case was rerun with
  the input shifted 0.3 mm sideways. That is a real collision, and every one
  still fails:
  - under (d): the shrunk lounger fails at 0.757 mm3, the canopy at 0.879,
    the palms at 10.5 and the dish at 0.175;
  - under (e): the pen band fails at 1.84 mm3, the ledge rib at 0.151, the
    bay half at 0.725 and a band at 0.089.

  The tests (`tests/make/test_kit_tree_press_seat.py`, real build123d
  solids) cover these cases:
  - a press and a seat each shifted 0.3 mm sideways fail;
  - a bite deeper than the declared press fails;
  - a seat whose sweep is blocked fails;
  - a face that does not lead into its stop, and a whole rod, fail.
- **Unchanged.** Every input without `press_mm`, and every parallel joint,
  is checked exactly as before. The rules do not clear these failures,
  which the design fixes instead:
  - overlaps a shrink does not remove;
  - faces with n.d at or below 0;
  - simultaneous moves.

  Frozen runs keep their run-local tool bytes.

## Amendment 2026-11-19 (later): a joint's faces face each other

Owner decision 2026-11-19 (rule h). The non-parallel check paired any two
parallel faces of one kind within 0.3 mm, judging by `abs(n.m)`. So it also
paired faces of neighbouring Parts that face the same way: one flush surface
running across a seam, such as a sloped roof continued by the next plate, a
riser's face beside the ledge it meets, or a drawer front flush with the
drum's outer wall. It also paired opposed faces that meet only along an edge.
Neither is a joint. Nothing slides on such a pair, and a real collision
between those Parts is the sweep's to find.

A pair is now a joint only when its faces face each other. Some sample point
of the input's face (5 x 5 over its parameter range) lies on that face and
within 0.3 mm of the other face, its foot on the other face's surface lies
inside that face, and the two outward normals there are opposed (n.m < 0). A
pair the kernel cannot read is judged as before. Nothing else changes: the
0.001 mm3 sweep, the 2 degree parallel tolerance, seat faces and snap ramps.

Evidence (Miami Deco Build Kit Proof, `kit_tree --component`): a riser, a back
rest, a roof and a drawer front were flagged only on such pairs. The same Part
shifted 0.3 mm sideways still fails its sweep, by 0.30, 0.276, 0.247 and
46.93 mm3. The tests run on real build123d solids
(`tests/make/test_kit_tree_facing.py`):

- a slope flush across a seam passes;
- the same Part shifted 0.3 mm into its neighbour fails;
- a slope facing its mate is still judged;
- opposed, same-facing and edge-only flat faces, a peg and its bore, and two
  flush drums are each classified.

## Amendment 2026-11-19 (later): the tilt hold and walls before the base

Two owner rules in `docs/agents/owner-rules.md` "Assembly kits" were checked
only by eye. The Amsterdam kit's trees and houses fell over when the owner
bumped the tray, and its first pen tower order slid a wall between two fixed
walls. Amsterdam's per-toy `hold_check.py` measured the first by hand. The
kit tree gate now checks both deterministically. The wall order is checked
in the Component or assembly round that owns the step. The tilt hold is
checked where the whole toy is built.

- **(i) Tilt hold.** A unit is each copy of a moving input of a `peg-socket`,
  `tab-slot`, `pin-hinge` or `snap` step whose direction lies within 45
  degrees of -Z, so the input is set down from above. Its host is every
  other body of the finished toy, so a part that a later step clamps is held
  by that part. The check covers every step, Component-internal ones
  included. It runs in assembly rounds and final verification, and never in
  a component round, which cannot see a clamp from another Component.
  `glue` and `foam-tape` steps hold by adhesive, so they are no unit.
  `CadGeometry.hold` measures, in the assembly frame with +Z up:
  - the bearing level: the highest downward flat face of the unit (normal Z
    at most -0.5, area at least 0.5 mm2) within 0.06 mm of the host, or of
    the toy's lowest level, the table it stands on. The footprint is the
    plan bounds of those faces. A unit that rests on no face tips at 0;
  - H, the height above that level, and d, the reach below it;
  - per way (+X, -X, +Y, -Y), the tip: the tilt at which the centre of
    mass passes the footprint's edge;
  - lift: whether a 0.3 mm lift meets the host by more than 0.002 mm3
    beyond the seat's own overlap, as a snap or detent would;
  - per way, slide: whether a 0.3 mm push that way does;
  - per way, catch: the least of 1, 2 and 3 degrees, turned about that
    footprint edge with the far side lifting, at which it does.

  The unit stays at a 45 degree tray tilt when its lift is held. Otherwise
  every way must either tip at 45 degrees or more, or catch within 3 degrees
  with its slide held. Only what this verdict needs is measured, and the
  rest is recorded as null:
  - a unit that tips at 45 degrees or more every way moves nothing;
  - otherwise the lift is measured, and a held lift ends it;
  - each way that tips sooner has its slide measured, and its catch only
    when the slide is held: first at 3 degrees, then down the samples.

  The cost is at most 18 measures a unit. Each measure moves only the
  unit's bodies within reach of the host, and only against the host bodies
  within reach of them. A unit that does not stay fails the round with its
  H, d and failing ways. Every unit is recorded in the report's `holds`.
- **(j) Walls before the base.** A wall is a printed plate Part: its smallest
  bounding extent is at most 3.5 mm and under a third of the next. It counts
  as set on a base when it is placed as a leaf input of its own, standing
  across an earlier printed Part (the base's thin axis differs from the
  wall's) within 0.3 mm. A wall goes in between parts already fixed when it
  touches two walls set on the same base before it that flank it. They
  stand on opposite sides of it across its direction, each one's centre
  outside the wall's own extent on that axis, and each runs alongside it for
  at least half its length along that direction. The round fails with
  the steps and the walls that meet it: "join these walls to each other
  first, then set them on <base>". It is recorded in `wall_orders`. Several
  wall cases pass:
  - one wall alone, or two walls meeting in a corner;
  - a plate set on the tops of walls, such as a floor or a lid;
  - walls that do not touch each other;
  - walls joined as a Sub-assembly and then set on the base, since a
    Sub-assembly input is no wall.
- **Evidence.** `tests/make/test_kit_tree_hold_walls.py` runs on real
  build123d solids. A 40 mm column on a 4 mm peg 0.1 mm loose a side gives
  three results:
  - 1 mm deep, it falls: tip 14 degrees, no catch by 3 degrees;
  - 6 mm deep, it stays: catch at 2 degrees, slide held;
  - with a ring under the base that a lift meets, it stays.

  A low wide block stays by its 45 degree-plus tip angle. A box of four walls
  pressed onto a base one at a time fails, and so do the same walls in one
  step. The same walls joined first and then set on the base pass. A shelf
  slid down between two fixed sides fails, and the same shelf set on their
  tops passes. On the approved Amsterdam Canal Proof, all 58 units stay at
  45 degrees, measured in 135 s, and no wall order fails. On the Miami Deco
  Proof, all 51 units stay, in 73 s, counting the plaza that rests on the
  table. Its hut walls fail rule j: four walls are each set on the deck, the
  last between fixed ones. That is a real order to fix in its tree. The first
  draft of rule j flagged the Amsterdam phone house's first floor. That floor
  spans its six walls and drops 1.9 mm onto their top tabs. The flank test
  above clears it.
- **Unchanged.** Every existing sweep, press, seat, snap and joint face rule.
  Backends without `hold` or `touching`, which are only the deterministic
  test fakes, measure nothing. The 45 degree, 3 degree and 0.3 mm values are
  the Amsterdam prototype's. Frozen runs keep their run-local tool bytes.

## Amendment 2026-11-19 (later): a press Part the kernel cannot offset

Superseded by the 2026-11-27 amendment (#392): both sides are now always
checked, and the obstacles never stand in for the Part.

- **Problem.** The Miami Deco kit's boardwalk presses its three peg holes'
  crush ribs, 0.05 mm a side, onto the tray's pegs. Its `press_mm` sweep
  was refused because build123d's `offset` cannot shrink the 613-face
  Part, nor even the bare 450-face solid it is built from. The step could
  not pass at all, however exact the fit.
- **Rule.** When the kernel cannot offset a press input's Part, each
  obstacle is shrunk instead. It is cropped to the box round every pose of
  the sweep (`crop_to_sweep`) and offset inward by the same `press_mm`,
  joined by intersection (`CadGeometry.pressed_obstacles`). The unchanged
  Part then sweeps against those obstacles at the unchanged 0.001 mm3
  limit. Either way, an interference no deeper than the press is cleared,
  whichever side shrinks:
  - an arc join would round a socket's inner corners and put material back
    where the Part's square corners sit, so the join is by intersection;
    where the kernel refuses that join, the arc join is taken, which leaves
    more material and so is never looser;
  - a crop's own cut faces lie the crop's 1 mm margin beyond every pose, so
    their offset reaches none.

  The condition records `press_offset: "obstacles"`, and its `presses` row
  records `offset: "obstacles"`, where the Part's own offset records
  `"input"`. A step where neither offset can be made is still refused.
- **Evidence.** `tests/make/test_kit_tree_press_seat.py` makes the Part's
  own offset refuse. The shrunk socket passes the 4.1 mm peg in its 4.0 mm
  socket at a 0.06 press. The same peg shifted 0.3 mm sideways fails, and a
  4.4 mm peg fails. Refusing both offsets is still refused. With the
  intersection join refused, the arc join still fails the square peg and
  passes a round one. On the Miami tray, cropped to the boardwalk's sweep,
  the obstacle is 25 faces and offsets cleanly; the whole 386-face tray
  does not. The boardwalk's step then passes its component round.
- **Unchanged.** Every Part the kernel can offset is swept exactly as
  before, and so is every input without `press_mm`.

## Amendment 2026-11-23: the viewer shows the assembled kit; the layout is priced under `parts/`

- **Problem.** Decision 4 shipped the print layout as the root
  `assembled.step`, the only STEP. The shop's 3D viewer loads the design's
  primary STEP, so the Amsterdam listing showed nine flat Sheets and the
  loose Parts laid out in rows, not the canal it builds. The joinery house
  listing shows its assembled model with a pieces file beside it: a root
  scene and one STEP under a parts directory.
- **Factory's rules this relies on** (panda-social-backend origin/main
  `2a00b3d`, read 2026-11-23). The slicer (`internal/slicer/tree.go`)
  prices only the shallowest `parts/` or `*_parts/` directory when one
  exists and drops the `assembled.*` roll-up. The importer
  (`services/import_extract.go`, `detectPrimaryByExt`) ranks any file
  stemmed `assembled` or `asm` first as the primary, wherever it sits, so
  no `parts/` file may be named so. A version import without
  `piece_count` drops an earlier declared count (`services/import_version.go`).
- **Rule.**
  - Final verification's `kit_print.py layout` also writes
    `measure/kit/scene.step`: the toy's assembly STEP without exactly the
    leaves `measure/not-printed.json` lists (`bought_model.py
    write_printed_only` with a name predicate). A Part the scene holds
    once may be listed with its `#1`; a listed body that is not exactly
    one leaf fails the layout. A group whose every leaf is listed goes
    with them, so no empty group is left as a body. `print.json` records it under
    `printed_scene` (`step`, `sha256`, `scene`, `scene_sha256`,
    `removed`). Final verification does not count it as a stray STEP while
    `print.json` names its exact bytes.
  - The STEP is sealed by Make and checked by the host, not derived at
    Release. Open CASCADE writes a scene's colour entities in a
    pointer-dependent order, so a host-side cut gives other bytes on every
    run, and the Listing Update's preview and confirm must bind the same
    primary.
  - Before Make acceptance the host (`workshop.make.kit_print`) checks that
    the record was cut from the sealed `assembled.step`, removed exactly
    the sealed tree's not-printed bodies, and is sealed with its hash. It
    also checks that the file holds exactly every other scene leaf, each
    with the scene's volume and area (`check_printed_scene`). The Make
    record then adds `printed_scene_path`, `printed_scene_sha256` and
    `pieces`: every printed Part as many times as the toy uses it, spares
    left out.
  - The Factory adapter ships that scene as the root `assembled.step`, the
    primary the viewer shows, and the print layout byte for byte as
    `parts/kit-print.step`, the one set Factory prices. The handoff check
    requires exactly those two STEPs, with the layout bound by hash in the
    product facts' `print_layout`. The magenta and `bought_` scans read
    both files. The manual is unchanged. The first import and every
    Listing Update send `piece_count`, bound in the ledger intent and the
    Listing Update's confirmation code. The receipt records what Factory
    reads back; no gate depends on it.
- **Not in Workshop.** The listing's hero pill ("153 Pieces | Advanced
  Level | Building Instructions" on the joinery house) is hand-written in
  the design's `landing_page_ref` HTML (`lp-kit-1117`). It is not drawn
  from `piece_count` or `manual_ref`, so a kit gains it only when that
  page is edited.
- **Unchanged.** A kit record without `printed_scene` (every run made
  before this amendment) keeps decision 4's single layout primary, and so
  does every non-kit. No gate is relaxed: the layout is still the exact
  sealed file and still the only thing Factory weighs.

## Amendment 2026-11-26: a kit may ship no spares

- **Problem.** Decision 3 and the 2026-11-16 amendment ask one spare of
  every printed Part under 15 mm. The New York mini-city kit has hundreds of
  tiny Parts: spares would nearly double the kit, its plates and its price.
  The owner decided (2026-11-26) that such a kit may ship none.
- **Contract.** `assembly_tree` may add `"spares": "none"`, its only
  value, meaning the kit ships no spare piece. It is set only with the
  owner's approval (owner rule "Minimum loose part size"). With it, no
  printed Part may declare `spares` and no Sheet may carry more copies of a
  Part than the toy uses: either is refused as inconsistent, so the kit
  truly ships none. Any other value is refused.
- **Gate.** `kit_sheets.py check` asks no spare of a kit that declares it,
  and fails a Part that still declares `spares` or that its Sheets carry
  beyond the toy's count. Its report adds `"spares": "none"`. The size,
  one-solid, flat-plate, bed, separation, nipper and fragile-tip rules are
  unchanged and still apply to every Part.
- **Record and receipt.** `kit_print.py layout` writes `"spares": "none"`
  into `measure/kit/print.json`; the host's `workshop.make.kit_print`
  refuses a record that states it when the sealed tree does not, or omits
  it when the tree does, refuses a declared-none tree with any spare copy,
  and carries `"spares": "none"` into the Make receipt's `kit_print` check.
  `kit_manual.py` writes `"spares": "none"` into `manual/manual.json` and
  prints "This kit has no spare parts" on the front page; the host's
  Manual check holds the report to the tree the same way and carries the
  field into the receipt's `kit_manual` check. The generated Manual never
  drew spare marks, so there is no `+` legend to drop. An owner-approved
  Manual (decision 5) ships its own bytes as before.
- **Unchanged.** A tree without `spares` parses, gates, lays out, writes
  its Manual and passes the host checks byte for byte as before. The Bought
  Parts block may still list more Bought Parts than the tree holds; this
  amendment concerns printed pieces only. Frozen runs keep their run-local
  tool bytes.

## Amendment 2026-11-26 (later): a press offset round its overlaps

- **Problem.** The Kyoto Gion Canal kit declares `press_mm: 0.1` on 63
  inputs. In its component round every one was refused: build123d's
  `offset` returns a null shape or an offset error for the Part (an
  abutment of 74 faces, a cherry trunk of 278, a roof, a gravel bed) and
  also for its obstacles cropped to the sweep (the path, the tray). Miami's
  simpler Parts passed. The fits themselves are sound: on the bridge
  abutment the deepest rib bites about 0.035 mm.
- **Rule.** When neither the Part nor its obstacles can be offset whole,
  the Part is offset only round where it can bite
  (`CadGeometry.pressed_local`):
  1. At every pose the sweep samples (the same `steps` and `translation`),
     the Part's overlap with each obstacle is measured by a boolean common.
  2. Each overlap's box, taken back into the Part's own frame, is a window.
     A box inside another drops. A box longer than 8 mm on a side is split
     into tiles that cover it.
  3. Each window is grown by a margin M > `press_mm` (`press_mm` + 0.3 mm,
     else + 0.15, else + 0.6). The Part is cut to it, and each cut solid is
     offset inward by `press_mm`. Where the kernel cannot offset a cut
     either (Kyoto's crops are small flat solids with features 0.05 to
     0.1 mm thin, which the press removes whole and the offset cannot), the
     cut is shrunk by booleans instead (`CadGeometry.eroded`): its common
     with copies of itself moved `press_mm` along each of its face normals,
     both ways, plus nine sampled normals of each curved face, one per
     10 degree cone. A point survives only if every point `press_mm` from
     it along those directions is in the cut; the arc offset keeps it only
     if every point within `press_mm` is. So this keeps everything the
     offset keeps: on a flat face it is the offset, and beside a concave
     edge or a curved face it keeps a little more, which can only fail
     more. A common the kernel reports as not done, a result that is not a
     valid solid no larger than the cut, or a result missing any point of
     a 6 x 6 x 6 grid that lies deeper than `press_mm` + 0.001 in the cut
     (a boolean silently dropping material, which would loosen the gate)
     is a refusal. The result's split faces are merged
     (`ShapeUpgrade_UnifySameDomain`, as build123d's own booleans do)
     before that check.
  4. The rest of the Part, outside every window, is kept unshrunk.
  5. The shrunk windows and the unshrunk rest sweep together against the
     unchanged obstacles at the unchanged 0.001 mm3 limit. Where the
     kernel cannot sweep them as one (its common returns invalid
     geometry), they sweep solid by solid, each held to the limit over the
     number of solids, as a group whose union fails already does
     (`_sweep_each`): a union's overlap is at most the sum of its solids',
     so this is never looser, and it is recorded in `fallbacks`.

  Why this is the same gate. A point of an overlap lies at least M from
  its window's cut faces. So it is deeper than `press_mm` inside the cut
  exactly when it is deeper than `press_mm` inside the whole Part. The
  windows' offsets therefore overlap the obstacles exactly where the whole
  Part's offset would, at every sampled pose, and hold nothing the whole
  offset does not. The rest sweeps unshrunk: it overlaps nothing, and were
  an overlap missed it would fail there rather than pass.

  A bite deeper than `press_mm`, a sideways slip, or a collision anywhere
  else on the Part fails exactly as before. The rule is the input offset's
  own: an overlap no deeper than `press_mm` passes wherever it lies, as it
  always has. Seated contact at the seat is judged as before. An overlap
  the kernel cannot measure, a window it cannot cut or offset at any
  margin, by offset or by booleans, or a rest it cannot cut is a refusal,
  never a pass. The condition records `press_offset: "local"`,
  `press_windows` and, when booleans shrank a cut, `press_eroded` (how
  many cuts), and its
  `presses` row records `offset: "local"`.
- **Order.** The input's own offset first, then the obstacles' (2026-11-19,
  press obstacles; superseded 2026-11-27, below), then the windows. A Part the kernel can offset whole is
  swept exactly as before and never reaches the windows.
- **Evidence.** `tests/make/test_kit_tree_press_seat.py`:
  - A peg with a name embossed on its top, which the kernel itself cannot
    offset (a null shape, as in Kyoto), passes a 0.05 mm rib bite in a
    4.0 mm socket at `press_mm` 0.06.
  - Fails: a 0.3 mm bite a side, a 0.3 mm sideways shift, and an arm 5 mm
    off the socket that ploughs 1 mm into the base.
  - With every offset refused, the same peg passes by booleans; the
    0.3 mm bite, the sideways shift and the arm still fail by booleans.
  - The boolean shrink of a box equals the arc offset; for an L-shape, a
    cylinder and a filleted box nothing of the arc offset is missing.
  - Refused: no shrink anywhere, a boolean the kernel reports not done, and
    a boolean that silently returns nothing (caught by the grid check).
  - Windows the kernel cannot sweep as one pass solid by solid at half
    the limit each, a biting piece still fails, and no other group takes
    that path.
  - A plain peg never reaches the windows.
  - Where the whole offset can be made, the windows give the same verdict
    and overlap at depths 0.03, 0.06 and 0.12.

  On the Kyoto bridge abutment, at depths 0.01 to 0.04, the whole offset and
  the windows gave identical verdicts and overlaps (0.007218, 0.004124 and
  0.001869 mm3, then clear). On the whole Kyoto component round, the
  windows alone left 42 press inputs refused: the kernel could not offset
  their small flat cuts either. Rerun on the 38 steps holding them, with
  the boolean shrink and the solid-by-solid sweep, 52 of their 53 press
  inputs pass (41 by windows, 40 of which needed the boolean shrink on at
  least one cut; 2 by obstacles; 8 by the whole offset, which the kernel
  makes on some runs and not others; and S103's second lantern hat once
  its pieces swept one by one). The one left, S131 in S145, offsets whole
  and still collides 0.549 mm3 with the annex end wall at step 47 of 244:
  a real collision, not a press. Kyoto's other blocked inputs and its
  non-parallel joints are outside this amendment.
- **Unchanged.** Every input without `press_mm`, and every Part or
  obstacle set the kernel can offset whole.

## Amendment 2026-11-27: a press is held on both sides (#392)

- **Problem.** Shrinking a Part inward by `press_mm` removes every feature
  thinner than 2 x `press_mm`. A crush rib that narrow vanished before the
  sweep and passed however deep it bit: a 0.19 mm rib biting 1.0 mm into a
  socket passed at `press_mm` 0.1. Its overlap reached 0.917 mm into the
  socket but only 0.079 mm into the Part. A thin socket rib vanished the
  same way on the obstacles path. The rule meant "a bite no deeper than
  `press_mm` passes"; the gate checked only one side of it.
- **Rule.** A press passes only if both sweeps clear the unchanged
  0.001 mm3 limit:
  1. the Part shrunk by `press_mm` against its real obstacles: the whole
     offset, else the windows round its overlaps (2026-11-26);
  2. the real Part against its obstacles, each cropped to the sweep
     (`crop_to_sweep`) and shrunk by `press_mm`
     (`CadGeometry.shrunk_obstacles`). Each obstacle takes the intersection
     join, else the windows round its overlaps with the motion reversed,
     whose cuts shrink by the same sharp join, else by booleans.

  The second sweep runs only when the first passes, as its own condition
  `<id>.obstacles-pressed` with `press_offset: "obstacles"` or
  `"obstacles-local"`, appended to the sequence with its own result. The
  `presses` row records `obstacles: "offset"`, `"local"` or null. A side
  the kernel cannot shrink is a refusal. A thin rib on the Part now bites
  deeper than `press_mm` into the shrunk obstacle and fails the second
  sweep; a thin socket rib fails the first.
- **Why the sharp join on the obstacle side.** An honest square peg a
  little oversize bites a square socket's inner corners by about 1.41
  times its face bite. An arc join, or an exact ball erosion, rounds those
  corners and fails it. The intersection join keeps them square, so a fit
  that bites each face no deeper than `press_mm` passes, as it did before.
  The arc join of the 2026-11-19 substitute is gone with it.
- **The boolean shrink grows.** Besides each flat face normal, it now moves
  the cut along the bisector of every two non-parallel flat faces that
  share an edge, both ways. Face normals alone kept a `press_mm` square
  along a concave edge, which put a socket's corner back. The shrink still
  keeps everything the arc offset keeps, so it can only fail more.
- **A shrink must lie inside its body.** On Kyoto's S11 the kernel's
  sharp offset of the kerb, cropped to the cherry trunk's sweep, was a
  valid solid smaller than the kerb, yet 106.7 mm3 of it lay outside the
  kerb: it filled the hole the trunk goes into. The trunk then "bit"
  55.9 mm3 into a shrunk kerb while it overlaps the real kerb by only
  0.088 mm3. An offset is now taken only when it is one valid solid,
  smaller than its body and with at most `PRESS_INSIDE_MM3` (1e-5 mm3)
  outside it; otherwise the next shrink is tried (the arc join, then the
  windows, then booleans). This applies to every press offset, the Part's
  and its obstacles', and can only refuse a shrink, never loosen one.
- **A kernel crash is a refused offset.** The intersection join crashed
  the whole process (a segfault inside OCCT's offset) on one of Kyoto
  S13's obstacles, which no exception handler can catch. That join now
  runs in a forked child (`_isolated_offset`), returning its solid as
  BREP. A child that crashes or fails, or is still running after
  `PRESS_OFFSET_SECONDS` (120 s; on one of Kyoto S61's obstacles the
  join ran for half an hour), is a refused offset, and the stricter arc
  join is taken. The parent waits on the child, so a round
  still computes on one thread at a time.
- **A group the kernel cannot sweep as one.** The second sweep takes the
  same solid-by-solid fallback as the windows' (`_sweep_each`, each solid
  held to the limit over the number of solids, never looser), when its
  moving group has several solids and the kernel returns invalid
  geometry (Kyoto S103's second lantern hat). A second sweep that is
  neither a pass nor a fail is reported as a press that cannot be
  checked and is refused, never as a bite.
- **Superseded.** The 2026-11-19 (later) rule, which swept the unshrunk
  Part against shrunk obstacles *instead of* shrinking the Part, is
  replaced: both sides are now always checked, and
  `CadGeometry.pressed_obstacles` is gone. The order is now the Part's
  whole offset, then its windows. `press_offset: "obstacles"` names only
  the second condition.
- **Remaining gap.** A thin rib biting a thin fin, both narrower than
  2 x `press_mm`, vanishes on both sides. Catching it needs a direct
  depth measurement, which this amendment does not add.
- **Evidence.** `tests/make/test_kit_tree_press_seat.py`
  (`PressTwoSidedTest`): a 4.0 mm peg in a 4.0 mm socket with four ribs
  5 mm long, `press_mm` 0.1. Ribs 0.19 x 1.0, 0.15 x 0.3 and 0.19 x 0.3
  now fail on the second sweep; 0.25 x 0.3 still fails on the first;
  0.5 x 0.1, 0.5 x 0.08, 0.19 x 0.1 and 0.3 x 0.05 still pass. A 0.19 mm
  socket rib biting 1.0 fails and one biting 0.1 passes. An obstacle side
  that cannot be shrunk is refused. The square 4.1 mm peg at 0.06 still
  passes, a 0.3 mm shift and a 4.4 mm peg still fail, and the boolean
  shrink clears a socket's inner corner. A sharp join that fills the
  socket, crashes or never finishes falls back to the arc join, where an
  honest peg still passes and the 0.19 x 1.0 rib still fails. A group
  against its obstacles' shrink sweeps solid by solid where the kernel
  cannot sweep it as one, and an obstacle sweep the kernel cannot run is
  refused, never reported as a bite.
- **Kits.** Each kit's component round was run in full, with this rule,
  on a copy of its Proof (`kit_tree --component`, 1 thread):
  - **Miami Deco:** 58 of 58 press insertions pass, as before (57 by the
    Part's whole offset and 1 by windows; the obstacle side shrunk whole
    on 52 and by windows on 6).
  - **Kyoto Gion Canal:** 128 press insertions (39 by the Part's whole
    offset, 89 by windows; the obstacle side shrunk whole on 33 and by
    windows on 95). No press that passes on main fails. S103's second
    lantern hat first stopped on the kernel's invalid geometry and passes
    with the solid-by-solid fallback above.
  - **S28 (S24-back-wall), which fails on main, now passes.** On main the
    Part could not be offset, so its obstacles were shrunk instead, and
    the kernel's intersection join of the L29 plinth left 85.3 mm3
    outside the real plinth. The wall overlaps the real plinth by 0.89,
    0.44 and 0.09 mm3 at steps 0 to 2, but the false shrink by 65.8, 39.9
    and 14.0 mm3. So that was a false failure of the gate, not a bad
    joint.
  - S145's S131, the collision recorded on 2026-11-26, passes on main too
    on the current Proof, which has changed since.
- **Unchanged.** Every input without `press_mm`, the 0.001 mm3 limit,
  seated contact at the seat, and the refusal of anything the kernel
  cannot shrink.

## Amendment 2026-11-27 (later): a tree check's time follows its kit, and an offset is made once (#394)

- **Problem.** A kit Component's tree check had a flat time limit:
  - one hour as a seal `tree:<Component>` step;
  - `FULL_TIMEOUT_SECONDS` (1800 s) as a component round's tree job;
  - the 600 s geometry budget under final verification.

  The two-sided press (#392) sweeps every press insertion twice, against
  solids shrunk on both sides. Kyoto's Gion Canal tree has 188 insertions,
  128 of them presses. Its check then took about 13,800 s at one thread
  (about 6,600 s before). A tree that passes would therefore time out in
  the preflight, the seal and the run's component round.
- **Rule: the time follows the load.** `kit_tree.tree_load` counts:
  - the insertions a check sweeps: each copy of each swept step's moving
    inputs, in its scope;
  - the press insertions among them.

  Its time is `tree_seconds` = `TREE_MIN_S` + `TREE_INSERTION_S` per
  insertion + `TREE_PRESS_S` per press insertion: 3600 s + 30 s + 180 s. Where it
  applies:
  - **The seal's `tree:<Component>` step:** that time plus the report
    margin, never less than the preflight layer's hour.
  - **A kit Component's seeded component step:** adds it to its own
    deadline.
  - **make_round's tree job:** takes it, never less than
    `FULL_TIMEOUT_SECONDS`.
  - **Final verification's `kit_tree --final`:** takes it for the tree
    across Components, never less than the geometry budget.

  The host counts the same load from the contract
  (`seeded_batch.kit_tree_loads`), and a test pins the two counts
  together. The constants give at least twice the slowest measured
  time. Kyoto's tree took 13,900 s on main at one thread and is allowed
  32,280 s. Miami's heaviest, beach-base (44 insertions, 38 presses), took
  792 s and is allowed 11,760 s.
- **An offset is made once per exact shape.** `pressed` keeps each
  outcome, refusal included. The key is the SHA-256 of the unplaced
  shape's exact BREP bytes, plus the press and the join. An obstacle
  shrunk again for a later input or step reuses that outcome. It is not
  offset again, and a second `PRESS_OFFSET_SECONDS` stall is not waited
  out. build123d writes a shape's placement history into its BREP, so a
  copy of the same Part placed elsewhere has other bytes and is offset
  anew. The same bytes give the same offset, so no verdict can change.
- **Not taken: skipping the second sweep when the first is clear.** It
  would loosen the gate. The first sweep shrinks the Part, so a rib
  thinner than 2 x `press_mm` vanishes from it. The first sweep is then
  clear however deep the rib bites, and only the second catches it
  (#392).
- **Tried and dropped: leaving out obstacles the real Part never meets.**
  This is a sound version of that skip. Each shrunk obstacle O' lies inside
  its obstacle O, to within `PRESS_INSIDE_MM3`, so at every pose
  overlap(P, O') <= overlap(P, O) + `PRESS_INSIDE_MM3`. An obstacle the
  real Part P meets by no more than the limit (over its solids, as in
  `_sweep_each`) less `PRESS_INSIDE_MM3`, at every pose the sweep samples,
  therefore cannot fail the second sweep. It could be skipped, neither
  shrunk nor swept. Measuring that clearance with check_motion's own
  `overlap_volume` cost more than it saved: Miami gained nothing over the
  cache, and Kyoto's first 15 rows took 13% longer. So it is not shipped.
- **Evidence.** `tests/make/test_kit_tree_press_speedups.py` runs every
  press fixture of `test_kit_tree_press_seat.py` with and without the
  cache. The verdicts, failures and condition statuses match. In a base
  with two sockets, the base is shrunk once for both pegs, with the same
  verdicts. A refusal is kept under each body's own name. A shape the
  kernel cannot write is offset every time. On copies of the Proofs, each
  kit's component round was run on main and with this change
  (`kit_tree --component`, 1 thread). Verdicts, failures and every
  condition's status match:
  - **Miami Deco:** 58 of 58 presses pass on both, across 178 conditions.
    The five Components took 1,171 s on main and 967 s with the cache.
  - **Kyoto Gion Canal:** 128 of 128 presses pass on both, with no
    failure across 316 conditions. It took 13,900 s on main and 11,178 s
    with the cache (20% less; 32,280 s allowed).
- **Unchanged.** Every verdict, the 0.001 mm3 limit, both sides of a press
  and every refusal.

## Amendment 2026-11-28: the wall clock picks no tree verdict (#396)

- **Problem.** Kyoto's Gion Canal tree check gave PASS, FAIL, PASS on the
  same Proof, the same tree (`00b06682…`) and the same command: the
  preflight passed, the seal failed after 11,204 s, and a rerun by hand
  passed with no failure. An obstacle's sharp (intersection) join runs in
  a child that is stopped after `PRESS_OFFSET_SECONDS` (120 s), and the
  arc join was then taken. The arc join rounds a socket's inner corners,
  so it holds more material: a 4.1 mm square peg pressed 0.05 mm into a
  4 mm socket passes with the sharp join and fails with the arc one. An
  offset finishing near 120 s on a loaded machine therefore chose the
  verdict, and since #394 that outcome was kept for every later Part
  sharing the obstacle. The seal's record kept only the last 2,000
  characters of the check's output, which held no failure line, so the
  failing insertion is not known.
- **Rule: a timed-out join decides no failure.** A child stopped by its
  alarm, or killed from outside (SIGALRM, SIGKILL, SIGTERM, SIGINT,
  SIGHUP), raises `OffsetInterrupted`; a crash or a nonzero exit is still
  a refusal of the shape, as before. On an interruption the arc join is
  taken as before, but the outcome is marked, the mark is kept with it in
  the #394 cache, and every use of it is counted.
  - A press that passes through a marked outcome passes. Every stand-in
    (the arc join, the windows, the boolean shrink) holds at least the
    sharp join's material, so the sharp join would pass too.
  - A press whose obstacle side fails through a marked outcome is not a
    failure. The obstacles cannot be shrunk, or the second sweep bites.
    Its failures, including the joint faces judged because its sweep was
    not clean, move to the report's `unverified` list. Its press record
    says `UNVERIFIED` with `offset_timeouts`.
  - A failure that reads no obstacle offset stays a failure. These are
    the Part's own offset and its first sweep against the real obstacles.
  - Verdict: DEFECT, else FAIL when any failure stands, else UNVERIFIED
    when anything is unverified, else PASS. UNVERIFIED exits 4. It is no
    verdict but a rerun.
- **Where UNVERIFIED goes.** It is never a pass and never a geometric
  failure:
  - `seeded_batch.classify` makes a kit tree's exit 4 a harness failure,
    named as a rerun, so no repair turn is sent;
  - make_round's tree job reads it, or its own timeout (124), as tree
    `UNVERIFIED`, and the round's `geometry_status` is `unverified`;
  - `verify_project` records `kit_tree --final` exit 4 or 124 as an
    unverified check, so its Result is UNVERIFIED;
  - the host still accepts only a `PASS` tree report.
- **A failing step keeps its whole output.** `seeded_batch.run_batch`
  writes a failing step's full output to `<record stem>-output/<step>.log`
  beside its record (`measure/seal-preflight-output/`,
  `measure/seeded-batch-output/`, the run's `work/seeded/seeded-batch-output/`).
  The entry's `output` names its path, SHA-256 and size, and so do the
  repair packet and the harness need. A passing step's old file is removed.
  `seal_proof.py` names that file in its refusal, and the record it read.
- **Unchanged.** Both sides of a press, `PRESS_INSIDE_MM3`, the 0.001 mm3
  limit, `PRESS_OFFSET_SECONDS`, the cache and every refusal of a shape.
  A pass is reached exactly as before. The only change is that a failure
  reached because a join ran out of time is reported as undecided.
- **Evidence.** `tests/make/test_kit_tree_offset_timeout.py`
  covers the fixture: the sharp join PASSes, a crash takes the arc join
  and FAILs, and a timeout is UNVERIFIED. It also covers a stand-in that
  passes, a first-sweep failure that stays a FAIL, and a timeout kept in
  the cache that marks a later Part. The real forked child is tested too:
  its alarm is an interruption and an abort is a refusal. The exit codes
  are tested. `test_seeded_batch.py`, `test_make_round_kit_tree.py` and
  `test_seal_proof.py` cover the kept output, the exit-4 reason, the tree
  job's UNVERIFIED and final verification's unverified record.
- **What the Kyoto flip was (measured, 2026-11-27/28).** Two copies of the
  Proof were run with every sharp join timed, on main's code at one
  thread: run A at 120 s, run B at 600 s. They made 789 sharp joins. The
  slowest that finished took 19 s (S97 B02-kurin#1). Two never finished,
  S62 H09-rope-3 and S67 D42-rack-post-left: they ran out of both 120 s
  and 600 s, so they are refused the same way every run, and their
  presses pass through the stand-ins. No join came near 120 s, so the
  cutoff did not decide Kyoto's verdict. Run A nevertheless FAILed and
  run B PASSed. A's only failure was S74-roof-tabs L11-roof-1#1, whose
  first sweep was inconclusive ("motion geometry has nonfinite or
  negative volume") and was refused. B's first sweep there was clear.
  The 189 built bodies have the same BREP bytes in every process. The
  in-process arc offset of L11-roof-1#1, however, gave three outcomes in
  three processes with the same bytes, the same `PYTHONHASHSEED` and ASLR
  off: "Null TopoDS_Shape", "no valid smaller solid", and a solid. About
  a third of the sharp joins' inputs also had other bytes from run to
  run. The kernel's offset is not deterministic between processes. That
  is a separate open defect, #395, not decided here. This amendment removes only the wall clock from the verdict.

## Amendment 2026-11-28 (later): a press shrink is made in a canonical child (#395)

- **Problem.** The same bytes gave different press shrinks in different
  processes, and Kyoto's Gion Canal tree verdict followed them (FAIL at
  S74 L11-roof-1#1 in one run, PASS in the next, above).
- **Cause (measured).** OCCT 7.9 hashes a `TopoDS_Shape` by the address
  of its `TShape`. BRepOffset and the boolean operations keep shapes in
  `NCollection` maps, and they visit them in hash order. The order of an
  offset's faces, edges and intersections therefore follows the heap
  layout of the process, and that layout differs between runs of one
  command. Address-space randomisation moves it, and so does every string
  in `argv` and the environment. `import build123d` draws random bytes
  (Python's `random`, SciPy, and libexpat's hash salt while fontconfig
  parses `/etc/fonts`) and allocates by them. Everything the tree process
  did first (the #394 cache, the sweeps, earlier Parts) moves it further.
  With the random bytes fixed, `import build123d` left the same heap.
  With only OCP imported, a shape read from a file, a fixed environment
  and randomisation off, L11-roof-1#1's offset gave the same bytes in ten
  processes. The tree process had given three outcomes: "Null
  TopoDS_Shape", a 0 mm3 solid and a -2e-9 mm3 one. Threads, TBB,
  `MMGT_CLEAR` and the allocator were ruled out. OCCT's offset is not
  wrong, only order-dependent, and Workshop cannot change OCCT's hashing.
- **Rule: every kernel operation a press shrink reads runs in a fresh
  canonical child.** `make-round/scripts/kit_kernel.py` holds them:
  - the offset, by either join, with its `smaller` check;
  - the crop of an obstacle to a sweep (`crop_to_sweep`);
  - the cut of a press window;
  - the boolean shrink and its deep-point guard (`eroded`).

  How the child runs:
  - `kit_tree._kernel` writes the shape's BREP and a job file into an
    empty temporary folder;
  - it runs `python -s -P -c <kit_kernel source>` there, with a fixed
    environment (`KERNEL_ENV`), address-space randomisation off and no
    inherited files, and reads the result back;
  - the child imports only OCP and the standard library. The same bytes
    in give the same bytes out, whatever the tree process did before.

  Timeouts and failures:
  - the sharp join keeps its `PRESS_OFFSET_SECONDS` alarm;
  - a child that is timed out or killed from outside (#396) raises
    `OffsetInterrupted`. For the arc join or a crop, that now makes the
    press UNVERIFIED instead of a refusal;
  - a crash or a nonzero exit is a refusal, as before.

  Each window's box is moved outward to the next half point of a
  0.001 mm grid, (k + 1/2) times `PRESS_WINDOW_GRID_MM`. A last-digit
  difference in a measured overlap then picks the same window. The half
  keeps a window's cut off the Part's faces, which a design puts on whole
  thousandths. On whole points, Kyoto's S28 cut lay on a wall's own face,
  and the offset of that piece was invalid. An offset is also read back
  from the file the child writes, and one that does not come back valid
  with the same volume is not taken.
- **Rule: a shrink is solids, each of positive volume.** An offset whose
  result holds no solid, or a solid of zero or negative volume, is not
  taken. Its size is measured over its solids. A closed shell has a
  volume too, and so does a compound of a piece and a -5e-14 mm3 sliver
  (Kyoto S98 and S107). No sweep can take either one ("motion operand
  contains no solid", "nonfinite or negative volume"). Such a shrink is
  refused and goes to the windows or the boolean shrink, as a null
  offset does.
- **Rule: a shrink that loses more than a skin is not taken.** An inward
  offset by `d` removes only the points within `d` of the faces. That is
  about the area by `d`, plus at most a concave edge's length by d²·π/2.
  A shrink must therefore keep at least its body's volume less
  `PRESS_SKIN_FACTOR` (2) times its area by `d`.
  - L11-roof-1#1 came back as a valid 0 mm3 solid that passed `smaller`,
    and its sweep could then not be measured. Such a shrink is now
    refused.
  - The press is then shrunk in windows or by the boolean shrink, the same
    path a null offset takes, so no obstacle is swept looser.
  - A thin sheet is still taken, even though a true offset almost empties
    it.
- **Unchanged.** Both sides of a press, `PRESS_INSIDE_MM3`, the 0.001 mm3
  limits, `PRESS_OFFSET_SECONDS`, the #394 cache, and the operations
  themselves: the child makes the same OCCT calls with the same
  tolerances. The sweeps, the overlap measure and a window's rest cut stay
  in the tree process; they were the same in every Kyoto run.
- **Evidence.** `tests/make/test_kit_tree_kernel_determinism.py` pins the
  child:
  - its fixed environment, arguments and empty folder, randomisation off,
    and its imports;
  - each operation giving the same bytes twice around a parent whose heap
    moved;
  - the crop's cache and early outs, and the window grid.

  `test_kit_tree_press_seat.py` covers the skin rule.
- **Kyoto evidence (2026-11-28).** These were run on two copies of the
  sealed Proof with `kit_tree --component gion-canal` at one thread. Copy B
  had a different `PYTHONHASHSEED`, a different environment and a
  different path.
  - L11-roof-1#1 by both joins, in ten separate processes, each with its
    own seed, environment size and argument length: the same outcome
    every time, "no valid smaller solid". The 0 mm3 shrink is refused by
    the skin rule.
  - Each pair of full runs wrote byte-identical reports for A and B, at
    every stage of this change.
  - The first two pairs exposed the whole-thousandth window cut (12
    failures), then shells and slivers taken as shrinks (11, then 3).
    Each defect failed the same way in both runs.
  - Final code: PASS for A and B, with 0 failures and 0 unverified across
    145 sequences and 128 presses, all PASS. The reports are byte-identical
    (3.4 h each).
  - Against main's PASS run, 13 presses took another route:
    - 10 sides now go to windows (7 Parts and 3 obstacle sets), because
      the stricter rules refuse their whole shrink;
    - 3 obstacle sets take a whole offset where main's in-process offset
      happened to be null. It passes every check above.

## Amendment: kit STEPs without pcurves, and a 256 MiB Pack member (2026-11-30, Kyoto kit)

Kyoto's `measure/kit/scene.step` was 201.7 MB and its `print.step`
270.9 MB, over Factory's 256 MiB per expanded file
(panda-social-backend `services/import_extract.go`) and its slicer's
256 MiB STEP bound. 61% of each was pcurves: an edge's 2D copy on each
face it bounds, which Open CASCADE writes with its own representation
context and any reader rebuilds from the 3D edge. Written without them,
the files are 78.8 MB and 106.2 MB.

A rebuilt pcurve is not always the written one. Measured on four files
(planes, cylinders, cones and B-spline surfaces stay within 0.04 µm):

| File | Largest boundary gap | Worst body, volume | Print gates |
|---|---|---|---|
| Kyoto scene and print | 0.24 µm | 1.45e-6 (a 7.4 mm³ piece) | same verdicts |
| New York scene | 2.6 µm, 2 sphere edges | 4.1e-6 | same verdicts |
| Beaver coaster Proof | 0.13 mm, spheres | 6.6e-5 | `check_thickness` flips |

BRepCheck calls all of them valid. So:

- **Only the kit's two STEPs, only when they read back the same.**
  `kit_print.py` writes each with and without pcurves.
  `step_pcurves.py` reads both back. It keeps the one without pcurves
  only when it has the same leaf bodies in order, each with the same
  face count. Each body's volume and area must also be within the
  host's printed-scene tolerance (1e-5 relative). Every face boundary
  must be within 1 µm of its 3D edge, sampled at 21 points. Otherwise it
  keeps the write with pcurves, the write as it was. Kyoto's two STEPs
  drop them, while New York's and the beaver's keep them.
- **Recorded.** `print.json` carries `step_writes`, one record per STEP:
  `write` (`no-pcurves` or `pcurves`), `max_boundary_mm`, `bodies` and, on
  a fallback, `refused`. The seal prints it. The host does not rerun the
  comparison. Make acceptance refuses a malformed record, or a
  `no-pcurves` file holding a pcurve or a gap over 1 µm, and the accepted
  check and its receipt carry the record. A layout written before it has
  none.
- **Every other STEP keeps its pcurves.** cadgen's writer takes
  `pcurves=None|True|False`; None keeps its rule, dropping them only when
  every face is planar.
- **A Pack member may be 256 MiB**, Factory's limit, instead of 95 MiB.
  The 96 MiB compressed Pack stays under Factory's 100 MiB upload. An
  agent's own artifact keeps 95 MiB.
- **Factory's slicer** (`tools/steptess/tessellate.py`, run locally with
  its worker's arguments) took Kyoto's rewritten scene in 85 s at 3.14M
  triangles and its print in 122 s at 3.70M, with no defective solid.
  Its limits are 600 s and 12M triangles.
- **Reseal.** The change is in the make-round and CAD skills, so their
  `LOCK.json` changes and a Proof sealed before it must reseal.

## Not decided here

- The gate and fit constants are the Amsterdam project's, set by the owner
  on 2026-11-13/14 and awaiting a printed test sheet.
- Whether Factory can print one layout STEP as several plates; the pilot
  finds out.
- Make writing the Rolife-quality Manual itself.

## Implementation order

1. This ADR.
2. Decision 2.
3. Decision 1 (contract) and 3 (the Sheet gate).
4. Decision 4.
5. Decision 5.
6. The pilot: the Amsterdam kit's contract and Proof, seal, and
   `build-a-toy --agent claude`; every failure is fixed the same way.
