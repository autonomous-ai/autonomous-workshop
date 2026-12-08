---
name: build-a-toy
description: Build a toy from a Design Contract until it conforms - run `workshop wish` as round 0, detect every nonconformance against the contract, and run `workshop fix` rounds until none remain, publishing only the conforming build. Can run unattended - one session launches, watches and diagnoses every attempt, fixes Contract Contradictions at the root and relaunches, resuming from the ledger alone. Use after `design-a-toy` produces a contract, when an existing toy drifted from its contract, or to run or resume a toy's unattended loop.
---

# Build a toy to its Design Contract

`design-a-toy` settles *what* the toy is. This skill owns everything after
that: it builds the toy, checks the build against the contract, and corrects
it until the two agree. The output is one published toy that conforms to its
contract, or a plain report of why no build conformed.

Use the vocabulary in `CONTEXT.md`: **Design Contract**, **Conformance**,
**Requirement Scope**, **Unique Geometry**, **Component** (not "part").

## When to use, in Tam's words
Tam says "build cad …":
- "build cad Pixel Crank Oxblood", 11-18
- "Let's build cad with 4 concepts, run parallel", 11-12
- "Shoebill tự build cad đi" ("build the shoebill CAD yourself"), 11-24

**Since 2026-10-16 those requests go to text-to-3d-pipeline (`t3d`), not to this skill.** Tam's words: "for now i want to only wroking on the nohope88/text-to-3d-pipeline so remember when i want to build or fix cad".
Use this skill only for a Workshop toy that already has a Design Contract, or when Tam explicitly names Workshop.

## The settled run parameters

Every run this skill starts, whether `wish` or `fix`, uses:

| Flag | Value | Why |
|---|---|---|
| `--agent` | `claude`, on every `wish` and `fix` | The CLI defaults to Codex, whose sandbox failed to start on the owner's build machine, and the agent is frozen for the run, so a wrong one costs a relaunch |
| `--contract` | always | Seals the Design Contract into the run (ADR 0072). The host refuses to complete the run unless its review carries every one of the contract's requirements, in order, each visibly matching — **conformance for requirements is established by the run itself, not by this skill re-deriving coverage from a Manager-written list** |
| `--no-publish` | always, round 0 included | Nothing reaches Factory until it conforms |
| `--turn-minutes` | `360` | The maximum. The clock is not the limit |
| `--max-tokens` | `100000000` | **This is the real backstop.** With 360-minute turns and unlimited resume, a run stops when its tokens run out |
| `--ref` | every contract reference, every run | The assembly round scores every sealed reference that no current component round already scored (ADR 0072). A description of an image is no substitute for the image |
| `--guide` | every contract Guide Image (`guides[]`, schema 5), every run, after the `--ref` images | Guide Images explain the design to the Manager and the workers and are never compared (ADR 0089); the contract refuses a run that leaves one out |
| `--print-art` | every contract print art file (`print.art`, schema 6), every run, after the `--guide` images | The art printed on the toy's Print Sheets (ADR 0091), never compared as a likeness target; the contract refuses a run that leaves one out |
| `--check-motion` | `true` when the contract has any moving part, on **every** `wish`, `fix` and `resume` | `workshop resume` reselects this option and defaults it to `false`. Broken God v01 was resumed without it, and its final verification skipped the motion check and shipped with its wings unverified |
| `--effort`, `--model` | only if the person passed them | Both are frozen for the run and cannot change on resume, so never raise them yourself |

## Step 1 - Load and validate the contract

Inputs: the path to `CONTRACT.md`, and optionally an existing toy (a
`toys/<slug>` directory or a wish id). Validate the contract against
[CONTRACT-FORMAT.md](CONTRACT-FORMAT.md). If the person has only a
`design-a-toy` spec and no block, draft the block from the spec, show it next
to the prose, and wait for explicit approval. The person approves the list of
requirements; you only transcribe it.

Create the ledger `<contract-dir>/build-a-toy/ledger.json` or resume from it.
It records each round's number, kind (`wish` or `fix`), wish id, run
workspace, toy directory, final status, brief path and finding ids, and, in
the unattended mode, the loop's own fields ([LEDGER.md](LEDGER.md)). Resuming
this skill in a later session starts from the ledger, not from memory.

Done when: the contract validates with no errors, and the ledger exists.

## Step 2 - Round 0: the wish

Skip this step when an existing toy was given. That toy is round 0: run
Step 4 on it.

`--contract` seals its file byte for byte as the objective, so the round's
name cannot be a line appended after the fact: copy `CONTRACT.md` to
`build-a-toy/r00/CONTRACT.md` with one line prepended, `Name this toy
exactly: <title> v01.`, ahead of the prose. This does not touch the fenced
`design-contract` block, only the prose above it. Every build in the chain
takes a suffixed name. A local, unpublished projection can never overwrite a
different `toys/<slug>`, so reusing a name strands the run at its last step.
Choose `<title>`, the toy's public name, by
[docs/TOY_NAMING.md](../../../docs/TOY_NAMING.md).
Build the command. `<inventor>` is the contract's `inventor` field,
`rowan-vale` unless the owner named another:

```bash
uv run workshop wish --agent claude --contract build-a-toy/r00/CONTRACT.md --inventor <inventor> \
  --ref <contract-dir>/ref-01-<slug>.png --ref ... \
  [--guide <contract-dir>/guide-01-<slug>.png --guide ...] \
  [--print-art <contract-dir>/print-01-<slug>.png --print-art ...] \
  --no-publish --turn-minutes 360 --max-tokens 100000000 [--check-motion true]
```

When design sealed an Approved Proof (`<contract-dir>/proof/APPROVAL.json`
exists; a schema 11 contract always has one, ADR 0096), add `--seed-source
<contract-dir>/proof`. Make then certifies that build instead of modelling
the toy again. The `Name this toy exactly` line does not change the
contract the seed binds.

**Show the person the exact command and wait for explicit approval.** Then run
it. When the receipt prints, check that its `References:` line reports as
many images as the contract lists, its `Guides:` line as many Guide
Images, and its `Print art:` line as many print art files. If the counts
differ, stop: the reviewers would judge the wrong set.

A schema 6 toy (ADR 0091) ships its Print Sheets: the accepted receipt
lists each on a `Print Sheet:` line, and the toy archive holds them under
`make/print/sheets/` (`print-sheets.pdf`, one `sheet-<stock>-<n>.png` per
page) beside the STEP models. Detection reads those previews with the
contract's `print` section: a piece missing from the sheets, or art that is
not the approved art, is a finding.

Done when: the run is started, the receipt's reference count matches, and
the wish id is in the ledger.

## Step 3 - Carry the run to completion

Poll `uv run workshop status <wish-id> --json`. Its `status` is `active`,
`waiting`, `failed` or `complete`.

- `complete`: go to Step 4.
- `waiting` with a receipt `needs` entry naming a **Reference Camera
  mismatch** (schema 3 contracts, ADR 0083): the Component Reviewer saw the
  model from a different side than the reference shows. Answer it yourself;
  do not ask the person. Open the named reference image, check the landmarks
  the need names against it, and estimate the camera again by eye in the
  Display Pose frame, rounded to 15 degrees. Then resume with
  `uv run workshop resume <wish-id> --reference-camera <file>=AZ,EL --turn-minutes 360 --json`,
  adding `--check-motion true` whenever the run was started with it. This changes only that
  reference's camera: never edit the image, a requirement or the contract
  file to answer it. Record the old and new camera and the cue in the ledger.
- `waiting` with a `need` quoting a **Contract Contradiction** (two
  statements that cannot both hold): answer it yourself, whether or not the
  fix changes what a reference shows; do not ask the person which option to
  take (owner rule). Fix it at the root as "Fixing a Contract Contradiction
  at the root" says, record the decision in the working notes and ledger,
  answer or relaunch the run, and list the decision in the report.
- `waiting` with a `need` naming a **Tree defect** (schema 7 kits, ADR 0092
  decision 10): Make found the sealed Assembly Tree itself inconsistent: a
  Print Piece or Bought Part it cannot account for, a leaf in two steps, a
  Part in no step or Component, or a leads step below its lamps. A
  labelling slip (the built bodies not matching a sound tree) is not one:
  the run repairs it like any gate and never stops for it (owner decision
  Q28, 2026-10-23). In the pilot nothing
  repairs the tree on its own, not the run and not this loop. Append one
  row to the toy's `toys-spec/<toy>/TREE-ISSUES.md` (create it with this
  header if absent), then ask the owner and wait:

  ```markdown
  | Date | Wish | Caught by | Kind | Part | Detail | Owner's decision |
  |---|---|---|---|---|---|---|
  | 2026-10-24 | wish-... | make_round component:cabinet | missing | B02-cabinet-door | no body labelled B02-cabinet-door | (pending) |
  ```

  `Caught by` is the gate scope the need names, or the review that saw it
  (a Component Reviewer, DETECT, an image check). Log a contract defect a
  review finds the same way, even when no gate fired; a Part merely
  missing from a model is a difference the run repairs, not a row. Fill in the owner's decision
  when it comes; only the owner changes the tree.
- Anything else means the run is **incomplete**, which is not a design
  result. Read the receipt's `stop_category` (present whenever `status` is
  not `complete`) to decide what to do next, rather than guessing from
  `status`, `stage` or token counts:
  - `transport` or `inspection-in-progress`: the stop is resumable and, for
    `inspection-in-progress`, still converging. Resume it:
    `uv run workshop resume <wish-id> --turn-minutes 360 --json`, adding
    `--check-motion true` whenever the run was started with it, because a
    resume without it turns the motion check off. Leave
    `--max-tokens` out, because a resume keeps the saved budget. Resumes are
    unlimited and never count as a round.
  - `usage-limit` (status `waiting`): the Claude Code or Codex account hit
    its provider usage limit, so the session could not start or continue.
    It is resumable, but not until the limit resets: a resume before then
    fails the same way. Wait, then resume with the same command as
    `transport`; if it stops at `usage-limit` again, wait an hour and retry.
    It is not a budget stop, so leave `--max-tokens` out.
  - `budget`: report plainly that **the token budget, the run's only
    backstop, is exhausted**. Hand the decision to the person. A resume
    without a new `--max-tokens` cannot proceed past it. In the unattended
    mode the loop diagnoses it instead (see below). The loop raises the cap
    on its own at most once per attempt (`budget-progressing`, recorded
    `budget_raised: true`); any other raise is the owner's. Record an
    owner-approved raise on the stop it answers as `budget_raised: "owner"`
    with `owner_decision: {"at": <stop time>, "limit_before": <tokens>,
    "limit_after": <tokens>}`, and resume with `--max-tokens <limit_after>`.
  - `gate-refusal` or `unclassified`: stop and show the person the receipt.
    A host gate refusal will not be resolved by resuming unchanged, and an
    unclassified stop is not safe to guess about. Ask the person how to
    proceed.

Done when: the status is `complete`, and the ledger records the run
workspace and toy directory. The workspace is
`$(uv run python -c "from workshop.runtime.package_data import default_workshop_home as h; print(h())")/runs/<wish-id>/workspace`.
The toy directory is the `toys/<inventor>-<slug>/` whose `wish/wish.json`
carries this wish id.

## Step 4 - Detect nonconformance

Follow [DETECT.md](DETECT.md) for this round. It writes
`build-a-toy/r<NN>/findings.json`, with every contract check listed once, as
either a finding or a pass.

Done when: `findings.json` is complete and in the ledger.

## Step 5 - Decide

Compare this round's finding ids with the previous round's:

1. **No findings** means the toy conforms. Go to Step 7.
2. **Five fix rounds already spent** means stop. Round 0 does not count.
   Publish nothing, and report the remaining findings for each round. The
   person decides whether to publish the closest build.
3. **This fix round removed no finding id** that the previous round had, so it
   did not converge. Stop and report the same way.
4. Otherwise go to Step 6.

## Step 6 - A correction round

Write `build-a-toy/r<NN>/brief.md`:

- Its first line is `Name this revision exactly: <title> v<NN+1>.` Round 0
  is `v01`, so fix round 1 is `v02`. Every build in the chain has a different
  name.
- Each finding follows, as the contract value, the measured value, and the
  evidence. Give a concrete repair only where the fix is unambiguous.
  Otherwise state the target and leave the method to Make.
- Then this line: *every other requirement of the Design Contract still
  holds; a correction may not trade one requirement for another.*
- Then a size budget, so the next round can still chain: `assembled.step`
  under 12 MB, and the heaviest Component under 4 MB.

`fix --contract` seals `CONTRACT.md` into the correction separately from the
brief (it does not replace `--prompt-file`), so the brief itself only needs
the findings, not a second copy of the whole contract. The brief becomes part
of the correction run's Wish objective, which is limited to 150,000
characters; if it is over the limit, shorten the findings and show the
person, rather than cutting anything the run is judged against.

**Show the person the brief and the exact command, and wait for explicit
approval.** Then run the correction from the previous round's **run
workspace**, not from `toys/`. The workspace is smaller than the published
archive, and it stays within `fix`'s 128 MiB source limit.

```bash
uv run workshop fix "<previous-run-workspace>" --agent claude --prompt-file build-a-toy/r<NN>/brief.md \
  --contract <contract-dir>/CONTRACT.md \
  --ref <contract-dir>/ref-01-<slug>.png --ref ... \
  [--guide <contract-dir>/guide-01-<slug>.png --guide ...] \
  [--print-art <contract-dir>/print-01-<slug>.png --print-art ...] \
  --no-publish --turn-minutes 360 --max-tokens 100000000 [--check-motion true]
```

A seeded toy's correction takes `--seed-source <contract-dir>/proof` too,
after any design-side amendment has been re-sealed (below).

Check the receipt's `References:` line against the contract's reference
count, exactly as in Step 2, and stop if they differ. Record the new wish id in
the ledger, then return to Step 3.

## Step 7 - Publish the conforming build

Only a build with zero findings is published. In a seeded toy, first show
the owner every `seed_deviations` entry of the receipt; a visible one
waits for their approval. Show each visible one (`within_tolerance` false)
beside the approved Proof render, never beside a reference image (ADR
0102). Each `visual/compare-NN.png` of the round its Component Review
judged (`measure/component-rounds/<id>/rNNNN/`, `NNNN` the review's
`round`) already holds the approved Component on the left and the made one
on the right, at each Reference Camera. A run seeded before ADR 0102 has
no such picture: render `<contract-dir>/proof/approved/part_<id>.step` and
the made `part_<id>.step` with `render_review` at the same view and show
them side by side. It carries a suffixed title
such as `<title> v03`. Publish it under the clean `<title>` with
`uv run workshop publish <wish-id> --title "<title>"`; run that file's
checklist on the title first. This re-seals only the
host's own Release; Make's sealed bytes are untouched, no correction run is
spent, and no detection needs to run again. Omit `--title` to publish under
the exact suffixed name Make sealed instead.

A listing goes live a few minutes after Factory accepts it, and the command
waits up to five minutes for that. If it is still not live, the action is
`publication-pending` and `effect.factory` ends `state=pending`. Nothing failed
and nothing was lost: a `factory-publish|unknown` row in
`<workshop-home>/state/<wish-id>/factory-effects.sqlite3` means the publication
went out, and the host never sends it twice. **A later run settles it**: wait a
few minutes and run `uv run workshop publish <wish-id>` again, without
`--title`, since the listing already has its name. That run only reads the
listing back and records the receipt. It stays pending until the listing reads
active.

## Step 8 - Write back what the build taught

Every stop of the whole build ends here, whether it conformed, stopped to
ask or ran out of budget. Nobody reviews the result first. Its sources are:

- each attempt's **Lesson Proposals**, the `LESSON-PROPOSALS.md` at its run
  workspace root (`<workshop-home>/runs/<wish-id>/workspace/`), copied
  beside that attempt's `evidence.json` when the attempt stopped;
- what the diagnoses found: a repeated print defect and the fix that ended
  it, a gate that passed a defect, a kernel workaround.

Keep only **Wiki Rules**: knowledge of how to model, print or move a part.
A lesson about designing the toy instead (how a contract row read two ways,
what a reference image misled, the judgment behind a Contract Contradiction
fix) goes to `design-a-toy`'s [LESSONS.md](../design-a-toy/LESSONS.md) under
that skill's rules, committed with the loop's other harness changes.
Ask of each one: if it were deleted, would a skill still run its steps and
pass its gates correctly? If not, it is a workflow change (code, a gate, a
skill's protocol). Fix that through the harness-defect path instead.

Write the rules to the upstream `autonomous-product-to-cad` wiki through
GitHub, never in the owner's local checkout of it:

```bash
S=.claude/skills/build-a-toy/scripts/wiki_writeback.sh
$S clone <scratch>/upstream-wiki
# search first; extend a page before adding one (`wiki new` refuses a taken slug)
cd <scratch>/upstream-wiki && python3 skills/wiki/scripts/wiki search <words>
# ... edit pages under skills/wiki/, `wiki lint`, commit ...
$S push <scratch>/upstream-wiki
```

Follow that wiki's own `SKILL.md`. Each rule:
- carries `sources: "experience: <the failure class that taught it>"`;
- states the number or the assert;
- names no toy, run, Component Worker or other Workshop-only term.

`push` refuses commits outside `skills/wiki/` and stops on a rebase
conflict. Merge that by hand, keeping both rules. Runs read the rules after
the owner's next `resync-vendored-skills`. When nothing new was learned,
push nothing and say so in the report.

## Unattended mode

The person can hand a toy's whole loop to one supervising session ("run
Broken God unattended"). That session launches each attempt, watches it,
diagnoses every stop, fixes what it found, and launches the next attempt. It
writes no handoff file: `build-a-toy/ledger.json` is its only memory, and
its fields are in [LEDGER.md](LEDGER.md). A new session resumes the loop by
reading the ledger alone:

```bash
python3 .claude/skills/build-a-toy/scripts/ledger.py next <contract-dir>/build-a-toy/ledger.json
```

It does what that prints: `launch`, `watch`, `diagnose`, `fix`,
`resume-budget`, `resume-amendment`, `ask-owner`, or `migrate` for a ledger
that predates this mode. A `diagnose` that carries `then_ask_owner` is still done first, so the
owner is asked once, with the diagnosis in hand. Write every decision into the ledger **before** acting on it, then run
`ledger.py check` on it. The tools are under `scripts/`, run from the
Workshop checkout with `uv run python`; none assumes a platform or a home
directory.

One owner OK per toy starts its unattended loop, and it covers every
`workshop wish` and `workshop fix` launch in it: every Step 2 command and
Step 6 brief the loop builds with the settled run parameters. What still
waits for the person is listed under "When the loop stops and asks".

### One loop pass

1. **Launch.** Make a fresh light worktree at `origin/main` holding only
   this round's inputs, never a plain `git worktree add` (that checks out
   every tracked toy archive, about 3 GB):

   ```bash
   git fetch origin && uv run python tools/build_worktree.py <dir> --at origin/main \
     --input <each file Step 2's command names under toys-spec/, toys/ or inbox/> \
     [--seed-source <contract-dir>/proof]
   ```

   It checks out the code without `toys/*`, `toys-spec/*` and `inbox/*`
   (only `toys/README.md`), copies each named file, or for a seed exactly
   `APPROVAL.json` and the files the host checks, to the same path under
   `<dir>`, and prints the list. The contract, every `--ref`, `--guide` and
   `--print-art` image, a fix's brief and an existing toy directory are
   inputs; the ledger is not: it stays in the main checkout. Run Step 2's
   command from `<dir>` with those copied paths. When the run completes,
   run `tools/sync-to-main.sh` from `<dir>` so its toy reaches the main
   checkout's `toys/` (no Stop hook runs there), and record that path as
   the round's toy directory. The round's name takes the next suffix (`<title> v<NN>`).
   Record the attempt in `rounds`, set `loop.attempt`, `loop.wish_id`,
   `loop.source_commit` and `loop.state: watching`.
2. **Watch.** Run `scripts/watch.sh <wish-id>`; it prints a line whenever the
   run's state changes and exits when the run stops. Answer a Reference
   Camera need, resume a `transport` or `inspection-in-progress` stop and
   wait out a `usage-limit` stop exactly as Step 3 says, and keep watching.
   A `complete` run goes to Step 4 as usual.
3. **Diagnose** every other stop (`loop.state: diagnosing`). Gather the
   evidence, never guess it:
   - the receipt: `uv run workshop status <wish-id> --json` (`stop_category`,
     `needs`, `blocked_reports`, `reference_conflicts`,
     `contract_amendments`);
   - progress: `scripts/tally.py <wish-id> --json` (`locked`,
     `repeated_print_defects`) against the previous attempt's;
   - cost: `scripts/tokens.py <wish-id> --json` (`cost_units`), added to
     `cost_units.by_attempt`;
   - the Component Workers' and the root's transcripts and the component
     rounds, for what a worker reported blocked and what a repeated print
     defect is made of.

   Write the evidence to `build-a-toy/r00/attempt<N>-<id>/evidence.json`
   (with the run's `LESSON-PROPOSALS.md`, if any, beside it for Step 8),
   classify it with `ledger.py classify` on that file, and record one `stops`
   entry with the class, the evidence and the progress.
4. **Fold in-run amendments** into the contract, whatever the class (below).
5. **Fix** by class (the table below), then run `ledger.py next`. It
   prints `resume-amendment` when the stopped run can take the fix as an
   owner amendment (below); otherwise set `loop.state: launch` once nothing
   is pending.
6. **Check the stop conditions** with `ledger.py next`. It prints
   `ask-owner` with every reason that holds; otherwise the next pass
   starts at 1.

### Diagnosis classes

Each stop is classified from evidence into exactly one class. The order is the
precedence: a budget stop whose evidence also shows a contradiction is a
Contract Contradiction (Broken God attempt 15 stopped on `budget` with a
worker blocked on two rows).

| Class | Evidence | What the loop does |
|---|---|---|
| Camera need | a Reference Camera mismatch `need` | Step 3's path, unchanged |
| `contract-contradiction` | a `need` quoting contradicting statements, a Blocked Report open or waiting (except at a progressing attempt's first budget stop with no other such evidence: the raise gives the root its turn to answer), a Component Worker's report quoting rows that cannot both hold, or a repeated print defect that a contract row forces | Fix it at the root (below); resume the stopped run with an invisible fix as an owner amendment, else relaunch |
| `reference-mismatch` | an image contradicts the contract or the camera beyond what a Reference Conflict absorbs | Fix the image with `design-a-toy` Stage 3b; it is a visible change |
| `tree-defect` | a `need` beginning "Tree defect" (ADR 0092 decision 10): the sealed Assembly Tree itself is inconsistent. A labelling slip (bodies not matching a sound tree) is not one; it is a failing gate the run repairs (Q28) | Log a `TREE-ISSUES.md` row (Step 3) and ask the owner; never repair the tree or relabel around it |
| `harness-defect` | Workshop itself went wrong: a false stop, a miscount, a guard or tool refusing valid work | Open an issue, fix and merge it (below) |
| `budget-progressing` | `stop_category` `budget`, and more Components locked or fewer repeated print defects than the previous attempt, with no raise yet in this attempt | Resume once with the cap raised by 100M tokens: `uv run workshop resume <wish-id> --max-tokens <limit + 100000000> --turn-minutes 360 --json`, with `--check-motion true` when the run has it; record `budget_raised: true` |
| `other` | anything else, including a second budget stop in one attempt | Ask the owner; when the owner raises the token cap, record `budget_raised: "owner"` and `owner_decision` `{at, limit_before, limit_after}` (never `true`: that is the loop's one raise), then resume with `--max-tokens <limit_after>`. A later budget stop in the attempt is still `other` |

### Fixing a Contract Contradiction at the root

Never answer it inside the run, and never pick one statement over the other
in a brief. (A contradiction the run's own Contract Amendment removed is not
one of these: fold it as above.) Fix the contract:

1. **Amend the contract** with the smallest change that removes the
   contradiction, in `design-a-toy`'s resolution order (Stage 3c and 3d).
   Back up the current contract and references, write
   `build-a-toy/drafts/amend-<x>-notes.md`, add `amend-<x>` to
   `contract_versions`, and record a `contract_contradictions` entry: both
   rows verbatim, a `signature` of `<check>:<component>` (the
   `design-a-toy` check that covers this class, and the Component), and the
   amendment.
2. **Re-audit the whole contract** with `design-a-toy` Stages 3a (the
   Contract Proof on the amended contract, with the Proof Critic asked
   again when a shape, size or position changed), 3b (for every image the amendment touches), 3c
   and 3d: every Component and every check, not only the changed row. Record the notes' path in `reaudit`. A new
   contradiction the re-audit finds goes into the same amendment.
3. **Give `design-a-toy` a check that would have caught it**, when it has
   none: open a harness issue and fix it like any harness defect, and record
   it in the entry's `design_check`. The swept-volume-over-ceiling check in
   Stage 3c is the first such check (attempt 15).
4. **In a seeded toy, rebuild and re-seal the kept Proof** (ADR 0096).
   Rebuild the Proof in `<contract-dir>/proof` from the amended contract,
   then run `proof_diff` against the last Approved Proof's `approved/`.
   Within tolerance, re-seal with `seal_proof.py seal` without waiting for
   the owner. Over tolerance the change is visible: ask the Proof Critic
   again, decide it yourself, and re-seal with `--approved-by build-a-toy`,
   never the owner's name (ADR 0096's 2026-11-05 amendment). An in-run
   (ADR 0085) amendment folds back as below; `proof_diff` refuses one that
   changed the shape.
5. **Apply it** by the decision rule below.
6. **Resume the stopped run with it when it is invisible.** Once every
   Contract Contradiction of the attempt is applied, invisible (`visible:
   false`) and nothing else is pending, `ledger.py next` prints
   `resume-amendment`. Resume the run that stopped instead of relaunching,
   so its locked Components keep their locks:

   ```bash
   uv run workshop resume <wish-id> --amend-contract <contract-dir>/CONTRACT.md \
     --turn-minutes 360 --json [--check-motion true]
   ```

   The host records it as an Owner Contract Amendment (issue #100): it
   refuses anything beyond requirement text, Interface text and prose, keeps
   the run's sealed name line (so the root file's own `Name this toy
   exactly` line, or none, is fine) and unlocks only the Components whose
   own rows changed. Fold the run's applied in-run amendments into
   `CONTRACT.md` first, as `ledger.py next` requires, or the file would undo
   them. On success set each entry's `resume: resumed` and
   `loop.state: watching`, and keep watching the same attempt. A run
   materialized before #100 refuses it ("materialized before owner contract
   amendments") and nothing is recorded: set `resume: refused` and launch
   the next attempt. A visible change redraws an image, which only a new
   attempt seals, so it is always relaunched.

### Folding in-run Contract Amendments back

A run may amend its own contract when a Contract Contradiction's fix is
invisible: the Workshop Manager proposes it and a fresh Contract Reviewer
confirms it (ADR 0085). The run builds to the amended rows, but the toy's
`CONTRACT.md` does not change, so the next attempt would meet the same
contradiction. After every attempt, complete or not, fold each applied
amendment back:

```bash
uv run workshop status <wish-id> --json > build-a-toy/r00/attempt<N>-<id>/status.json
python3 .claude/skills/build-a-toy/scripts/ledger.py fold <contract-dir>/CONTRACT.md \
  build-a-toy/r00/attempt<N>-<id>/status.json --attempt <N> --out build-a-toy/drafts/amend-<x>.md
```

It replaces each amended row's text inside the `design-contract` block and
leaves every other byte of the contract as it is; a change already in the
contract is skipped. Back up `CONTRACT.md`, review the draft, then copy it
over `CONTRACT.md` and add `amend-<x>` to `contract_versions`. Append each
printed entry to `in_run_amendments` with `contract_version: amend-<x>`. It
needs no owner approval (the run's Contract Reviewer found it invisible) and
no separate re-audit beyond the Contract Proof (Stage 3a) on the folded
contract and Stage 3c and 3d on the rows it changed. A change
`fold` refuses (the row no longer reads as the run quoted it, because an
outer-loop amendment changed it since) is folded by hand, leaving `folded:
false` until it is; `ledger.py next` lists it as pending. A refused
in-run amendment is a `need` like any other and is diagnosed by class.

An applied amendment may also name Guide Image panels it makes wrong
(`guides_wrong` in its review, printed as "Guide Image to redraw", ADR 0089).
They never stopped the run. Before the next attempt, redraw each named panel
with `design-a-toy` from the folded contract, and list the changed Guide
Image in the report; the run is not relaunched for it alone.

### Decisions: the loop answers every contract need itself

The owner's rule: only the agent that drives the build knows what the
contract meant, so the loop decides every Contract Contradiction fix itself,
visible or not, and never stops to ask which option to take.

A change is **visible** when a reference image would have to be redrawn
because of it. Redraw the images with `design-a-toy` Stage 3b in the same
pass, set the entry's `approved` to `agent <date>`, apply it, and set
`applied: true`. Afterwards, put each visible change in the report: the
contradiction, the decision, and the old and new image paths.

An **invisible** change (a clearance, a print stance, hidden geometry, a value
the images do not show) is applied the same way with `approved` set to
`not-needed`.

`owner <date>` records a change the owner decided before the loop.

### Harness defects: fixed through a PR the owner merges

1. Open the issue with `gh issue create` and record it in `harness_issues`
   with `opened_by_loop: true`. The loop implements **only** issues it opened
   itself, and merges none.
2. Implement it in a subagent, in a fresh light worktree from `origin/main`
   (`uv run python tools/build_worktree.py <dir> --at origin/main -b <branch>`;
   `status: implementing`), following the repository's `AGENTS.md`.
3. Run the full test suite:
   `uv run pytest`.
4. `git fetch origin && git rebase origin/main`, run the suite again, push
   the branch, and open a PR with `gh pr create`. Never push to `main` and
   never force-push. Record `status: pr-open` and the `pr`; `ledger.py next`
   then prints `ask-owner`, because merging needs the owner's OK.
5. When the owner has merged it, record `status: merged` and the
   `merge_commit`. A conflict with someone else's change on `main`
   (`status: conflict`), or a test failure it cannot fix (`status: failed`),
   also stops the loop.

The next attempt then runs from a fresh worktree at the new `origin/main`.

### Delivering a fix to a running run

A merged tool fix reaches a stopped run that should continue, not restart,
only through `workshop resume --refresh-tools`. That rewrites every host tool
the run carries from the checkout the command runs in, so a refresh from
`main` also brings every other tool change merged since the run started, and
those can stop the run (Broken God attempt 18 lost every locked Component's
review to unrelated sheet-review gates). Never refresh a running run from
`main`. Refresh from the run's own source commit plus only the fix:

1. Make a branch at the run's source commit, the `loop.source_commit` of its
   attempt:
   `uv run python tools/build_worktree.py <dir> --at <source_commit> -b refresh/<wish-id>`
   (no inputs: a resume reads only what the run sealed).
2. Cherry-pick only the fix's commits onto it (`git cherry-pick <sha>...`).
   Resolve a conflict toward the source commit; never pull in a second
   change to make the fix apply.
3. From that worktree, list what the refresh would change without
   rewriting anything, naming the skill tree the fix touches:
   `uv run workshop resume <wish-id> --refresh-tools --dry-run --refresh-tree <tree>`.
   Every changed file is listed by path with its old and new sha256. A
   `WARNING` names any tree beyond the named one; if a listed change is not
   part of the fix, fix the branch and list again.
4. Refresh and resume from the same worktree with Step 3's resume command
   plus `--refresh-tools --refresh-tree <tree>`, and record the branch, its
   commits and the listed files on the stop the fix answers.

### When the loop stops and asks

`ledger.py next` prints `ask-owner`, with every reason that holds, when:

- a Contract Contradiction it already fixed comes back: a later entry has the
  `signature` of one already applied;
- 3 consecutive attempts made no progress: none locked more Components or had
  fewer repeated print defects than the attempt before it;
- the cumulative cost passed `cost_units.cap`, 100 cost units for the toy
  unless the owner set another cap;
- a harness fix's PR awaits the owner's merge;
- a harness fix fails tests the loop cannot fix, or meets a merge conflict.

Set `loop.state: awaiting-owner` with those reasons in `loop.awaiting`, and
tell the owner in a few plain lines, with the review page's link when there is
one. Record the owner's answer where it clears its reason:
`recurrence_acknowledged` on the contradiction that came back,
a new `cost_units.cap`, `loop.no_progress_cleared_through`, or the harness
issue's new status. Then clear `loop.awaiting` and run `ledger.py next`
again.

Done when, for each pass, the ledger shows:

- every stop of the attempt in `stops`, with a class from evidence;
- every Contract Contradiction in `contract_contradictions` with its rows, its
  amendment, its re-audit and its `design-a-toy` check;
- every applied in-run Contract Amendment in `in_run_amendments`, folded
  into `CONTRACT.md`;
- every harness issue the loop opened in `harness_issues`, with its PR,
  merged by the owner or stopping the loop;
- the attempt's cost in `cost_units`;
- `ledger.py check` valid, and `ledger.py next` printing either the next
  attempt's `launch` or `ask-owner` with its reasons.

The loop ends when an attempt conforms and is published by Step 7 (`loop.state:
done`), or when the owner stops it (`stopped`). Either way it runs Step 8.

## The report

End every stop, whether it conformed, hit the cap, did not converge or ran
out of budget, with:

- each round's wish id, toy directory, and finding ids;
- which findings were **unverified** rather than failed;
- every contract need the build answered, visible ones with their old and
  new image paths;
- what was published, if anything, and how it was confirmed;
- the Wiki Rules Step 8 pushed upstream, with the commit, or "none".

## Check before you report a build
1. The build keeps the chosen concept's defining traits: piece count, build method, and motion or none. (Why: the peacock v1 lost its plug-in feathers to gears, and 8 rounds were thrown away.)
2. It conforms with zero findings, and anything unverified is named as unverified.
3. Nothing went live: publish, import, price and MakerWorld each need Tam's word.
4. The report gives VN-time ETAs and the next step Tam must decide, as numbered options.

## Corrections (dated, newest first; Tam's words)
- 2026-12-01: "chỉ sửa lại chỗ layer… thôi mà?" ("it's only a fix to the layer, isn't it?"). A small fix is a small, fast run, not a full rebuild.
- 2026-11-23: "nhớ giữ version cũ không touch vào làm version mới" ("keep the old version untouched and make a new version"). Back up v1. A fix is a new version.
- 2026-11-22: "cứ làm thoải mái tôi đâu có fix khối lượng bao nhiêu gram hay phải dưới 1 pricing nào đâu" ("go ahead freely; I never set a gram limit or a price ceiling"). There is no weight or price budget. Never shrink a design to fit one.
- 2026-11-22: "Lúc nãy tôi nói bạn tự quyết là cho build cad" ("when I said decide yourself, I meant the CAD build"). How to build or fix is my call. Imports, even drafts, are Tam's call.
- 2026-11-22: shoebill "dùng blender build cad cho giống với ảnh concept" ("build the CAD in Blender so it matches the concept image"). Organic shapes go through the Blender lane.
- 2026-11-19 peacock: "tôi đâu muốn có bánh răng chuyển động" ("I never wanted moving gears"). Never add a mechanism the chosen concept does not show.
- 2026-11-08: a run that hits max rounds with a green gate ships its best-likeness green snapshot.
- 2026-10-31: "build quá tốn time và token nhưng vẫn không đúng expect" ("the build cost too much time and tokens and still missed"). Diagnose drift early, not after many rounds.
- 2026-10-25: supports are allowed where a part needs them. Two parallel builds at most, each capped at MemoryMax=7G.
- 2026-10-16: every "build CAD" or "fix CAD" request goes through text-to-3d-pipeline (`t3d`), not this Workshop loop. This skill is for Workshop toys that already have a Design Contract.
