# ADR 0103: Once sealed, a contract's images are renders of the Approved Proof

- **Status:** Accepted on 2026-11-11 (owner decision, Rein). Implemented on
  main for new seals (APPROVAL schema 4); not yet run live.
- **Amends:** ADR 0096 (and the ADR 0093 rule it quotes) "a Proof is never
  a Reference Image", after the seal only. It also amends ADR 0102 and its
  2026-11-11 amendment: for a schema 4 seal the approved side of every
  review is the contract's own reference image. Neither the in-run render
  of the approved STEP nor `approved/assembly/` is used.
- **Unchanged:** seals of schema 2 and 3, and every run seeded from one.
  So are unseeded runs and design before Stage 4 approval.

## Context

ADR 0102 took the AI Reference Images out of a seeded build's review. It
put renders of the approved Proof beside the model instead: the Component's
approved STEP rendered in the run, and, from its amendment, assembly
renders sealed under `approved/assembly/`. The contract's Reference and
Guide Images were still the design-time AI drawings. A seeded run still
sealed them into `WISH.json`, and its Component Workers and Manager still
read them.

After the owner approves the Contract Proof, those images have one job: to
keep the build from drifting from the approved design. An AI drawing, or a
picture the Proof has since moved away from, does that badly. The approved
CAD itself does it exactly.

## Decision

1. **The seal replaces every contract image.** `seal_proof.py seal`
   renders each Reference Image and Guide Image of the contract from the
   approved Proof, with no AI:
   - A Reference Image is rendered by `render_review`, as an assembly round
     renders the model, at its own Reference Camera. An assembly reference
     comes from the Proof's one assembly entry. A `geometry:<id>` reference
     comes from that Component in its Display Pose (`assembly_pose` of its
     `gen_step()`, instance 1).
   - A Guide Image is rendered by `proof_views.py guide` as the same
     column-per-view sheet, at the cameras it was drawn from, with a 10 mm
     bar. A guide that names one geometry shows that Component; any other
     guide shows the assembly. The cameras come from `--guide-view
     FILE=AZ,EL`, or from the `<stem>.views.json` that `proof_views.py
     guide` now writes beside every sheet.
   - Each render is written under the contract's own file name, in that
     name's format, so `check_reference_names`, `check_guide_names` and
     `workshop wish --ref/--guide` keep working unchanged.
   - Each original moves to `<contract-dir>/design-refs/`, which no run
     reads. A re-seal renders again and keeps the archive. It refuses when
     the image it would replace is neither the earlier seal's render nor
     archived, so a newer design image is never lost.
   - `APPROVAL.json` schema 4 records each image as `contract_images`:
     `{file, kind: "reference", shows, camera, sha256}` or `{file, kind:
     "guide", shows, views, sha256}`, in the contract's order.
   - The seal refuses, before it moves or writes anything, on any of:
     - a reference without a Reference Camera;
     - a guide with no camera;
     - a guide of transformation `steps`, which no single render shows;
     - a render that fails or writes nothing;
     - a Proof without exactly one assembly entry.
2. **The run seals exactly those bytes.** `workshop wish|fix
   --seed-source` (`check_launch_images`) refuses a schema 4 seed unless
   every recorded image is passed with the recorded sha256. A design-time
   image has other bytes, so it never reaches a run. `validate_seed`
   checks that the records are the contract's references, at their
   cameras, and its guides.
3. **One set of approved images.** In a run that froze ADR 0102's review
   with a schema 4 seal, the approved side of each review is the contract's
   own reference image, sealed under `wish-references/`:
   - A Component Review packet (ADR 0102 decisions 1 to 3) composes the
     run's `geometry:<id>` reference images, after checking each one's hash
     and camera against the seal, beside the changed Component in its
     Display Pose. Nothing is rendered from the approved STEP in the run.
   - The assembly look (the ADR 0102 amendment) composes the run's
     assembly reference images the same way. `approved/assembly/` is no
     longer written.
   - The packet keeps `basis: "approved-proof"` and empty `references`.
     It binds the images as `approved.contract_images` (file -> sha256),
     with the sealed paths and the composed copies. The review answers,
     refusals, Shape Rounds and acceptance are those of ADR 0102.
   - A missing image, other bytes, or a Component with no recorded render
     is a visual error.
4. **The host refusal stays.** `verify_made_seed`, given the seal's
   `contract_images`:
   - refuses a deviation's Component Review unless its packet binds, as
     `contract_images`, exactly the seal's renders of that Component, shows
     only those bytes and binds no Reference Image;
   - refuses the assembly look unless it binds exactly the seal's assembly
     renders.

   A packet rendered from the approved STEP, a schema 3 assembly packet,
   and any look against the references are therefore refused in such a
   run.
5. **When a Proof is a Reference Image.** Before approval, ADR 0096's rule
   holds: the Proof is never a Reference Image. The Proof Critic and Stage
   3a's compares measure the Proof against the AI references, and the
   owner approves the Proof beside them. At the seal, the references
   *become* the approved Proof's renders. From then on, everything that
   reads a contract image (the run, its Workers, its Reviewer,
   `build-a-toy`) reads the approved CAD, never the AI drawing. The AI
   images stay in `design-refs/` as the record of how the design was
   reached.

## Consequences

- One image set means one source of truth after approval. The Component
  Worker's sealed reference, the Guide Images it reads and the reviewer's
  approved side all show the approved CAD.
- A seal now renders, so it takes longer by one render per contract image.
- A new design change after a seal goes through Stage 4 again. The new AI
  image goes in place, and the earlier one stays in `design-refs/`.
- Old seals (schema 2, 3) and runs seeded from them are unchanged. Resealing
  an existing toy switches it over.

## Amendment 2026-11-17: each sealed image carries its name

Two Components of one shape render to the same pixels at one camera, and a
Wish refuses two images of the same bytes (`wish/contracts.py`); the
Amsterdam kit's two tree crowns sealed identical references and its wish
was refused. `seal_proof.py` now writes each render with its contract file
name in its metadata (a PNG `Title` text chunk, a JPEG comment, WebP XMP):
the pixels are unchanged, the bytes are deterministic and each image's own.
Seals made before keep their hashes.

## Amendment 2026-11-18: carry keys are read over the sealed images

A Component's carry key hashes the reference bytes its review saw. The
seal read the identities before it replaced the references with renders,
so every key bound the replaced images and a seeded run refused every
exact Component as a deviation (the Amsterdam kit's first seeded run).
After it puts the renders in place, `seal_proof.py` now reads the
identities again and records those carry keys. It refuses a B-rep, STEP
or contract-rows change in between.

## Amendment 2026-11-18: the seal ends with the Wish's admission, the round refuses before it builds

Both failures above passed the seal and were found later: one when the Wish
refused the images, the other after the seeded batch had built every
Component (about 104 minutes for the Amsterdam kit's 12) before refusing
each one. Two checks now catch them where they are cheap:

- `seal_proof.py seal` ends by running `workshop wish --seed-source`'s own
  admission (`cli.main.seed_wish_readiness`: the contract and image loads,
  `_load_seed` and the host's `_seed_start_inputs`) over the contract, the
  images it names in the images directory and the Proof. A seal the Wish
  would refuse exits 1 in the Wish's words; `APPROVAL.json` stays written
  so a re-seal finds its earlier renders.
- A seeded root component round (`--seed-nonce`) with no earlier review
  computes, before it builds, the carry key an exact build would claim:
  the approved identity with this run's shown references, contract rows and
  rulings, all read before the build. When that is not the sealed key, or
  the approval has no such Component, no build can be exact, and make_round
  refuses at once with the refusal it gave after the build. A worker's round
  and every verdict are unchanged.

The timing ledger classes both refusals `seed-mismatch` (ADR 0106).

## Amendment 2026-11-30: renders first, an allowance that grows with the kit, a timeout is UNVERIFIED

The Kyoto kit's seal (r12) passed its whole batch and final verification
in about 8 h. Then it crashed with an uncaught `subprocess.TimeoutExpired`
while it rendered the first reference: the 120-Part kit at camera -78,22,
against a fixed 1800 s limit, on a machine at load 11. The same render
timed by hand took 2548 s at one thread (42 min, 31 GB resident). The wall
clock had decided the outcome, which is the class #394 and #396 fixed for
the tree check.

- **Allowance.** Each render is allowed `RENDER_MIN_S` (1800 s), plus
  300 s for each Component and 60 s for each printed kit Part it draws,
  times its cameras, capped at a day. The Kyoto kit's assembly reference
  gets 9300 s. `WORKSHOP_SEAL_RENDER_SECONDS` may raise the allowance on a
  busy machine. It can never lower it.
- **Timeout.** A render that still runs out is killed with its process
  group. The seal then refuses with exit 1 and the message "UNVERIFIED,
  rerun". It writes no approval and replaces no image. It keeps the
  render's whole output in `measure/seal-renders/<image>.log`, which is not
  part of the seed. A render tool that cannot start is refused the same
  way. No traceback reaches the caller.
- **Order.** `seal` and `preflight` now render every contract image before
  the seeded batch. A Proof that cannot render therefore refuses before the
  tree checks, print gates and final verification spend hours. `preflight`
  renders into a holder it removes and replaces nothing. A render reads
  only the Proof's sources. The seal checks that every `*.py` and `print/`
  seed file is still the bytes the images drew. It refuses an approval
  whose sources changed during the batch, and the identity re-read above
  still applies.

No gate, image byte, identity or schema changes.

## Amendment 2026-11-30 (B): the cover shows the paper, the reviews stay plastic

A seeded kit ships the Proof's `snap/iso.png` unchanged as its Factory
cover (`wish/seed.py` `CHECK_INPUTS`, `integrations/factory.py`
`_sealed_make_output_cover`). Every renderer drew it plastic only:
`render_review` draws no Print Piece on an assembly entry, and STEP holds
none. A kit with Print Sheets (ADR 0091) was therefore listed without its
awnings, murals and window glass. The New York kit was the first with
paper. Amsterdam, Miami and Kyoto have no `print` section.

- **Finished look.** `render_review --finished` renders an assembly entry
  with every Component's Print Pieces. Each `part_<id>.step.py` with an
  `assembly_pose` is built once more, the decals its build tagged are read,
  and they are moved by `assembly_pose(shape, None)` for every instance the
  `--contract` counts give. A Component with paper that cannot be placed
  (several instances without `--contract`, or a pose that does more than
  move it) is an error, never a render without its paper. `--view
  NAME=AZ,EL` writes `NAME.png`, so the cover is `snap/iso.png` at the
  assembly Reference Camera. Each image is recorded in the CAD project's
  `measure/finished-renders.json` (`render-review-finished-v1`): sha256,
  source, camera, size and the Print Pieces drawn. Without Print Pieces
  the images are the plain render's bytes, and without `--finished`
  nothing changes.
- **The Proof.** For a contract with a `print` section the Proof renders
  `snap/iso.png` and `snap/signature.png` with `--finished`, so the owner
  approves the finished look at Stage 4.
- **The seal.** `seal_proof.py` refuses a contract with Print Pieces
  whose `snap/iso.png` or `snap/signature.png` is not recorded finished
  with its current bytes, or whose `snap/iso.png` draws any of the
  contract's Print Pieces nowhere (`seed.finished_render_problems`). The
  record is under `measure/`, which the seed leaves out, so a seeded run's
  files are unchanged. A contract without a `print` section is never read.
- **Reviews stay plastic.** The sealed contract images stay plastic
  renders of the Proof: they are geometry evidence. A seed deviation's
  Component Review used to draw the paper on the changed Component
  (`DISPLAY_POSE_ENTRY`, ADR 0091 decision 8) beside a plastic approved
  side. With an approved side, a sealed contract image or the ADR 0102
  approved-STEP render, the changed Component is now drawn without paper
  too. A review against Reference Images keeps the paper as before. The
  assembly look was plastic on both sides and is unchanged.

Factory's own thumbnail and 3D viewer come from the shipped STEP and stay
plastic: paper is no solid, and a paper solid would be weighed and billed.
No gate is weakened, and no existing render's bytes change.

A decal is drawn from both sides and only the depth test hides it
(2026-11-30, follow-up). Window glass lies on a wall's inner face and is
seen from outside through the window, facing away from the viewer; the
first finished renders culled it, so New York's cover showed only the one
bay front's glass. A decal behind solid geometry stays hidden. A render
whose decals all face the viewer keeps its bytes.
