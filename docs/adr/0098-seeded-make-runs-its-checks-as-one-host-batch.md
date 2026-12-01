# ADR 0098: A seeded Make runs its checks as one host batch, and the model works only on a failure

- **Status:** Proposed on 2026-11-07. The owner answered all six open
  questions the same day; the answers are folded into the decisions below
  and listed under "Owner decisions". The first implementation merged in
  PR #234; the whole-batch seal, the `parts/` exporter and the Make
  record's batch summary are on branch `seeded-batch-complete`. The
  section "Implementation status" says what is built and what is still a
  target.
- **Amends:**
  - [ADR 0096](0096-the-approved-proof-is-the-build.md), for seeded runs:
    - decision 2, "What the run still does": who runs those checks;
    - the seeded Make order (`make-seeded.md`);
    - decision 1b and amendment item 5: what the Approved Proof must carry.
  - [ADR 0061](0061-spark-make-owned-verification.md), for seeded runs only.
    Make's own verification is run by the host instead of the native
    Manager. It is not a second run of it.
- **Relates to:**
  - [ADR 0049](0049-product-wide-token-budget.md): the token budget is
    unchanged. A Make with no native turn spends no tokens.
  - ADR 0012: one native session per run, and Goals.
  - ADR 0081: carried reviews.
  - ADR 0082: Interfaces.
  - ADR 0095: powered toys.
  - Issue #227: the Proof should run `bought_model`.
- **Evidence:**
  [docs/research/seeded-build-cost-2026-11-07.md](../research/seeded-build-cost-2026-11-07.md).

## Context

ADR 0096 made the owner-approved Contract Proof the build. A seeded run
should only certify it and package it. The first large seeded toy, the
Sunset Slider Night Light (24 Components, powered, moving), shows that it
does much more than that:

- **Attempt 2 cost 13.98 units** in its native root session: 731 model
  calls at an average context of 135K. Attempt 1 cost 8.31 units. That is
  22.3 units of Make for a shape the owner had already approved, against
  56 units for the whole design.
- **Cost is the number of calls times the context re-read on each one.**
  Cached reads are 70% of the money; output is 16%.
- **30% of the calls (221; 4.11 units) only ran a deterministic tool and
  read its result.** Examples: 24 component rounds that each said "locked,
  exact", interface checks, `wait_for` polls on long checks, hash
  comparisons and the finalizer.
- **131 calls (2.26 units) read the source of a host tool** to learn what a
  gate or the finalizer wanted. In the `make-contract-invalid` rejection
  loop, 97 of 135 calls were reads.
- **The seed did not carry the checks' inputs.** The Manager wrote
  generators in the run for:
  - the power manifest, mounts, validation envelopes and Bought Part
    placements;
  - the motion manifest, which design had run 14/14 but not sealed;
  - the production occurrences;
  - the product renders and motion states;
  - `spark-source.json`;
  - the part export.

  Debugging those inputs, not checking the shape, is where most of the
  money went.
- **Every real defect was reported by a deterministic check in its own
  words.** They were:
  - the drive-frame lead hole against the switch wire (`check_mount` and
    assembly interference);
  - the gear-mesh contradiction (`make_round --interface`);
  - two `bought_model` harness defects.

  No model judgement found any of them. The one model repair, a Component
  Worker on the drive frame, cost 0.10 units in 9 calls at 37K context.

So the expensive part of a seeded build is a model driving deterministic
tools on a large context. That job belongs to the host.

## Decision

### 1. The Approved Proof carries every check's input

`seal_proof.py seal` refuses a Proof that lacks an input a seeded batch
would need for its contract. All of these are the toy's own numbers, which
only design knows. ADR 0096 amendment item 5 makes the same argument for
the spec and the three audits.

| Input | Required when | Written and gated in design by |
|---|---|---|
| `measure/motion.json` | the contract has a motion plan, or the run will freeze `check_motion: true` | the Proof, passing `check_motion` (design already runs it; today it is left in `/tmp`) |
| `measure/power.json`, `measure/mounts.json`, `ref/validation/*.step` | schema 10 `electrical` | the Proof, passing `check_power` and `check_mount` (`measure/electrical/` is written by final verification, an output, not an input) |
| `measure/bought-placements.json` | a Bought Part with a `model` or a `pose` | the Proof, passing `bought_model.py` (issue #227) |
| production occurrences in `proof.step.py` (colour-named, as the finalizer reads them) | always | the Proof; checked in the run by the finalizer, which design cannot run (see "Implementation status") |
| `SEED-PRODUCT.json`: `title`, `summary`, `concept` and `research` | always | the Proof; the owner sees the summary at Stage 4 (owner decision 3). The run's `product.json` and Spark source are composed from it |
| `snap/iso.png`, `snap/signature.png` | always | the Proof, the renders the owner approves |
| the motion review (`snap/MOTION-REVIEW.json`, `snap/MOTION-EVIDENCE.json`, `snap/motion.gif`) | a moving toy | the Proof Critic, on the Proof's motion presentation (owner decision 1) |

- **The manifest covers them.** The seed manifest and `APPROVAL.json` list
  these files by sha256, as they list the three audits today. A seed whose
  inputs are missing or stale is refused at seal time, not discovered in
  the run.
- **`seal_proof` runs the whole batch once in design (owner decision 5).**
  It uses `--dry-run`
  against the Proof project, with the same script and tool bytes that
  `APPROVAL.json` binds. A Proof that fails it cannot be sealed. That is
  where the drive-frame lead hole should have been found, at design cost and
  in design's context.

### 2. One deterministic script runs every re-verification

`workshop.make.seeded_batch` is materialized into the run with the other
make-round tools. It is frozen with them, and its sha256 is recorded in
`MAKE-OPTIONS.json`.

- **How it runs.**
  - It runs inside the run's sandbox, as the run user.
  - It uses the run's materialized tools, never the Workshop checkout.
  - It gets no effect credentials.
  - The make_round guard issues its component-round nonces as host state,
    as it issues the Manager's today.
- **What it does, in a fixed order of dependency layers.**
  1. **Project.** It copies the seed into the CAD project. It installs
     `print_details.py` and the Print Sheets, comparing bytes with the seed.
     A changed library rebuilds, and a changed shape is a seed deviation
     (ADR 0096 decision 1b).
  2. **Shared Helpers.** It runs the freeze (`make_round --shared-helpers`).
  3. **Components.** It runs every component round, with its print gates at
     the frozen nozzle, `posed` and `datum`, and the `proof_diff` against
     `seed/approved/`.
  4. **Interfaces.** It checks every Coupled Interface
     (`make_round --interface <id>`) and every separable Keep-out Envelope.
  5. **Bought Parts and power.** It runs `bought_model.py`, `check_power`
     (`--powered`) and `check_mount`.
  6. **Motion.** It runs `check_motion` on the sealed manifest, then the
     motion presentation.
  7. **Assembly.** It runs the assembly round and the product renders
     (`snap/iso.png`, `snap/signature.png`). It carries the assembly review
     (`--carry-assembly-review`) and the motion review.
  8. **Final.** It runs `make_round --full` (`verify_project --print-gates
     --powered` and the rest), and the STEP export and parts.
  9. **Package.** It writes `product.json` from the sealed fields, writes
     the receipts' inputs, and runs the Make finalizer
     (`stage_proposal.py make`).
- **Every failure in a layer is reported at once (owner decision 4).**
  Within a layer, every check runs even when one fails. A layer whose inputs failed does not run.
  The model then sees every independent failure in one report.
- **What it records.** For each step it records in the run's
  `work/seeded/seeded-batch.json`, beside the Spark source and outside the
  product tree, because the finalizer seals that tree's manifest as the last
  step and the gate's rerun follows a native finalizer (the design plan
  still writes `measure/seeded-batch.json` in the Proof; amended
  2026-11-08, PR #250):
  - the argv and the sha256 of the tool;
  - the exit code or signal, and the duration;
  - the paths and sha256 of every report the step wrote.
- **What it never does.**
  - It never edits a source file.
  - It never retries a failed check with other options.
  - It never decides that a failure is acceptable.
- **Deadlines.** It takes the frozen check deadlines, so one check cannot
  spend another's budget. In attempt 2 the motion sweep used up
  `verify_project`'s shared 600 s, and every print gate was recorded
  `unverified`.

This is gate execution in a fixed order, the same commands the Manager
types today. It holds no prompt, reasoning, repair or scoring. It is not an
agent framework, and the host does not loop on it (decision 4).

### 3. A passing batch accepts Make with no native turn

When every step exits 0, the host proceeds as for any Make proposal:

- it checks the finalizer's `made.json` and `agent-outcome.json`;
- it runs `verify_made_seed` with its own `proof_diff`;
- it checks the power report (ADR 0095) and the seed binding;
- it accepts Make.

The Make stage records `executor: "host-batch"`, zero native turns and zero
tokens. Release follows as today. This is the same shape as ADR 0061's
host-only Release: a stage with nothing left to decide creates no native
turn.

### 4. A failing batch invokes the native session with the exact report

- **Which failures go to the model.** When a step fails a check (exit 1,
  with its report written), the host launches the run's native session, or
  resumes it if it exists. The Make Goal is unchanged: the finalizer
  succeeds. `STAGE.json` carries `seeded_batch_failure`, which holds:
  - every failing step's argv, exit code, report path and sha256, and a
    bounded verbatim excerpt of the check's own words;
  - the steps that passed, bound by hash, which the model must not rerun.
  - the rules that still hold: seed deviations, `--record-unlock` with a
    verification quote, Component Workers, and needs for a Contract
    Contradiction.
- **Which failures stop the run instead.** A step that does not fail a
  check is a harness or environment failure, never a model task. That
  covers:
  - a signal, or an exit other than 0 and 1;
  - an import error or traceback in tool code;
  - a timeout.

  The run stops with a need for the operator, with the step's log. Examples
  from this toy: the libexpat import failure that the Manager patched with
  `LD_PRELOAD`, and `bought_model` defects #225 and #228.
- **What the model does.** It repairs only what the report names. It may
  rerun a single check to confirm the repair. Then it proposes Make as
  today.
- **The host gate on that proposal is the batch.** The host reruns the batch
  on the proposed bytes. Steps whose input hashes are unchanged reuse their
  recorded results. A failure is a host gate rejection carrying the new
  report, through the existing `host_make_proposal_rejection` path. The
  model therefore never polls long checks. Only the host loops, and it
  loops on deterministic gates, under the frozen token budget, as it
  already does on rejected proposals.

### 5. Context hygiene for the turns that remain

- **Start small.** A repair turn reads `STAGE.json` and a short
  `seeded-repair.md`. That card maps each batch step to the one reference
  section its repair needs. The turn does not read the 690-line `make.md` or
  the 850-line make-round card up front.
- **The report explains itself.** Every batch step's report must name what
  failed, where, and by how much, in words a repair can act on. A report
  that sends the model into a tool's source is a harness defect, filed as
  one. The vague `make-contract-invalid` is the first case, tracked
  separately. The run boundary already forbids reading the Workshop
  checkout. Reading materialized tool source is allowed but is measured:
  `seeded-batch.json` notes each step whose repair turn read it.
- **Component repairs go to Component Workers.** The root stays a
  dispatcher: it hands a worker the failing Component's report and its
  inputs, as ADR 0077 does, and keeps its own context near the size of the
  report. The drive-frame repair (9 calls, 37K context, 0.10 units) is the
  target shape.
- **No long waits in the model.** Long checks run in the host batch, so no
  `wait_for` poll re-reads the context while a sweep runs (26 polls, 0.47
  units in attempt 2).
- **No compaction should be needed.** A repair turn that grows past about
  60K context is itself a signal: the report was not enough.

### 6. What does not change

- **Host-verified bytes and gates.** Every gate still runs again in the run,
  on the sealed bytes, at the frozen nozzle and tool bytes. The host's own
  checks run as today: `verify_made_seed`, `proof_diff`, the power report
  binding and the seed manifest binding. The batch's records are evidence
  the host reads. They are never a substitute for those checks.
- **Seed deviations.** These work as ADR 0096 and its amendment decide:
  - a change within tolerance relocks on the approval;
  - a change over tolerance goes through one Component Worker and one
    Component Reviewer, with Shape Rounds counted;
  - every deviation is listed on the receipt and in `workshop status
    --json`, and a visible one is shown to the owner before publication.

  A deviation's review is the only model judgement that can remain in a
  seeded run, and it is the same reviewer as today.
- **The model never judges acceptance.**
  - The assembly review is carried from the owner-approved `CRITIC.json`,
    as today.
  - The motion review is carried from design (owner decision 1).
  - The batch decides nothing.
  - Acceptance is the host's, on exact bytes.
- **Frozen-run compatibility.**
  - Only new seeded runs that freeze `seed.batch` (`MAKE-OPTIONS.json`
    schema 4) get the batch.
  - Unseeded runs, runs sealed before this ADR, and resumed runs keep the
    protocol they materialized. That includes the Sunset Slider's current
    attempt.
  - A seed sealed before decision 1 lacks the inputs. It is refused for
    every new launch, `workshop wish` and `workshop fix --seed-source`
    alike, with a message that names the missing inputs and the re-seal
    path (owner decision 2). A run already started from such a seed is
    not a new launch: `workshop resume` never revalidates the seed
    directory and keeps the frozen seeded Make it materialized. That
    includes the Sunset Slider's run `wish-20261107-084342-533c8a5b`.
- **Lifecycles and runtimes.** Spark only, as ADR 0096 decides. The batch
  needs nothing from the runtime, so Codex and Claude Code behave the same.

## Expected cost

| Seeded Make of this toy | Model calls | Units |
|---|---:|---:|
| Measured, attempt 2 (root and subagents, to 15:34) | 785 | 14.81 |
| Measured, attempt 1 | 385 | 8.31 |
| Proposed, batch passes | 0 | 0 |
| Proposed, one real Component defect (the drive-frame case) | about 15-40 | about 0.3-1.2 |
| Proposed, a contract need | 0 in Make; the answer is design work | design's cost |

- **The 0.3-1.2 estimate is built from measured parts.**
  - A fresh root turn on a small context, reading `STAGE.json` and the
    report, then dispatching: 5-15 calls at 30-60K context, about 0.006-0.012
    units a call.
  - The Component Worker's repair: 0.10 units, measured.
  - A Component Review if the repair is over tolerance: 0.1-0.45 units, by
    the review subagents measured in this run (0.13-0.45 a round).
  - Host batch reruns: no tokens.
- **Design cost rises.** The Proof writes and gates the power, mount,
  placement and motion inputs, and the critic judges motion. In this run the
  same work cost 1.27 units (phases 5-6) plus part of phase 7, much of it
  reading. In design, the Proof writes them with the context it already
  has. The estimate is +1-2.5 units per powered, moving toy, and it is not
  measured. A static, unpowered toy adds almost nothing.
- **Net for a toy like this one.** About 12-14 units saved per attempt.
  There is also a further saving: an attempt that a harness defect stops
  now stops without spending model tokens, where attempt 1 spent 8.31 units
  across three such stops.
- **What this does not fix.** The rejection loop (3.49 units, 25% of
  attempt 2) is fixed separately by a precise rejection report. Under this
  ADR it would not arise on the pass path, because the finalizer runs in the
  batch. Wall-clock compute is unchanged: the same sweeps run, in the host
  instead of behind `wait_for`.

## Considered options

- **Keep the Manager, only trim its context.** This means a shorter card,
  no source reading and workers for repairs. It might halve the cost per
  call, but 221 tool-only calls and the input authoring stay. It is
  rejected as the whole answer, and kept as decision 5 for the turns that
  remain.
- **Host batch, but always start a native turn to finalize.** A cold root
  turn costs about 0.5 units just to read the stage and skill (phase 1),
  and it would re-read the batch report to agree with it. Rejected:
  nothing is left to decide on a pass.
- **Let the batch write the missing inputs.** It would derive `motion.json`
  from the spec and placements from the contract. Rejected: those are the
  toy's own numbers. Deriving them is modelling, and modelling belongs to
  the Proof, as ADR 0096 amendment item 5 decided for the spec.
- **A Python repair loop that re-prompts the model per failure.** Forbidden
  by AGENTS.md. The host here only reruns deterministic gates on a
  proposal, a path it already has for rejected proposals.

## Consequences

- **A seeded Make that passes costs compute, not tokens.** The receipt says
  "certified by host batch; 0 native turns".
- **The Approved Proof grows.** Design must run `check_power`,
  `check_mount`, `bought_model` and the motion presentation, and seal their
  inputs. This is the right place for them: a defect found there costs a
  Proof round, not a build.
- **More failures stop for the operator.** A harness defect now stops the
  run before any model spends tokens on it. That is the current practice
  for `build-a-toy` (fix the harness, refresh the tools, resume), with no
  model diagnosis first.
- **The batch is a new trusted tool.** It needs contract tests for:
  - the layer order;
  - reporting every failure within a layer;
  - classifying exits;
  - reusing a step by its input hashes;
  - refusing a seed with missing inputs;
  - frozen runs never getting it.

  Deterministic fakes are needed for CI.

## Owner decisions (2026-11-07)

1. **The motion review is judged by the Proof Critic in design** and
   carries into the run like the assembly review. A seeded batch runs no
   in-run motion critic. The sealed review must name the same concept hash
   the run's carried signature review binds, so design seals the product
   source (concept and research) the run's `spark-source.json` is composed
   from. The run's carried assembly review names its reviewer `the owner
   (Approved Proof)`, and `motion_presentation`'s carried rule needs the
   motion review to name a different one, so the Proof Critic writes it
   under its own name. `seal_proof` refuses a motion review the run could
   not carry: the owner's reviewer name, rounds outside 1 to 4, another
   concept hash or stale evidence.
2. **Seeds sealed before this ADR are refused for new launches** (option
   b). `validate_seed`, which only `workshop wish` and `workshop fix
   --seed-source` call, refuses an approval that does not record every
   check input its contract needs. The message names each missing input,
   says to re-seal through design-a-toy, and gives the re-seal path:
   `seal_proof.py inputs DIR --contract FILE` lists what is missing and
   which design step writes each, and `seal_proof.py seal` then writes an
   approval that records them. Runs already in progress keep their frozen
   rules on `workshop resume`.

   *Why (b) and not today's model-driven path.* A launch that has not
   started has spent nothing. Refusing it costs one re-seal in design,
   where the Proof's context already holds the numbers the inputs need.
   Running it would rebuild those inputs inside the run, the 4-8 units per
   attempt this ADR removes, and keep two seeded Make protocols alive for
   new runs. A run in progress has already spent its tokens and froze its
   protocol, so changing it on resume would break ADR 0096's
   frozen-run rule for no saving.
3. **The Proof writes the `product.json` title and summary**, and the
   owner sees the summary at Stage 4. The batch copies them; it composes
   no shop copy.
4. **A report carries every independent failure in its layer.** Dependent
   layers are skipped and named as skipped.
5. **`seal_proof` runs the whole batch in `--dry-run` before sealing.** The
   compute is spent in design, once per seal.
6. **Subagent tokens are counted.** Checked against the Sunset Slider run
   on 2026-11-07, read-only. The Claude adapter reads each request's usage
   from the stream, and subagent requests arrive on the same stream
   (`--forward-subagent-text`). The budget records them under the root
   invocation's one thread:
   - invocation 1 was recorded at 78.99M tokens. The transcripts give the
     root 76.94M and the subagents 1.01M by then, with the rest in
     compaction requests, which are counted through `modelUsage`;
   - the budget stop at 12:57 recorded 100.02M against 98.76M of root and
     subagent transcript usage at that time.

   "One thread" in the status is the session, not the root alone. One
   anomaly was found and is reported separately: since the operator's
   resume at 14:50 (`--max-tokens 200000000`), `native-budget.json` has
   stayed at 100,022,292 tokens and 3 invocations. Over the same time the
   transcripts show about 4.97M more root tokens and 0.29M more subagent
   tokens, and `native-progress.json` keeps updating. Usage of a resumed
   invocation may not be recorded, which would let a resumed run spend
   past its cap. Its cause is not yet known.

## Amendment 2026-11-17: the seal fails fast and reuses its print gates

**Why.** Eight Amsterdam kit seals failed over more than a day. Each spent
about 90 minutes on the batch's print gates (5,330 s on seal 8), then
another hour in final verification, and died on a check that takes seconds
or minutes: a spec number, a layout limit, the Assembly Tree, a Sheet, the
Manual. None found a product defect. Two causes:
- the cheap final gates ran after the print gates;
- the seal passed no previous record, so the print gates reran on every
  seal. And their key bound `params.py`, `features/` and the part files
  but not the kit modules those files load with `importlib`.

**Decision.** The checks and their thresholds do not change; only their
order and reuse do.

1. **A preflight layer.** The design plan gains a `preflight` layer, after
   the project dry run and the Shared Helper freeze and before the
   components. It runs final verification with the design plan's own argv,
   except that `--preflight-only` replaces `--print-gates`. That runs the
   final gates up to and including the kit gates, in final order:
   - check_layout and generation;
   - the preflight audit group: check_fit, the project audits,
     check_spec_numbers and check_spec_format;
   - the kit's tree, Sheets, print layout, Print Sheet and Manual gates.

   It skips mount, power, motion, inspection, the orthogonal views, the
   Bought Parts model and the print gates. Reasons: the power layer's model
   build runs after the components, and the views and inspection are not
   cheap. `--preflight-only` is refused with `--quick` or `--print-gates`
   and never reuses a prior verdict. Its report (`measure/design-preflight.md`)
   says `preflight`, and it is never accepted as final verification. Full
   final verification still runs every gate afterwards, the cheap ones
   again, so its record stays complete.
2. **The seal checks spec files before the batch and the print-gates
   summary after it.** The spec and audit files are checked before any
   batch step. The print-gates summary is checked after the batch's print
   gates ran or were reused. A separate print-gates run before the seal is
   no longer needed.
3. **An exact reuse key.**
   - The key binds `@sources`
     (`workshop.make.batch_sources.source_closure`):
     - the static import closure of the part files;
     - every project Python file, if any module in that closure loads code
       dynamically (`import_module`, `spec_from_file_location`, `exec`, …)
       or fails to parse;
     - every project data file.
   - Outputs, evidence, Markdown, STEP, images, the review records and
     `approved/` are excluded.
   - The print-gates key also binds the contract, the skills' `LOCK.json`,
     make_round's bytes, its argv and `WORKSHOP_FIT_TABLE`.
   - A recorded pass is reused only when all of these hold:
     - the key is equal;
     - the summary is still the bytes it recorded;
     - that summary passed outright: `ok`, every build, print and final
       check PASS, Sheets PASS, interference `pass`.
   - Anything else reruns. A FAIL or UNVERIFIED result is never reused.
   - Run plans bind the same closure in their component steps.
4. **`seal_proof.py preflight`** runs the seal's prechecks and the cheap
   layers only, with the seal's options. It records them in
   `measure/seal-preflight.json`. It sets `approved/` aside while it runs
   and always restores it. It writes no `APPROVAL.json` and leaves
   `measure/seeded-batch.json` alone, so a later seal can still reuse its
   print gates.

**Expected cost on the Amsterdam kit** (from seal 8's timings). These are
estimates, not yet measured on a live seal:
- A cheap failure is refused after the prechecks and the preflight, about
  25–35 min: check_fit 384 s, check_landmarks 480 s, kit_tree 536 s, plus
  Sheets, layout and Manual. The old order took 150 min or more.
- A re-seal with unchanged sources, contract, LOCK and fit table skips the
  print gates, saving about 90 min.
- A full first seal costs about 30 min more than before, because the
  cheap gates run twice.

**Status.** Implemented with deterministic-fake tests (order, cheap-failure
exit before print gates, reuse, kit-module key, FAIL/UNVERIFIED/rewritten
summaries, the `preflight` command, `--preflight-only` refusals). Not yet
live-tested on a real seal. Frozen runs keep their tool bytes. Seals made
before this amendment have no reusable print-gates key, so their first
re-seal runs the print gates once.


## Amendment 2026-11-18: the seal runs each kit Component's own tree steps

**Why.** The Miami kit's seal passed, then every component round of its
run failed. A kit's Assembly Tree has two kinds of steps. Steps inside one
Component (a lounger into its slot, a crank onto its pin) are checked only
by the run's component rounds, with `kit_tree.py --component`. Steps
across Components are checked by the assembly round and by final
verification's `kit_tree.py --final`. The design plan turns component
rounds into their print gates, so the seal never ran the first kind. Its
tree report held 4 cross-Component conditions, and the run then found
press-rib, joint-face and pin failures in steps S20 to S64.

**Decision.** For a kit, the design plan's `preflight` layer gains one
`tree:<Component>` step per Component, after the preflight final gates. Each
step runs the run's component-round tree check, using make_round's own
`tree_job` command (`kit_tree.py PROJECT --component ROLE --nozzle N
--json`) without the round's manifest file. A test pins the two commands
together.
- Its reuse key binds the Component's sources, the installed `tree/`, the
  tool's bytes and `WORKSHOP_FIT_TABLE`.
- A failure is a check failure in the cheap layer. `seal_proof.py
  preflight` refuses, and so does the seal, before the print gates spend
  hours.
- No check or threshold changes. A toy that is no kit has no tree steps.

**Status.** Implemented with deterministic-fake tests. On a copy of the
sealed Miami Proof, the step's command reproduces the run's component-round
failures.

**Later (2026-11-27, #394).** A `tree:<Component>` step's deadline follows
its Component's tree load, not the preflight layer's flat hour, and a kit
Component's seeded component step adds the same time to its own deadline
(`seeded_batch.kit_tree_loads`, `tree_seconds`; ADR 0104's amendment of
that date). Kyoto's Gion Canal tree check takes hours at one thread.

## Implementation status

The batch engine, seal and host merged in PR #234. The rest is on branch
`seeded-batch-complete`. All of it has deterministic-fake tests. No live
seeded build has run with the batch yet.

**Built:**

- **Seal (decisions 1 and 5, owner decisions 2 and 5).**
  - `APPROVAL.json` schema 2 records `check_inputs` {path: sha256} and
    the design batch's `batch` record.
  - `seal_proof.py inputs DIR --contract FILE` lists each required input,
    present or missing, and who writes it.
  - `seal` refuses any of these: a missing input, an invalid
    `SEED-PRODUCT.json`, a motion review the run could not carry, or a
    failing design batch.
  - `validate_seed` refuses schema 1 for new launches and names the
    re-seal path. Resume never calls it.
- **The design batch covers the run's whole batch** (`seeded_batch.design_plan`).
  Each step uses the run's own tool:
  - the project dry run;
  - the shared-helper samples (`--contract`);
  - each Component's print gates. A component round's review and seed
    nonce belong to the run.
  - each Coupled Interface's interference and motion check, run on the
    Proof's Components as they stand. This is
    `make_round --interface ID --contract FILE`: nothing is locked, so
    nothing unlocks and no round state is written. It is refused inside a
    run.
  - `bought_model --build --contract FILE`, `check_power` and
    `check_mount`. Outside a run `bought_model` reads the circuit and
    catalogue snapshot from the contract file with the parser a Wish seals
    it with, so they are the ones the run will seal (issue #241). Inside a
    run `--contract` is refused and only `WISH.json` gives them.
  - `check_motion`;
  - final verification with the run's argv plus `--design --contract
    FILE`. This runs every final gate except the signature review the run
    carries, and passes the contract file to `bought_model --final`.
    `--design` is refused inside a run (a `WISH.json` above the project),
    so the run's gate keeps that requirement, and `--design` and
    `--contract` are each refused without the other.
  - a packaging check, `seeded_package check`. Every printed occurrence of
    a multi-part package must be named for a stocked colour and resolve to
    exactly one Component STEP solid, as `parts` will export it. It writes
    nothing.

  Only the assembly round, the carried reviews, `product`, `parts` and
  the finalizer wait for the run.

  It was tried with the real tools on /tmp copies of the Sunset Slider's
  files:
  - On the Proof, four of its five Coupled Interfaces pass. `crank-slot`
    is refused because its pose table moves Components the Interface does
    not join; the seal would now surface that before a build.
  - On the finished run's CAD project, with its signature review removed,
    `verify_project --design` passes every final gate in 12 minutes, and
    `seeded_package check` resolves all 40 parts.
- **Batch engine** (`workshop.make.seeded_batch`).
  - Layers: seed, project, shared-helpers, components, interfaces, power,
    motion, assembly, final, product, parts and finalize.
  - Every independent failure in a layer is reported, and later layers
    are skipped and named (owner decision 4).
  - Exit 0 is a pass. Exit 1 without a traceback is a check failure.
    Anything else is a harness failure: a signal, another exit code, a
    timeout, a traceback, or a tool that cannot start.
  - A pass is reused only for identical argv, tool bytes and input bytes.
    A failure is never reused.
  - Final verification is judged by its report as well as its exit
    (issue #241). `verify_project` gives every geometry analysis one
    shared allowance, 600 s by default; once it is spent the analyses
    left are recorded UNVERIFIED and the command still exits 0. So the
    final step passes `--geometry-seconds`, the final layer's deadline
    less 300 s for the report (3300 s by default), and an exit 0 whose
    report's Result is not PASS (UNVERIFIED, FAIL or no Result line) is
    a harness failure in both the run's batch and the seal's.
  - The `product` step is bound to final verification's report, so a
    repair that reruns final verification is repackaged.
- **Mechanical steps** (`workshop.make.seeded_package`).
  - `prepare` copies the seed's project and installs the run's
    print-details library.
  - `product` writes `product.json`, the Spark source, the root assembled
    copies and a powered toy's README. It copies the assembly package
    from cadgen's `__cadgen__/models/<entry>.step.py/assembly.json`; the
    Sunset Slider run's Manager copied the same file by hand.
  - `parts` writes `parts/<occurrence>.step` for every printed occurrence
    of a multi-part package, so a passing multi-part build needs no model
    turn:
    - a one-solid Component STEP that passed the print gates is copied
      byte for byte, with instances sharing its bytes;
    - a labelled solid inside a multi-solid Component STEP is exported
      on its own;
    - a Bought Part is skipped;
    - an occurrence no Component holds, or more than one holds, is named
      as a check failure, and nothing is written.

    On a copy of the Sunset Slider product, it wrote all 40 parts, and
    each matches the Manager's file in volume and bounding box.
- **Host** (`workshop.workflow.seeded_batch_host`).
  - New seeded launches freeze `MAKE-OPTIONS` schema 4 with
    `seed.batch.tool_sha256`. Resume can neither add nor drop it.
  - Before a Make turn, the host runs the batch in a credential-free
    minimal environment, the same way as the native gate and release
    renders.
  - On a pass, the finalizer proposes with no native turn. A check
    failure starts the native turn with `STAGE.json`
    `inputs.seeded_batch_failure`. A harness failure stops the run with
    `last-harness-failure.json`.
  - At Make evaluation the host reruns the check layers as the gate,
    unless the passing attempt bound the same proposal bytes.
  - Seed component nonces are issued by the host (`issuer: host-batch`).
- **A powered toy's printed-only primary** (ADR 0095, 2026-11-07
  amendment) needs no extra step. For a powered toy whose sealed catalogue
  records models, the final layer's `verify_project` runs
  `bought_model.py --final`, which writes `measure/electrical/printed.step`
  and its record. A batch-finalized build therefore seals it with no
  native turn. `--design --contract FILE` writes the same file on the
  Proof; before issue #241 `--design` skipped `bought_model` silently,
  because outside a run it found no sealed circuit.
- **A re-seal sets the old `approved/` aside** (issue #241). Its copies
  are STEP files no Component builds, which the batch's project check
  refuses. `seal_proof.py seal` moves `approved/` into a hidden directory
  beside the Proof before the batch, and puts it back if the seal
  refuses, so a failed re-seal leaves the previous `APPROVAL.json` and
  `approved/` whole.
- **`bought_model --build` is reproducible** (issue #241). It writes each
  body with cadgen's STEP writer, whose header carries a fixed timestamp,
  so the same inputs write the same bytes in a fresh process.
  `bought/__init__.py` lists every body's sha256 and is a Geometry
  Source the print-gate summary binds. Before this, each build stamped
  the clock into every body, so the build left the Proof's print gates
  stale and every re-seal of a powered Proof was refused until they were
  rerun.
- **The Make record shows who ran the batch.**
  - The Make gate's `evidence.checks.seeded_batch` holds:
    - `executor: host-batch`;
    - `proposed_by`: `host-batch` when the batch finalized Make with no
      native turn, or `native-turn` when a repair turn proposed and the
      host reran the checks;
    - the gate (`batch-finalized` or `batch-gated`);
    - the record path and sha256;
    - the batch tool's sha256.
  - The Make receipt carries the same summary as `seeded_batch`.
  - Every printed receipt (`workshop status`, `wish`, `resume`) shows it
    in one line.
- **Product-run card.** `make-seeded.md` "When the host ran the batch".
- **The assembly round finishes in the batch** (issue #244).
  - In the pilot fix run `wish-20261108-145350-d5d2fcd8`, the batch's
    assembly round kept its look `pending`, waiting for a Manager, so it
    exited 1 and the host started a model turn for no defect. Its
    check_motion also ran under make_round's 600 s geometry allowance
    and needed about 773 s.
  - When every Component carries, the round itself now accepts the
    approval's assembly review (ADR 0096's 2026-11-08 amendment):
    `visual.status: carried`, exit 0 on passing checks. A rerun by the
    gate carries a look recorded on a round of the same sources and
    references the same way.
  - The batch passes the round `--geometry-seconds`: the assembly layer's
    deadline, now 3600 s, less the 300 s report margin. That is above
    the motion step's own 1800 s.
  - When the round's summary records motion or geometry `unverified`,
    the batch reads it as a harness failure, whatever the exit code. An
    earlier round's summary is ignored. A timeout is never a pass and
    never a model turn.
  - `workshop resume --refresh-tools` rebinds `seed.batch.tool_sha256`
    to the installed batch tool, as it rebinds every other host tool.
    Without that, no fix to the batch could reach a run that froze it.
    A run that froze no batch never gains one.
- **The seal checks the motion presentation is current** (issue #244
  follow-up). `verify_project --design` with motion checked now runs the
  run's own `motion_presentation.validate` on the Proof before any gate.
  It refuses, with exit 2, a `snap/MOTION-EVIDENCE.json` made against
  other CAD sources than the Proof seals, and a motion review of other
  evidence. Every other review check stays as well: the independent
  critic, the round count, the affirmations, the state reconstruction and
  the frames. Only the comparison with a signature review is left out,
  because design has none. The Sunset Slider's sealed evidence bound an
  older `bought/__init__.py` than the one its approval seals, so every
  run failed final verification. Its seal now refuses it; the Proof needs
  its motion presentation regenerated and re-reviewed, then a re-seal.

**Still a target or a known gap:**

- **Final verification is called directly.** The final layer calls
  `verify_project` with `make_round --full`'s argv rather than
  `make_round --full --record-visual`, because no Manager visual feedback
  exists in a batch.
- **No sandbox.** The batch uses the minimal tool environment. The Claude
  adapter has no bwrap sandbox to reuse, and the batch reads no
  credentials.
- **Proofs sealed before this change need a re-seal.** A schema 1
  approval, such as the Sunset Slider's, lacks the power, mount and
  placement inputs, so its design batch fails at the power layer.
  `seal_proof.py inputs` lists each missing input.
- **The loop is tested in parts, not end to end.**
  `_seeded_batch_before_turn` and the gate are unit-tested with fakes. A
  full `workshop wish --seed-source` through Release has not run with the
  batch. It needs the owner's OK for a pilot toy.

## Amendment 2026-11-18: the seal checks the renders the run ships

A seeded run copies the Proof's `snap/iso.png` and `snap/signature.png`
unchanged, and the Make finalizer then requires a real chromatic RGB/RGBA
PNG, at least 800x800 and 1200x800 and at most 4096 a side. The Amsterdam
kit's seal passed with a 900x900 signature render, and its wish failed at
the finalizer after a 4.7-hour seeded build. `seal_proof.py seal` now
refuses such renders before its batch, and `validate_seed` refuses them
when a wish starts, using the same limits
(`workshop.wish.seed.presentation_render_problems`). The finalizer is
unchanged.

## Amendment 2026-12-01: order by measured cost, and the seal runs from a snapshot of its tools

**Why.** The Kyoto kit (one Component, 120 Parts) sealed five times in a row
and met one defect each time, 4 to 8 hours in
(`toys-spec/mini-city-organizer/kyoto-kit/process-review-2026-12-01/REVIEW.md`).
The 2026-11-17 amendment (#346) ordered the batch by assumed cost. It put
the kit's `tree:<Component>` steps in the `preflight` layer as a cheap gate,
which held for Miami (536 s). Kyoto's tree took 3.8 h. It also ran within
one layer with `verify_project --preflight-only`, so a check_layout failure
still waited for the tree. The print gates (26-31 min) came after the tree.
Four of the five defects were outside the checks #346 ordered:
- STEP bytes that changed between two builds (issue #200), met at the copy
  into `approved/` after the whole batch;
- a seed above the wish's size limit, met only by `workshop wish`;
- a library changed in the shared checkout under the running seal;
- a render that took 42 minutes, run late.

**Decision.** No check, threshold or verdict changes. Order and pinning do.
`make_round` and `LOCK.json` are unchanged.

1. **Order by measured cost.** The design plan's tree steps get their own
   last layer, `tree`, after final verification and the packaging check.
   The run plan has no step in it. A failed layer skips every later one, the
   tree included. On Kyoto the measured costs are:
   - a second build, about 1 min warm;
   - the renders, 2 min;
   - the cheap gates, about an hour;
   - the print gates, 26-31 min;
   - final verification, 1.7 h;
   - the tree, 3.8 h.
2. **The fast tier runs before the batch.** `seal_proof.py seal` and
   `preflight` run, in order:
   - the prechecks: the library byte check of `features/print_details.py`
     and the Shared Helper freeze, then the seed size and file-count limits
     on the STEPs `make_round --identities-only` just built, then the spec
     files;
   - a second build of every Component, cold (without `CADGEN_WARM`),
     refused when a STEP's sha256 or B-rep identity differs from the first
     build's;
   - the contract image renders;
   - the batch.

   `preflight` now runs `PREFLIGHT_LAYERS` = project, shared-helpers,
   preflight, components (the print gates; the owner rule of 2026-11-21)
   and tree. It still leaves the seal's record alone, but its print gates
   rewrite `measure/print-gates/summary.json`, so the next seal runs them
   again. No step is reused across seals beyond the existing print-gates
   reuse.
3. **The seal runs from a snapshot of its tools.** `seal` and `preflight`
   first copy every file they run into
   `$WORKSHOP_HOME/seal-tools/<tools sha256>`, read-only:
   - all of `src/`: the Workshop package, the seeded batch, `make_round`,
     `render_review`, the print-details library and every Make skill;
   - the design-a-toy scripts;
   - the product-run template;
   - `pyproject.toml`.

   The copy takes the files as they are on disk, edits included, as git
   lists them. The command then replaces itself (`execve`) with the
   snapshot's own `seal_proof.py`, with the snapshot's `src/` and cadgen
   first on `PYTHONPATH`. The tools resolve their own skills from their
   location, as a materialized run does.
   - Before any work, it refuses if its script or the `workshop` package
     it imports is not under the pinned root.
   - The pin (snapshot root, tools sha256, HEAD and whether the checkout
     had uncommitted tool changes) is printed and written to
     `measure/seal-tools.json`, which is evidence and not part of the seed.
   - The same tools share one snapshot, so a batch step's argv, and with it
     the print-gates reuse key, is the same from seal to seal.

   - The snapshot's `.seal-tools.json` records each file's sha256 by its
     checkout-relative path. That keeps it usable as the base of a later
     reuse key (argv paths normalized to a placeholder, per-step
     loaded-file hashes instead of one whole-tool sha256;
     `docs/research/seal-reuse-2026-12-01.md`). No reuse is built here: it
     needs an owner decision on ADR 0098/0094.

   A pull or an edit in the checkout cannot reach a running seal, so
   nothing is refused for it. The venv's third-party packages are not
   copied. A pull does not change them; a `uv sync` during a seal still
   would.

**Status.** Implemented with deterministic-fake tests:
- a seed too big, a STEP that is not byte-identical and a library drift
  each refuse the seal and the preflight with the tree never started;
- a print-gate or `--preflight-only` failure skips the tree;
- the snapshot is the checkout's tools, read-only, unchanged by a later
  edit, shared and repaired;
- one real subprocess preflight runs from its snapshot.

Time to first failure was measured on a Kyoto copy with a planted
check_layout defect; see Implementation notes below.

## Amendment 2026-12-01 (B): a seal reuses every proven step by what it loaded

**Owner decision, 2026-12-01.** The owner approved seal step reuse ("ok")
after the investigation in `docs/research/seal-reuse-2026-12-01.md`. This
reverses the 2026-10-29 refusal recorded in ADR 0094 ("Reusing print-gate
results across scopes ... not worth it") for the seal's design batch only.

**Why the earlier keys could not be trusted.** Most earlier reuse attempts
broke on order, not on floating point: STEP entity and colour-block order
(#400), BinTools container order, parallel Booleans (#102) and
address-keyed OCCT maps (#395). Those are fixed: one thread, serial
Booleans, the `kit_kernel` child, normalized STEP style order and 1 µm
quantization (#121). The remaining danger was the key. `step_key` held the
argv, `argv[:2]` and the declared inputs, but not the library a step
loads. Kyoto r14 to r15 kept the same preflight key although #410 changed
the STEP writer that preflight runs. Reusing on that key would have reused
a pass the new code never earned.

**Decision.**

1. **The key is what the step loaded.** A seal batch step runs traced:
   `src/workshop/make/tool_trace_site/sitecustomize.py`, first on
   `PYTHONPATH`, records every file each Python process of the step opens
   or imports, and every process it starts. The step's reuse key
   (`seeded_batch.traced_key`) is the sha256 of:
   - its id and kind;
   - its argv, with the tool root, the Proof, the contract and the
     interpreter written as `<TOOLS>`, `<PROJECT>`, `<CONTRACT>` and
     `<PYTHON>`, so a new snapshot or worktree path alone does not change
     it;
   - the bytes of its declared inputs and of the contract;
   - the environment variables that decide its result
     (`WORKSHOP_FIT_TABLE`, thread pins, `CADGEN_WARM`, `PYTHONHASHSEED`);
   - the environment fingerprint: Python version, `cadquery-ocp`,
     `build123d`, `numpy` and `trimesh` versions, and the sha256 of
     `uv.lock`;
   - the closure: the content hash of every tool file the step loaded,
     every Proof file it read and did not write, every design-folder file
     it read (`../CONTRACT.md`), and every CAD file of the Proof no source
     builds, which a native kernel may read unseen.

   No output, measurement, STEP byte or identity enters the key.
2. **Reuse only a proven, complete pass.** A recorded step is reused only
   when all of these hold:
   - its kind is in `seeded_batch.DETERMINISTIC_STEPS`, every one of which
     has two-run evidence in `docs/research/seal-determinism/`
     (`python -m workshop.make.seal_determinism`: each step run twice in
     separate processes from a cold `__cadgen__`, passing both times with
     the same exit and the same bytes for every file it wrote, timings
     taken out);
   - it passed (`pass`, or `reused` of a pass), and for print gates its
     summary passed outright;
   - its closure is complete: no Python process ran unseen (a child
     started with `-E`, `-I` or `-S`, or with an environment that drops the
     trace and no inline source) and at least one process was traced;
   - its key, recomputed now over the recorded closure's current bytes plus
     any CAD file added since, is the recorded key;
   - its reports, and every file it wrote, still have the bytes the batch
     left.

   Anything else reruns, and a FAIL or UNVERIFIED is never reused. A
   reused entry records `reused_from: {run, key}`: the batch run that
   earned the pass and its key. The seal's record and the preflight's
   record are both read as earlier runs, and the later of two passes for
   one step wins, so a preflight pass carries into the seal that follows.
3. **One seal runs each kit sub-check once.** While a seal batch runs it
   names a memo directory (`WORKSHOP_SEAL_MEMO`). `verify_project` and
   `make_round` answer `check_landmarks.py`, `kit_tree.py`,
   `kit_sheets.py`, `kit_print.py` and `kit_manual.py` from that batch's
   earlier exit-0 run of the same command, in the same directory with the
   same environment, when every Proof file it read or wrote still has the
   bytes it left and no CAD file appeared since
   (`src/workshop/make/skills/cad/scripts/seal_memo.py`). Each answer hands
   the batch's trace the original run's trace, so the step's closure still
   names every file that run loaded. The memo lives only for its batch and
   never holds a failure. The two print-gate runs (`make_round
   --print-gates-only` and the final sweep) use different reports and are
   not merged.

**What does not change.** Every gate runs as before on a first seal and on
anything changed: no threshold, check or verdict moves. The in-run host
batch (`run_batch` without a policy) keeps its earlier `step_key` reuse.
`approved/` is still the build (ADR 0096), and the ledger still records
`cache_hit` (ADR 0106).

**Status.** Implemented with tests that run real traced subprocess tools:
a changed tool file reruns exactly the steps that loaded it (the #410
case), a moved worktree keeps the key, a FAIL, an unproven kind and an
untraced child are never reused, and a changed output or report reruns.
