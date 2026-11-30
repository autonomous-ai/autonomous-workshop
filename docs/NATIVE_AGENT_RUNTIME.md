# Native coding-agent runtime

This is the operating map for people and coding agents building Autonomous
Workshop. It is authoritative together with
[ADR 0012](adr/0012-codex-orchestrated-runtime.md),
[ADR 0013](adr/0013-manual-first-release.md),
[ADR 0014](adr/0014-terminal-published-release.md),
[ADR 0015](adr/0015-defer-playtest.md),
[ADR 0016](adr/0016-selectable-effort-routes.md),
[ADR 0019](adr/0019-frozen-spark-economics-profile.md),
[ADR 0020](adr/0020-signature-experience-evidence.md),
[ADR 0021](adr/0021-compacted-spark-and-signature-review.md),
[ADR 0022](adr/0022-blind-review-before-final-verification.md),
[ADR 0023](adr/0023-bounded-spark-turn-and-semantic-review.md),
[ADR 0031](adr/0031-bind-deep-profile-and-bound-first-proof.md),
[ADR 0032](adr/0032-restore-make-depth-and-blindly-review-first-proof.md),
[ADR 0036](adr/0036-reserve-proof-runway-for-product-bytes.md),
[ADR 0037](adr/0037-raise-deep-compaction-ceiling.md),
[ADR 0038](adr/0038-prove-product-states-and-bound-final-source.md),
[ADR 0039](adr/0039-make-invent-recovery-a-source-handoff.md),
[ADR 0040](adr/0040-make-proof-recovery-a-sealing-handoff.md),
[ADR 0042](adr/0042-browser-issued-factory-credential.md),
[ADR 0043](adr/0043-freeze-agent-model-and-effort.md),
[ADR 0044](adr/0044-scope-component-cad-network.md),
[ADR 0045](adr/0045-own-agent-selected-dependencies.md),
[ADR 0046](adr/0046-budgeted-spark-twenty-minute-turns.md),
[ADR 0049](adr/0049-product-wide-token-budget.md),
[ADR 0050](adr/0050-structured-terminal-failure-diagnostics.md),
[ADR 0060](adr/0060-make-round-visual-feedback-and-three-repairs.md),
[ADR 0061](adr/0061-spark-make-owned-verification.md),
[ADR 0063](adr/0063-spark-component-first-make.md), and the repository
[agent instructions](../AGENTS.md). ADR 0013 supersedes ADR 0012's page-first
Release details; ADR 0014 supersedes their optional-publication and
executable-Deliver details; ADR 0016 supersedes ADR 0015's one fixed route.

## Two different agent contexts

| Context | Purpose | Governing files |
|---|---|---|
| Repository builder | Builds, reviews, tests, or documents Workshop itself | root [`AGENTS.md`](../AGENTS.md) |
| Product run | Turns one exact Wish into one product in a persistent toy project | materialized [`.agents/product-run/AGENTS.md`](../.agents/product-run/AGENTS.md) and nested [`autonomous-workshop` skill](../.agents/product-run/.agents/skills/autonomous-workshop/SKILL.md) |

The root `AGENTS.md` is Codex's equivalent of repository-scoped contributor
guidance. It does not select a role or orchestrate a product. The product-run
constitution is copied into a separate toy project as that run's `AGENTS.md`; it
does not govern ordinary source-repository work.

## Runtime boundary

### Optional motion verification

New `wish`, `start`, and `fix` runs default `--check-motion` to false.
`--check-motion true` enables the existing motion sweeps and required coupled
animation/reconstruction/review. The host materializes the boolean in the
read-only, hash-bound root `MAKE-OPTIONS.json`. Make rounds, final CAD
verification (including isolated host replay), and proposal finalization read
that same choice. Disabled motion is recorded as skipped/unverified, never a
pass. Build, fit, print and still-image signature review are unchanged.

An operator `resume --check-motion true|false` reselects the motion option;
a resume that omits it keeps the run's frozen choice (ADR 0066's 2026-11-08
amendment, issue #244). An older run that froze none migrates with false.
For an older run without `MAKE-OPTIONS.json`, the host first refreshes its
carried CAD/Make-round tools and Make finalizer from the installed version,
rebinds the same native session, then creates the selected root option. The
mutation lock, immutable input manifest and private correction ledger cover
these changes. Lifecycle instructions, sealed artifacts and token usage stay
intact. A plain `--refresh-tools` operation still preserves the root option. See
[ADR 0066](adr/0066-optional-motion-verification.md).

### Geometry tools on operator resume

An explicit `resume` of an unfinished CAD run adopts the geometry-inspection-v2
correction once, including runs already migrated to v1. CAD, Make-round and the
finalizer refresh through the recorded input-correction boundary, followed by
rebinding the same native session. Interrupted migrations retry safely; later
resumes retain the installed snapshot. Token usage, lifecycle and review
allowances, product work and sealed artifacts are preserved.

Geometry workers now have cancellable process boundaries, exact-input
measurement reuse and per-operation progress. An incomplete check permits an
explicitly unverified prototype, with missing checks sealed in the final notes,
README and public limitations. Measured failures still require repair. The
unverified tier cannot provide a passing geometry or print-ready receipt.
Read-only status and terminal resumes do not migrate tools. See
[ADR 0068](adr/0068-cancellable-geometry-and-unverified-handoff.md) for the
three outcomes, deadlines, resume behavior and final-document contract.

### Current token-budget and Spark handoff policy

New Spark v4 runs compact at 192k; frozen v3 runs retain 64k. This
compaction setting does not restore the historical spending caps below.

For token-budget products, the **total input-plus-output token allowance** is
the Workshop execution limit across stages, children, and resumes. Historical host clocks,
native-turn counts, proposal-retry counts, and lifecycle-round allowances
described below do not stop these runs. Accounting integrity, credential
isolation, exact file identity, and authenticated effect reconciliation remain
required; they are not alternative spending budgets. Make retains its own
frozen checks and review policy, including the current four-review allowance
under [ADR 0060](adr/0060-make-round-visual-feedback-and-three-repairs.md).
New Spark Make instructions also require a component-first baseline under
[ADR 0063](adr/0063-spark-component-first-make.md): each distinct component has
one `part_<role>.step.py` and its own passing isolated visual repair history
before the combined entry is authored and reviewed. The make-round tool freshly
exports the parts and refuses the requested assembly round when those passes
are missing, failed, or stale. Forge and Quest retain their existing sequence.

Spark accepts Make's output without repeating CAD verification, build-group
validation, or production-part acceptance in the Workshop host. Make's own
engineering and visual process stays unchanged. Publish also does not replay
CAD or require a separate manual-design review. Handoff receipts say host CAD
verification and manual review were **not run**, not that omitted checks passed.
See [ADR 0061](adr/0061-spark-make-owned-verification.md).

New marked Spark runs select the inventor in Workshop setup before Make. A user
override binds without a model turn; automatic selection resumes the same native
session into Make after the choice is durable. Spark publication uses schema 4
Release/schema 6 product metadata and Make's existing files. There is no native
Release turn or required new PDF. The host publishes through the existing
credential-isolated Factory adapter and verifies the uploaded metadata anchor.
Live host-only publication passed on 2026-09-10 for
[Civic Skyline](https://www.autonomous.ai/toys/product/civic-skyline), under Dee:
the CLI exited zero with public, verified completion and unchanged usage of
32,678,604/200,000,000 tokens. A carrier-root repair imported a new version into
the same private Factory draft, preserving the earlier uncertain import record.
Make files, its native session, and its frozen older inventor selection were
reused without a Make rerun, native Release turn, new PDF, or extra CAD check.
New selection-before-Make behavior is separately proven by deterministic tests;
this live result does not claim physical manufacture or testing.
The historical architecture below documents the contracts still needed for
Forge, Quest, and older receipts; it does not reinstate duplicate Spark gates.

Every `workshop wish` first creates and populates one persistent toy project,
freezes its effort, then launches one native Codex session in that directory
for the first enabled creative stage. That same session performs all cognitive
and tool-using work through Release:

```text
Spark: Wish -> Make -> Release
Forge: Wish -> Invent <-> Make -> Release
Quest: Wish -> Invent <-> Make <-> Playtest -> Release

Release -- handoff to Operations --> Printing -> Deliver -> Review
```

Codex owns understanding, native search, concept exploration, design, CAD and
artifact creation, render inspection, repair, printable manual design, and
bounded Release facts. Stages are durable
checkpoints, not separate model roles or one-shot API calls.

The root Codex session is the Workshop Manager. Native subagents are bounded
children it can use for parallel or specialist work; they do not create a
second product-run session or weaken the one-session continuity rule.

An active native Goal is identified by the host gate subject, not by the
mutable checkpoint hash. A host-accepted waiting outcome can refresh the
checkpoint while preserving that subject; resume continues the same Goal from
the newest `STAGE.json`. A rejection changes the subject and therefore begins
a new stage attempt after the prior Goal is complete.

New runs also freeze the canonical agent, model, and reasoning effort in a
schema-v2 `MANAGER.json`. The CLI calls these `--agent`, `--model`, and
`--effort`; Spark, Forge, and Quest are selected separately with `--workflow`.
Codex defaults to `gpt-6-astra` at medium and Claude Code defaults to
`claude-opus-5` at medium. The selected reasoning effort overrides the
stage-shaped reasoning levels described below while leaving each workflow's
compaction, turn boundaries, proof handoffs, and gates intact. Schema-v1
Manager projects retain those historical stage-shaped reasoning levels.

Codex Spark projects freeze `spark-economics-v3.md` and run that one
session with a 64k automatic context-compaction ceiling
across Make and Release. Budgeted v3 runs now cap each native turn at 20
minutes (ADR 0046); unbudgeted sessions retain their historical boundary. A timeout
uses the existing bounded recovery path to resume the exact session, Goal,
stage packet, and workspace; the boundary is not a stage deadline or a gate
waiver. Schema-v1 Manager projects retain Spark's historical low reasoning.
Forge and Quest projects freeze `deep-economics-v13.md`: Invent starts with a
20-minute turn and a recoverable continuation gets 10 minutes strictly as a
source handoff. Existing source is finalized
before reading or refinement; missing source is the first edit and finalization
is the next action. A compact exact-Taste-header index
covers the complete roster before Codex reads only the strongest three full
agents. Make starts with one 16-minute medium real-state proof phase at 192k,
then the same Goal resumes for a 15-minute source handoff
before normal 60-minute recovery after the host accepts its checkpoint-bound
proof marker into a private receipt. An explicit operator resume with that
valid receipt starts directly in normal recovery rather than replaying the
source handoff. A current wall-thickness
failure may route to its saved region table and the CAD print-optimisation
reference once before one all-regions source repair.
Every stage compacts at 192k (256k before ADR 0051). Schema-v1 Manager projects retain the historical
high/medium stage reasoning described by their frozen profile. One CLI
invocation launches at most eight native turns across all stages. Make's first
persisted deliverable is the smallest exact causal/kinematic proof plus neutral
held/signature blockout evidence under the declared CAD project; the complete
part tree comes only after the root checks those early images against the
Wish's exact held-form constraints. Its shared proof helper feeds three exact
state entries, each defining one module-scope `gen_step()`, and every CAD package entrypoint uses the
exact `$WORKSHOP_PYTHON`; package directories are never executed directly.
The host binds a private run-local cache. During proof the broad CAD skill is
deferred, mandatory reads execute in one bounded batch, source is the next
durable action, and generate/export/render execute in one foreground batch.
`render_product --state-sheet` uses three distinct state STLs at one fixed
camera and refuses visually indistinguishable frames; a motion sheet remains
viewpoint-only presentation. The root performs the early direction check. Independent blind critique remains
mandatory at final Make.
The marker is a one-time workspace handoff: the host validates its exact bytes,
atomically records a checkpoint-, capability-, and marker-hash-bound private
receipt with the exact accepted early-proof artifact hashes, and consumes the
marker. All later continuations select final Make from that receipt, so marker
loss, recreation, or post-boundary workspace changes cannot reopen or relabel
the proof phase. The marker and receipt are neither a product gate nor a stage
transition. Their extra work earns one
distinctive signature experience rather than gratuitous part or mechanism
count. V12 proof recovery seals complete current evidence before design work,
and marker validation rejects generated states or renders older than their
sources. Frozen deep-v11 retains its original proof recovery. Frozen deep-v10 runs retain their less prescriptive Invent recovery and
the same exact-state Make behavior. Frozen deep-v9 runs share the 192k compaction ceiling, viewpoint-only early
sheet, and normal 30-minute final turn. Frozen deep-v8 runs retain their
16-minute proof runway and 24k compaction. Frozen deep-v7 runs retain their
eight-minute phases, separate reads,
and early-critic contract. Frozen deep-v6 runs retain their exact executable proof contract without
v7 batching or skill deferral. Frozen deep-v5 runs retain their phased settings and original
materialized CAD entrypoint instructions. Frozen deep-v4 runs retain high Invent/Make, medium later, 16k Make and
24k other-stage compaction, and their 12/30-minute Make boundaries. Frozen deep-v3 runs retain their high-Invent, medium-later 24k profile;
deep-v2 runs retain the effective all-high thread binding they started with;
deep-v1 and older runs retain their prior profile. A frozen v2 Spark
remains low with 64k compaction
and the historical timeout; v1 stays low without a Workshop-specified
compaction setting; an older unmarked Spark stays high. A host upgrade therefore
cannot change checkpoint-bound runtime policy. These profiles do not waive or
reduce any CAD, PDF, evidence, Playtest, or publication gate.

For each active Invent, Make, Playtest, or Release attempt,
the Manager creates one native Codex Goal. Only one Goal is active. It binds one objective,
the current `STAGE.json`, proof artifacts and checks, and the verifiable
stopping condition that the stage finalizer succeeds. Codex observes, acts,
evaluates the actual artifact, and improves while pursuing that Goal. This is
native-agent behavior inside the Goal, not a Python loop. The Goal completes
only after the finalizer succeeds, then Codex returns to the host. Wish is a
host boundary and does not receive an agent Goal. Factory publication is the
host-owned effect portion of Release.

This follows Codex's official guidance for [durable
Goals](https://learn.chatgpt.com/use-cases/follow-goals) and [eval-driven
iteration](https://learn.chatgpt.com/use-cases/iterate-on-difficult-problems).

Python is the trusted host substrate only. It owns:

- Wish/run identity and exact input bytes;
- lifecycle order, retry budgets, invalidation, and one exclusive
  host mutation lock per run;
- native-session launch/resume, a scrubbed process environment, and an enforced
  exact-toy-root Codex permission profile that denies the surrounding checkout;
- typed contracts, artifact hashing, deterministic CAD/evidence gates, and
  durable checkpoints;
- authorization, credential isolation, idempotency, external adapters,
  reconciliation, and receipts.

Python does not choose research strategy, generate candidate concepts, act as
Inventors, judge semantic quality, run prompt chains, or implement a
reward loop. Model prose and self-assessment are proposals; only the host can
advance a gate.

The product-run agent owns every dependency choice it introduces. Missing or
contradictory evidence for an agent-selected component is repairable Make work,
not a request for the operator to become an engineer: unless the Wish names the
exact component, the agent qualifies a substitute, redesigns the mechanism, or
eliminates the dependency. Waiting remains reserved for genuinely irreducible
external conditions, safety boundaries, and host-owned effects.

## Start and resume

```text
workshop wish
    |
    v
host persists the canonical Wish and creates
$WORKSHOP_HOME/runs/<product-id>/workspace/
    |
    +-- .workshop-product-run-root    immutable Codex project-root marker
    +-- AGENTS.md                     product-run constitution
    +-- .codex/agents/*.toml          project-scoped Inventor custom agents
    +-- .agents/skills/**             workflow and domain skills
    +-- WISH.json                     exact Wish
    +-- wish-references/ref-NN-*      reference images attached with --ref, files or links (read-only)
    +-- STAGE.json                    current host-written stage packet
    |
    v
host starts one native Codex CLI session and records its session UUID
    |
    v
Codex authors run-local artifacts and finalizes one compact proposal
    |
    v
host independently validates exact bytes, seals artifacts, and advances
```

`workshop fix <toy-directory> --prompt-file <brief>` starts a new Spark run
from a manifest-verified archive, published or unreleased, or from the private
workspace of a run that has sealed its Release. It binds an immutable
`revision-source.zip` baseline and creates independent editable files under
`revision-work/`. The exact correction prompt is the new Wish; its context
records source lineage, including whether the source was published. The
original session and publication remain separate. Current Make checks and blind
review apply to the corrected output. See
[ADR 0065](adr/0065-published-toy-correction-runs.md) for the intake contract.

`--no-publish` freezes one restriction on a new `wish` or `fix` run: Release
seals and projects the toy locally with `unreleased` publication status and
performs no Factory effect, credential read or ledger write at all. A resume
can neither add nor drop it. That makes a chain of single-change corrections
possible where only the last run publishes.

`workshop resume <product-id>` resumes the recorded session UUID in the same toy
project. Session memory is useful continuity, but the durable checkpoint,
sealed manifests, and reconciled receipts remain authoritative. If memory and
files disagree, the files win.

On macOS, remounting can renumber `st_dev` without changing runtime files.
Legacy session fingerprints include that transient number. Resume can reproduce
the saved fingerprint using a single previous device number only when all
trusted Python and Codex paths share one device in Darwin's
`0x01000000`–`0x010000ff` range. Every other fingerprint field must match,
including paths, symlink targets, inodes, modes, and runtime policy. This bounded
compatibility check leaves the checkpoint unchanged and launches with current
device identities. Mixed-device layouts, devices outside that range, other
platforms, and additional policy drift retain the normal refusal.

A Wish command is a finite job, not a daemon. The host rejects new Wish
creation when macOS reports that it is running beneath a `grid.serve.*`
keepalive service, because every clean command exit would otherwise relaunch
the caller and allocate a different product id. Long-running foreground Wishes
must use Grid's bounded one-shot runner. Read-only status and explicit resume
retain their normal behavior.

A native turn timeout or explicitly recognized provider-transport disconnect
does not require a person to rerun the command after the session UUID has been
checkpointed. The disconnect may arrive either on the private launcher
diagnostic channel or in Codex's documented `turn.failed` / top-level `error`
JSONL shape. The launcher reports only those two cases through the typed
`CodexRecoverableInvocationError` boundary, and only after proving that the
previous launcher's dedicated POSIX process session is empty. This includes
Codex's built-in code-mode host even though that helper creates a separate
process group inside the session. Product-run agents and custom tools are
forbidden from daemonizing, detaching, creating a new process session, or
intentionally leaving background work behind; the portable host boundary
cannot prove quiescence for a process that deliberately escapes it. While
retaining the same exclusive run lock, the host counts the
failed attempt, preserves the unchanged stage packet, waits a bounded
exponential delay with deterministic per-run jitter, and resumes that exact
session for another turn. Two consecutive recoverable turn failures stop the
current command early with the same session checkpointed; an explicit
`workshop resume` starts a fresh two-failure recovery window. Every such turn
also consumes the existing 32-turn command budget. The delay is capped at 30
seconds and prevents a persistent provider outage or repeated profile-bound
timeout from becoming an unattended reconnect storm.
The one automatic recovery turn receives a fixed, non-cognitive instruction to
inspect and reuse existing bytes, keep the root Manager on the critical path,
avoid restarting broad exploration or depending on a child agent, run the
remaining essential deterministic checks, and prioritize the stage finalizer.

The private session checkpoint also binds the Codex CLI version and exact
runtime-policy hash. Schema-v2 `MANAGER.json` is an immutable input binding for
the selected model and reasoning effort. Deep-v3 and deep-v4 runs bind one immutable whole-profile
identity, allowing their promised stage-specific reasoning, compaction, and
turn boundaries without changing the persistent thread's security policy. A package manager may replace the installed CLI while a
long native turn is running. Resume accepts that drift only when the saved
checkpoint is intact, every Wish, constitution, path, permission-profile,
feature, and thread binding is unchanged, and the installed CLI is a strictly
newer supported version in the same major line. The resumed process receives
the newly computed current sandbox policy. Same-version policy drift, CLI
downgrades, major-version migrations, and malformed checkpoints still fail
closed.

An interruption before the exact session identity is bound fails closed rather
than automatically creating a second root session. Failed-turn events that do
not begin with an exact allowlisted provider-transport diagnostic, unknown or
malformed event streams, unsafe process termination, wrong session identity,
contracts, gates, authorization, credentials, and external effects are not
recoverable native-turn categories. If the interrupted turn already wrote a
checkpoint-bound `agent-outcome.json`, the host evaluates that proposal once
through the normal gate before considering any continuation. Provider
transport classification uses only exact anchored diagnostics on private,
bounded native channels. Diagnostic bytes select the typed category and a
bounded non-content diagnosis, then the raw bytes are discarded. The diagnosis
may retain only the terminal event type, stable category and recognized
signature, a syntax-restricted provider code, and the original message byte
count; it never retains or returns the provider's free-form message. Generic or
unrecognized diagnostics are recorded as `unclassified` and fail closed.

Codex has a suspected terminal-event compatibility issue that is not reproduced
by the currently retained mock-session rollouts. As a temporary fail-open, a
new exact regular in-run finalization marker that survives the bounded grace
period releases control only after the launcher safely reaps the complete
process session and has a valid bound session identity. The marker is not turn
or gate evidence. The host still parses the checkpoint/subject-bound proposal,
rehashes every cited artifact, runs the normal deterministic gate, and rejects
malformed, stale, or invalid bytes. If no proposal exists, an otherwise clean
missing-terminal outcome is temporarily recoverable only if that invocation
observed the valid native thread identity: the already checkpointed exact
session may resume under the unchanged checkpoint, subject, Goal, lock, and
bounded native-turn budget. Pre-identity wrapper or preflight failures, unsafe
reaping, malformed events, explicit failed turns, and other failures remain
fail-closed. The retained Quest failure was a test-wrapper packet-snapshot
collision, not evidence of an omitted terminal event. See
[`docs/backlog/codex-missing-turn-completed-after-subagents.md`](backlog/codex-missing-turn-completed-after-subagents.md).

The launched process session is owned by an idempotent guard outside the event
parser's ordinary `Exception` classification. A graceful host unwind such as
Ctrl-C (`KeyboardInterrupt`) or `SystemExit` therefore terminates and reaps the
dedicated Codex process session across all of its process groups before
propagating the interruption. The host binds the session leader to its
launch-time process creation identity; ambiguous identity or numeric SID reuse
fails closed without signaling the replacement session. User cancellation is
not converted into an automatic transport retry: if the exact
session identity was already checkpointed, a later explicit `workshop resume`
continues it; otherwise the run remains fail-closed. No portable subprocess
guard can run after an uncatchable host death such as `SIGKILL` or power loss.

The JSONL event channel is reduced incrementally rather than accumulated as a
turn transcript. Each individual event has a hard byte limit and is decoded,
validated, classified into safe progress, and then discarded; an oversized or
malformed record still fails closed. A legitimate long turn may emit more than
that limit in aggregate because cumulative bytes consume no growing host
buffer. The frozen per-run process timeout (60 minutes per Codex Spark or deep
turn since 2026-09-03; 20 or 30 minutes for runs frozen before that), isolated-process cleanup, per-message limit, and
whole-run native-turn budget remain the surrounding resource bounds.

### Privacy-safe progress status

`workshop status <product-id>` is read-only and never opens or resumes Codex. While
a native turn runs, the host reduces Codex JSONL events to one of eight coarse
classes: `starting`, `running`, `reasoning`, `tool`, `subagent`, `finalizing`,
`completed`, or `failed`. `running` is a five-second host heartbeat that means
only that the launched Codex process is still alive; it does not infer what the
model is doing. The host atomically stores only the current checkpoint binding,
attempted stage and attempt number, cumulative attempted-turn count, start time,
and last safe activity time in a private `0600` host-state record. Status
reports those fields plus elapsed seconds; it never stores or displays prompts,
messages, reasoning, tool arguments or output, paths, agent identities, thread
ids, or credentials.

Foreground `workshop wish` and `workshop resume` commands also render those
same content-free classes while the native turn is active. Repeated event
classes are collapsed, high-churn activity is rate-limited, and the five-second
liveness signal is printed at most once every 30 seconds. Long turns therefore
remain visibly alive without copying native event volume into the outer log. In
`--json` mode all live progress is flushed to stderr; stdout remains exactly one
final machine-readable JSON receipt. The renderer describes completed agent
messages only as progress reports: their content is neither exposed nor
interpreted as proof that the current stage is actually finishing.

All progress delivery is serialized on a bounded daemon queue; observer-owned
code never runs on the launcher thread. Terminal delivery waits only briefly
for a healthy local sink so ordinary status is deterministic. A permanently
stalled sink is then abandoned without delaying completion or failure of the
native turn. The queue is size-bounded, coalesces excess active updates, rejects
new active updates after terminal activity, and always orders the latest
terminal class last. Telemetry failure remains non-authoritative and cannot
change a lifecycle result.

Progress is diagnostic metadata, not gate evidence. A missing, stale,
malformed, tampered, wrong-mode, or symlinked progress record is shown only as
`unavailable`; Workshop neither trusts its fields nor lets it invalidate an
otherwise valid lifecycle checkpoint. The next host-owned native attempt may
replace unusable telemetry safely. `native_turns` is the durable cumulative
attempt count when trusted progress is available, including from read-only
status calls, rather than the number of turns launched by the status command.
Automatic timeout/transport continuations increment both `native_turns` and the
current stage-attempt number exactly like any other native turn. A separate
private generation floor makes those counters monotonic: a callback abandoned
by an earlier launcher may finish late, but its older record is no longer
trusted and cannot roll status backward.

When a Codex turn fails after the native event stream starts, the adapter also
atomically replaces the host-private `0600` record
`codex-turn-failure.json`. It contains a stable failure reason, start/resume
mode, CLI/profile settings and hashes, process exit/reap facts, stderr and
event byte totals and maxima, decoded and oversized-record counts, and the last
coarse event/activity class. Schema v2 also records the bounded structured
terminal diagnosis described above. In particular, a discarded oversized
tool-result record is visible as the last boundary with its exact byte count
even though its contents are not retained. The record never contains prompts,
free-form provider messages, reasoning, tool arguments or output, paths, agent
or provider identities, thread ids, stderr text, credentials, or image bytes.
Historical schema-v1 records remain readable as ordinary JSON but have no
terminal diagnosis to recover. This is best-effort diagnostic telemetry only:
persistence failure cannot replace the original runtime failure, and the record
cannot advance or invalidate a lifecycle gate.

When a Manager's terminal event includes usage, Workshop also keeps one small
host-private aggregate by stage. Gross input and output remain separate. When
the runtime supplies the complete detail, schema v3 additionally preserves
cached input, cache-write input, and reasoning output; the public summary
derives uncached input and non-reasoning output without double-counting any
subset. Every view reports its own turn coverage as measured, partial, or
unavailable. Schema-v1 aggregates that collapsed both directions and schema-v2
aggregates without cache detail remain readable, but missing splits are never
guessed. This best-effort telemetry stores no prices, prompts, transcripts, or
reasoning content and cannot block or advance the lifecycle.

## Native subagents and Inventors

Inventor selection and specialist execution use the agent runtime's own
delegation rather than a Workshop scheduler:

```text
root Codex session: Workshop Manager
    |
    +-- optional bounded selection/candidate subagents
    |
    +-- selected Inventor subagent
    |       +-- exact embedded Taste judgment
    |       +-- required primary + optional additional Codex skills
    |       `-- hash-bound scripts/references/assets/deterministic tools
    |
    `-- optional independent inspection subagents
```

The host projects every eligible Inventor into Codex's official
project-scoped custom-agent convention at `.codex/agents/<id>.toml`. An
explicit `workshop wish --inventor <id>` override narrows eligibility to that
one immutable Wish-bound Inventor; without it, the Manager receives the full
roster and chooses the best match. Wishes created by `workshop start <id>`
carry the originating Inventor as the same exact override. Each file
binds the exact host-materialized identity, Taste, and declared skill paths.
That directory is the sole Inventor roster in the toy project. Codex CLI
0.153.4 does not discover project-scoped agent files by itself, so the host
registers each one on the start and resume command line as
`--config agents."<id>".config_file="<run root>/.codex/agents/<id>.toml"`;
`spawn_agent` then exposes every roster Inventor through `agent_type`
(ADR 0054). Codex owns spawning, routing, waiting, and synthesis. Workshop
does not spawn another OS-level `codex` process: the host starts and resumes
only the root product-run session.

See the official Codex [Subagents and custom agents
documentation](https://learn.chatgpt.com/docs/agent-configuration/subagents)
for the native file schema and orchestration behavior.

The source `inventors/<id>/` bundle contains:

- `TASTE.md`: creative judgment and rejection boundaries;
- schema-v8 `inventor.json`: stable source metadata and exact skill-tree
  hashes;
- required `skills/<id>-inventor/SKILL.md`: the specialist's primary procedure
  and resource routing;
- optional additional `skills/<id>-<specialty>/SKILL.md` trees;
- optional hash-bound scripts/references/assets and tested deterministic code:
  CAD generators, evaluators, or domain tools invoked by the native Inventor
  subagent.

The host admits only declared, validated, content-bound resources into the toy
project. Inventor code may implement specialist operations, but it may not
call an agent runtime, schedule prompts, select lifecycle transitions, waive a
gate, access credentials, or perform external effects.

The root Manager owns delegation, synthesis, the current `STAGE.json`, and the
single finalizer invocation. Child agents may analyze or author bounded
run-local artifacts, but they cannot advance a stage. The outer Workshop host
remains the actual lifecycle, gate, and effect authority.

## The `STAGE.json` protocol

Before every native turn, the host atomically writes a read-only `STAGE.json`.
It binds the current stage to the current checkpoint and gate subject. Its
top-level fields are:

```text
schema_version, kind, product_id, stage, checkpoint_sha256,
subject_sha256, next_transition, round, max_rounds, inputs
```

`inputs` contains the exact upstream contracts, artifact bindings, universal
blueprint, Inventor roster bindings, required checks, canonical output paths
needed by the current stage, and, when the Wish carries reference images,
`wish_references` (path, sha256, media type, and pixel size of each read-only
file under `wish-references/`). Codex must read it and must not edit it. A
stale proposal cannot be replayed because the host verifies both
`checkpoint_sha256` and `subject_sha256`.

The Wish gate is host-validated before the first enabled native turn. Native
stage packets for new runs cover only the stages enabled by the frozen effort;
the host alone
performs Release's authenticated publication effect.

## Run-local proposal finalizer

The product workspace contains:

```text
.agents/skills/autonomous-workshop/scripts/stage_proposal.py
```

After Codex has authored the current stage's source files or artifact tree, it
runs that deterministic tool for exactly one stage:

```bash
"$WORKSHOP_PYTHON" .agents/skills/autonomous-workshop/scripts/stage_proposal.py \
  --run-root . match --source <match-source.json>

"$WORKSHOP_PYTHON" .agents/skills/autonomous-workshop/scripts/stage_proposal.py \
  --run-root . invent --source <invent-source.json>

"$WORKSHOP_PYTHON" .agents/skills/autonomous-workshop/scripts/stage_proposal.py \
  --run-root . make \
  [--source <spark-creative-source.json>] \
  --product-root <product-root> \
  --cad-project-path <path-inside-product-root> \
  --cad-verification-path <path-inside-product-root>

"$WORKSHOP_PYTHON" .agents/skills/autonomous-workshop/scripts/stage_proposal.py \
  --run-root . release \
  --package-root artifacts/release/package

"$WORKSHOP_PYTHON" .agents/skills/autonomous-workshop/scripts/stage_proposal.py \
  --run-root . need --stage <current-stage> --status waiting \
  --reason "<one concrete condition required to continue>"
```

The standalone Match command is frozen-run compatibility. Effort-aware Invent
seals selection and invention together; Spark Make requires the optional source
shown above and seals selection, compact invention, and Made contracts together.

The tool does no research, reasoning, model calls, or gate advancement. It
validates authored inputs, hashes the exact run-local bytes, writes the
canonical stage contract, and atomically writes `agent-outcome.json` bound to
the current stage packet. It performs no improvement loop. After it succeeds,
Codex completes the active Goal and returns control. The host rereads the
proposal and artifact tree independently, reruns its trusted gates, seals all
accepted bytes, and alone decides the transition.

The `need` command is the non-ready exception: it writes one checkpoint-bound
`waiting` or `failed` reason with no artifact or transition, and the host stops
without treating chat prose as state. The bounded reason remains in private
checkpoint state and is printed by both the immediate command receipt and
later `workshop status`; a resume clears the satisfied waiting condition before
reactivating the same stage. Product-run instructions reserve this path for a
concrete operator or environment condition that prevents safe progress;
ordinary unfinished work and repairable validation or finalizer failures stay
inside the active Goal.

If a normal native turn returns before the Goal writes `agent-outcome.json`,
the host does not invent a result or require an immediate operator command. An
already checkpointed exact session is resumed automatically with the unchanged
stage subject and receives a fixed instruction that its finalizer has not yet
written the required proposal. Three consecutive normally returned turns
without a proposal stop the invocation early, mark progress failed, and report
the exact `workshop resume <product-id>` command while preserving the checkpoint.
An explicit resume starts a fresh three-turn unfinished-work window in that
same root session. The independent 32-turn invocation budget still bounds all
native turns, including gate repairs and provider-transport continuations.
This unfinished-work continuation is not a lifecycle stage attempt. Missing
session identity and either bound exhaustion still fail closed.

Provider timeouts and recognized transport interruptions also stop an
invocation after two consecutive recoverable failures; an explicit resume
starts a fresh two-failure window.

For current Make and Playtest checkpoints, an otherwise bound proposal whose
agent-authored contract or artifact tree cannot be safely reopened is not
accepted and does not terminate the run. The host quarantines the exact
proposal in private state, records one of a fixed set of failure classes,
includes the rejection hash and actionable feedback in the next stage subject,
and resumes the same native session. Each checkpoint has an independent
32-rejection ceiling. A host-state conflict still fails closed. Current
Playtest finalizers also reopen and bind every canonical config before writing
`agent-outcome.json`, reducing the chance that an invalid proposal reaches the
host gate. Make applies the same bounded rejection path if a tool materializes
files after the finalizer inventories the product tree but before the host
performs its independent exact-file readback. Before that inventory, the Make
finalizer prunes empty directories when permitted and safely removes regular
files from `__cadgen__` runtime-cache trees inside the declared CAD project.
The independent `--fresh` verifier intentionally deletes and rebuilds those
cache bytes; sealing cache, lock, progress, or temporary files would guarantee
drift even when stable geometry reproduces. Some native sandboxes allow file
unlink but deny directory unlink. A remaining empty directory contains no
content-addressable bytes, so the finalizer and trusted host both ignore it
instead of blocking Make. STEP/STL/GLB exports, source, measurements, product
renders, every other file, symlinks, special nodes, and unsafe cache content
remain exact and fail-closed.
Frozen older finalizers may still require every empty directory to disappear.
Before their next Make resume, the trusted host holds the exclusive run lock
and prunes only real empty directories beneath the canonical current product
root. No native process is active; files and links are never removed or
followed. This compatibility cleanup does not rematerialize or mutate frozen
instructions.
The current Make finalizer additionally requires valid chromatic RGB/RGBA
presentation PNGs at `<cad-project>/snap/iso.png` (at least 800 px per side)
and `<cad-project>/snap/signature.png` (at least 1200 by 800 px). The latter
shows exact STL poses or views chosen to make the signature experience legible
without copy. The finalizer also requires hash-bound
`<cad-project>/snap/SIGNATURE-REVIEW.json` from one bounded independent native
visual critic. The critic first receives only the exact images and separately
records its unprompted held-object, volumetric-form, subject, action, and spatial
or causal relationship reads. Only then does the same critic learn the Wish and
canonical concept and compare each dimension plus the concept's anti-generic
signature with the promise. The hash-bound evidence confirms an
unmistakable, desirable final product; schema v6 also enumerates every explicit
positive and negative held-form requirement with blind visual evidence and
requires no blocking visual defect. New runs allow one initial review and up to
three repair-and-rereview cycles (four reviews total); frozen older tools retain
their two-review bound. Make rounds also render inspection views and record
native Manager feedback on placement, proportions and other visible defects
through `make_round --record-visual`. Pending visual feedback cannot pass a
round, and self-review never replaces the independent critic (ADR 0060).
For new Spark work, `make_round --component part_<role>.step.py` keeps an
isolated history for every component; assembled review begins with
`--require-component-passes` only after every component's current STEP has
passed its own round (ADR 0063).
Before independent review, Make generates every declared entry with `--write`
so each carries a fresh `.step`, then runs `verify_project --print-gates
--nozzle 0.4`. The mesh, overhang and wall-thickness gates build each printable
entry from source and measure its tessellation in the gate, writing no mesh
(ADR 0063); a product is print-ready only behind a passing run of them at the
nozzle the print will use. Native iteration relies on source-closure freshness and
does not delete protected `__cadgen__` directories; the trusted host owns the
additional isolated `--fresh` rebuild for Forge/Quest; Spark omits this host replay.
Make then performs one integrated final verifier, so a
printability repair cannot invalidate an already-spent visual read. The
materialized final verifier refuses to begin final-mode geometry work until the
canonical schema-v8 review and exact image hashes exist, then records the review
hash in its report. The finalizer rejects a second
final `snap/` family outside the declared CAD project. Those explicit paths are archived under
`make/verification/renders/`; the family is the only one eligible for automatic
README hero selection. Diagnostic silhouettes elsewhere remain evidence and
cannot be promoted accidentally.
The finalizer also requires the submitted verification report to be inside the
declared CAD project. This cheaply proves the agent verified the same
self-contained directory Forge/Quest's host will later copy into isolation and rebuild.
It parses only the current report record and requires final mode, a passing
headline, and — for a print-ready claim — a successful thickness row with no
thickness-skip flag. A prior pass below a current failure or a locally omitted
gate cannot become a Made proposal. The run-local finalizer independently
checks the per-part thickness and overhang reports the review binds, their
fixed 0.4 mm profile, and that every cited report passed, before accepting the
same proposal.

Host-selected product artifacts keep a 95 MiB per-file limit (the package
contract's until 2026-11-30, when a Pack member became Factory's 256 MiB) while the durable run retains its 128 MiB cumulative referenced-artifact
budget. This allows real CAD and render files larger than the former 16 MiB
contract mismatch without making storage unbounded.

For Invent, the finalizer also preserves the exact authored source bytes as
`source.json` beside the assignment and Invented contracts. The host requires
that artifact and independently proves that its selection, ranking, concept,
and research derive the two sealed contracts, so a post-finalizer source edit
cannot hide behind unchanged contract prose.

For Quest and frozen pre-ADR-0015 runs, Playtest owns its backward transitions. A
verdict of `improve` or `block`
preserves exact evidence and uses each feedback record's explicit invalidation
boundary to propose Make or Invent. `["playtest", "release"]` is an
implementation repair; `["invent", "make", "playtest", "release"]` is a
fundamental concept revision. If actionable findings use both, the broader
Invent revision wins. The host follows these authored markers without judging
their prose and applies one shared bounded round budget to both routes.

New Forge and Quest runs also freeze the Make-to-Invent revision capability.
When Make proves that the exact sealed concept prevents any conforming build,
the active Make Goal preserves a canonical evidence tree and proposes an exact
`NativeMakeInventRevision` contract. The host rehashes that evidence, binds the
Wish, assignment, and Invented identities, records a failed Make gate, consumes
the same shared round budget, invalidates Invent and every downstream stage,
and starts a new Invent Goal with the request. This route is block-only: normal
CAD defects remain Make's responsibility. Spark has no standalone Invent stage,
and older frozen runs without the capability marker cannot acquire the edge on
resume.

A Make repair keeps the sealed Invent result authoritative. A concept revision
receives the exact prior Invented plus either failing Playtested/feedback bytes
or the Make revision request, with independent hashes, then invalidates every
downstream product revision. New Make or Invent bytes invalidate their old
downstream evidence.

## Creative handoff and compound selection

Forge and Quest Invent own the product concept from roster selection through
research and final direction. Their `STAGE.json` binds the exact Wish, complete
Inventor roster, universal blueprint, and canonical assignment and Invented
paths. The one Invent finalizer seals both `NativeMatchAssignment` and
`NativeInvented`. Spark performs the same bounded selection and compact concept
handoff inside Make, sealing assignment, Invented, and Made contracts from one
turn. Python never chooses the Inventor or concept. The `NativeInvented` result
contains:

- `concept` — the selected product direction and the physical facts Make must
  preserve, including its form, envelope, components, construction, intended
  interaction, assumptions, and unresolved risks; and
- `research` — the sources, findings, and provenance that support the selected
  direction.

Forge/Quest Make receives that exact sealed Invent contract in its own
`STAGE.json`; Spark creates and consumes the compound creative source within
Make. The Made
contract binds the accepted Invent identity, while the host rehashes exact
product bytes and reruns deterministic CAD checks before advancing. No image
provider, separate drawing effect, or second model credential sits between
Invent and Make.

The host CAD gate has two claim-bound tiers. Both rerun the materialized
verifier with fresh generation, strict fit, layout, local spec audits, mount,
motion, kernel validation and interference; the full tier additionally runs the
mesh, overhang and wall-thickness gates. A Made revision declares its tier
twice: root `product.json.status` is `full-with-thickness` *and* the declared
CAD-verification JSON contains the literal boolean
`final_pipeline.print_ready_claim: true`, or the status is
`digitally-verified-not-print-ready` and the boolean is `false`. A half-declared
claim is refused rather than downgraded, and the host reruns the verifier in the
tier the pair names — the full tier's command carries `--print-gates --nozzle
0.4 --overhang-angle 45` and never `--skip-thickness`, which would forfeit the
claim. Both thresholds are named rather than defaulted, so the receipt records
what the claim was measured against. The host
receipt and stage-gate evidence record the tier and its print-ready
eligibility. Release requires passing full-tier evidence; a lower-tier product
publishes a digitally verified exchange solid whose printability is unverified.

The legacy full-tier replay path is retired: it would rerun a
`final-fresh-exports-strict-fit` verifier, and `--exports` is gone. The restored
full tier is a different command, so a pre-tier receipt cannot be replayed into
it. For frozen older runs, Make and Playtest replay
evidence remain persisted under separate host-owned stage paths, and those runs
keep their own materialized skill bytes.

## Terminal published Release

Codex prepares `artifacts/release/package` with at least:

- a self-contained printable `MANUAL.pdf` designed for the physical box;
- canonical product schema v5 bound to the exact Made product, contents,
  limitations, and `playtest_status: not-run`;
- canonical `PLAYTEST-NOT-RUN.json`, with no Playtest claims; and
- optional editable source or accessible text companions.

Two host-owned inputs sit beside the sealed Made tree for Release. After the
Make CAD gate passes, the host renders the sealed assembly, each declared
`presentation.states` mesh, and a signature strip with its pinned three.js
renderer into `artifacts/make/rNNNN/renders/`, bound to the Made product hash
in `renders.json` (private copy under the host state); `STAGE.json.host_renders`
lists them and `MANUAL-DESIGN.json` may cite them as `renders/<name>.png`. At
publication the host derives one production mesh per sealed occurrence from
the assembly-package for the Factory and ships the rendered hero as the
cover. Neither can change a gate decision: an unavailable renderer leaves
Release exactly as before. The run's Codex session stays private host state;
no transcript ships with the listing.

Spark/Forge use NativeRelease schema v3 with `MANUAL.pdf` and product schema
v5/`manual-ready`. Quest uses NativeRelease schema v2/product schema v4 bound
to passing Playtest evidence. Legacy NativeRelease schema v1
remains readable only with `MANUAL.md` and product schema v3/`page-ready`;
historical bytes retain their original validation and hashes.

The materialized `manual-design` skill guides print-format choice, customer
copy, product-derived visuals, guided first use, complete reference, care and
safety, grayscale readability, and page-by-page visual review. Codex may use
embedded fonts, vectors, or raster images but cannot use external PDF
dependencies, active content, credentials, or remote receipts. The trusted
host parses, bounds, rehashes, and seals the exact PDF; it never scores beauty
or promotes digital evidence into a physical claim.

The PDF worker supports Linux and macOS. Linux requires `RLIMIT_AS`; macOS
skips only fully unbounded memory limits that Darwin cannot lower. Both retain
CPU, file, timeout, parser, and render bounds; other platforms fail closed.

Release completes only after the host replays the
digitally-verified-not-print-ready CAD tier, validates the exact `MANUAL.pdf`, imports
the exact CAD/manual handoff, publishes it, and verifies public page and manual
readback hashes. Missing credentials or a remote outage leaves Release waiting
and resumable; the durable effect ledger reconciles before retry. Local
credentials belong in private
`$WORKSHOP_HOME/credentials/inventors/<inventor-id>.env` files and are loaded
lazily only after the native turn exits. Interactive hosts store the publishing
credential issued by the Autonomous Toys API against the Inventor named by
explicit browser authorization. The existing Factory session exchanges that
credential for a 365-day bearer only when Release needs it and keeps the bearer
in memory. Browser authorization uses a short-lived, single-use code and PKCE;
the website performs a top-level redirect to the loopback callback, and the CLI
exchanges the code directly with the Autonomous Toys API. Inventor provenance
remains independently sealed in the product facts
and selects only the matching host credential file, whose embedded Inventor id
must also match.
Codex 0.145.0 or newer runs with Workshop's strict
permission profile: all filesystem reads are denied by default, the exact
absolute toy project is writable, immutable instructions remain read-only,
only minimal tool paths plus the identity-bound Workshop Python runtime and
launched Codex executable are readable, and the surrounding checkout and
sibling toys stay denied. The Codex grant is file-only and lets its built-in
sandboxed filesystem helper re-execute the already trusted binary for native
file tools such as `apply_patch` and `view_image`; it does not expose
`$CODEX_HOME` or the Codex package directory. The immutable project-root
marker also prevents builder `AGENTS.md` inheritance, and dotenv files remain
denied. Direct command networking uses Codex's managed proxy in limited mode
for the Step.parts API and site, GitHub media, and catalog Vercel-blob asset
hosts, together with an exact reviewed list of official
supplier drawing hosts needed by powered-product Make. This lets the locked
Make skills retrieve and verify purchasable component CAD and mechanical
drawings without granting arbitrary outbound access. Native web search remains
a separate model tool. Codex authentication may enter the root runtime process,
but secret-named values are excluded from model-generated command environments.
Factory credentials never enter the Codex subprocess, prompt, run artifacts,
or status output.
Public publication is not evidence of physical manufacture or delivery.
For PDF-first publication, the host also downloads the exact immutable
`<project_url>MANUAL.pdf` from Factory's pinned public CDN without credentials
and hash-compares it with the sealed Release before accepting remote draft or
public evidence. The verified URL is exposed in status; this proves remote
manual bytes, not printing or box insertion.

Factory assigns an import with no category to its first active category.
Workshop therefore sends Factory's canonical `toys` slug explicitly instead
of accepting that order-dependent default. The authenticated private readback,
durable receipt, publication preflight, and public readback must all preserve
the same slug. If `toys` is no longer active, the import fails closed; Workshop
does not fall back to an unrelated category. Historical receipts that never
claimed a category remain readable under their original request semantics.

## Materialized instructions and skills

Canonical product-run sources live at:

```text
.agents/product-run/AGENTS.md
.agents/product-run/.agents/skills/autonomous-workshop/**
src/workshop/make/skills/{cad,design-reference,electromechanical-integration,
                          image-to-cad,make-round,print-details,
                          product-design,step-parts,wiki}/**
src/workshop/release/skills/manual-design/**
inventors/<id>/{inventor.json,TASTE.md,skills/**}
```

At project creation the host also generates one deterministic
`.codex/agents/<id>.toml` for every eligible Inventor. It follows Codex's
project-scoped custom-agent schema and is derived from those exact source
bytes; it is not a second hand-written identity system.

Every Inventor declares one primary `<id>-inventor` skill tree. Additional
Inventor-prefixed trees and their scripts/resources are optional. Only exact
trees declared and hash-bound by the Inventor manifest are packaged,
materialized, and made available to a product run; none auto-run.

The installed package carries a byte-for-byte snapshot. At run creation the
host copies these into the toy project, hashes every instruction byte,
and binds that manifest to the run. Resume fails closed if the materialized
instructions changed. Do not install the project skill globally or maintain a
second hand-edited copy.

## Repository ownership

```text
$WORKSHOP_HOME/runs/<product-id>/workspace/    private product run / Codex CWD
$WORKSHOP_HOME/state/<product-id>/             trusted checkpoints and effects
toys/<inventor>-<slug>/                     sanitized public examples only
.agents/product-run/                        complete toy-project template source
  AGENTS.md                                 product-run constitution
  .agents/skills/autonomous-workshop/       native workflow instructions
inventors/<id>/                              reusable Taste, source manifest, and skills
src/cli/                                     parsing, presentation, and exit codes
src/workshop/runtime/                        session and trusted effect boundaries
src/workshop/workflow/native_run.py          trusted whole-run host composition
src/workshop/workflow/                       lifecycle and checkpoint protocol
src/workshop/<stage>/                        contracts and deterministic gates
src/workshop/make/skills/                    reusable Make domain skills
src/workshop/release/skills/manual-design/   reusable Release manual skill
src/workshop/integrations/                   credential-bearing host adapters
tests/<component>/                           component tests
```

The repository-owned
[`manual-design` skill](../src/workshop/release/skills/manual-design/) is
materialized into product runs; it is not a second workflow engine.

The `src/` layout and single `workshop` namespace stay. The `cli` package is an
installed sibling under `src/`; tests remain under top-level `tests/`.

## Acceptance bar

The native-runtime cutover is healthy only when deterministic tests and a real
private Wish demonstrate that:

1. one session id spans every native stage;
2. stale checkpoint or subject hashes are rejected;
3. changed artifact bytes fail their next gate;
4. each new run follows exactly its frozen Spark, Forge, or Quest route, with
   no artifacts or gates for passed-through stages;
5. every sealed Made result remains bound to the exact accepted Invent result
   it was built from;
6. Spark/Forge Release records Playtest as `not-run`; Quest Release binds its
   passing evidence; every exact `MANUAL.pdf` passes structural validation;
7. no credential reaches the native subprocess or its readable filesystem;
8. terminal Release requires exact passing full-tier, print-gated CAD evidence,
   validated `MANUAL.pdf`, and authenticated public readback bound to those
   hashes; printability is asserted only from that passing gate, at the nozzle
   its command names;
9. an optional Git snapshot can be retried after terminal Release and preserves
   every sealed Invent/Make/Playtest attempt, Make product render, revision
   request, and evidence tree without copying native-session or credential
   state; and
10. the executable Workshop run ends at Release and makes no claim of physical
    printing, delivery, or review.
11. a schema-v1 v3 Codex Spark run uses frozen low reasoning, its 64k compaction ceiling,
    and a 60-minute boundary per native turn across both active stages (20
    minutes for v3 runs frozen before 2026-09-03); v2, v1,
    and unmarked historical runs retain their prior exact runtime-policy
    bindings; and
12. a schema-v1 deep-v13 Codex Forge or Quest run uses index-first bounded high Invent
    with a medium source-first finalization handoff, one 16-minute medium Make proof runway
    followed by a 15-minute high source handoff and normal 30-minute recovery,
    medium later stages, 192k compaction (256k before ADR 0051), an eight-turn CLI invocation cap, and
    one-time proof-turn marker accepted into a private checkpoint-bound receipt
    with no gate authority, a private run cache, deferred broad CAD guidance,
    one batched mandatory read, immediate source work, root early inspection,
    three fixed-camera exact-state renders, batched interpreter-prefixed CAD
    commands, and exact `gen_step()` state entries, source-first proof sealing,
    freshness-bound generated/render evidence, direct recovery on explicit
    final-Make resume, and one evidence-triggered thickness-reference route,
    while older exact runs retain
    their original profile.
13. a schema-v2 Manager project freezes the selected agent, model, and
    reasoning effort; resume reconstructs that exact choice, while schema-v1
    projects retain their historical stage-shaped reasoning behavior.

## Engine portability

| Manager runtime | Status |
|---|---|
| Codex | Implemented default |
| Claude Code | Experimental adapter; native token usage measured and budgeted |
| Grok Build | Experimental adapter; no token usage reported |

The stable seam is the persistent toy project, stage objective and proof
condition, `STAGE.json`, compact outcome protocol, start/resume adapter, and
bounded native-specialist delegation—not Codex prompt syntax or one vendor's
custom-agent file format. Every future adapter must preserve the root Manager
role, exact Inventor binding, host-owned gates, sandbox, checkpoint, and effect
authority.

Every Inventor and Make role agent is sealed once as a Codex custom agent under
`.codex/agents/`, which stays the identity binding. A Claude Code run also
receives each one under `.claude/agents/<name>.md`, rendered deterministically
from those bytes (`runtime/agent_projection.py`): the model is inherited, an
explicit effort such as the Component Reviewer's `low` carries over, and the
Codex-only wait sentence becomes Claude Code's. A source that still names a
Codex-only wait fails closed. The projections are run inputs; reopening a run
refuses one that differs from its Codex source, or an extra one. Before this,
a Claude run had no spawnable Component Worker or Reviewer, so its root built
every Component itself. Grok Build receives no projection yet.

A new Codex or Claude Code run also seals a `make_round` guard (ADR 0080): a
`PreToolUse` hook script in host state, outside the workspace, whose sha256
the checkpoint binds. Claude Code receives it through `--settings` and Codex
through `--enable hooks` and a launch-time `--config`, because Codex runs with
`--ignore-user-config`. The hook admits a component round only from a
`component-worker`, passing it a one-time nonce, and admits review records and
assembly rounds only from the root. The host refuses Make output holding a
component round whose nonce it did not issue. Frozen and Grok runs have no
guard. On Claude Code, which has no sandbox, the guard is tamper-resistant,
not tamper-proof.

In a new run `make_round` also enforces the component round policy
(ADR 0081): a passing component round must be reviewed before the
Component's geometry may change, a Shape Round is the first geometry change
after a disagreeing review, and an agreeing review or a Component Acceptance
locks the Component. A Shared Helper change the Component imports unlocks it
automatically; an assembly repair unlocks it only through the Manager's
record-only `--record-unlock`, which the guard admits from the root alone. A
rerun that rebuilds the reviewed B-rep carries the review forward. A
component packet binds only the Component's own files and the Shared Helpers
it imports, and a round that fails its checks is not rendered. Frozen runs
keep their materialized `make_round`.

A new Claude Code run also binds each Component's reviews to one proven
Component Reviewer (ADR 0081, extended by issue #77). The guard is registered
for `Read` and `SubagentStart` as well: it logs every subagent the runtime
starts and every `Read` by a `component-reviewer`, with the agent id, the
resolved path and the sha256 of the file, beside the nonce table in host
state. The launcher sets `WORKSHOP_REVIEWER_RUNTIME=claude`, so
`--record-review` requires the reviewer's 17-hex native agent id and binds a
Component's first id. The checkpoint freezes `component_reviewer_binding`,
and Make acceptance refuses a recorded review whose reviewer was not started
as a `component-reviewer`, did not read every image of the reviewed packet
with its exact bytes, or differs from the Component's earlier reviewer.
Codex runs keep the free-text reviewer until Codex exposes equivalent
subagent and read evidence.

A Manager's ruling on a Component's Blocked Report binds that Component's
reviewer (issue #97, amending ADR 0081). Every later component packet and
summary carry the Component's decided rulings as `rulings`, copied from
`measure/blocked-reports.jsonl`, and the rulings join the carry key, so an
unchanged rerun after a new ruling is reviewed afresh without a Shape Round.
The review request stays the packet path and hash. A reviewer who thinks a
ruling wrong lists it under `ruling_disputes`, not `differences`: it costs
no Shape Round, never reaches the worker, and a dispute-only review agrees.
`--record-review` refuses a review of a packet rendered before the latest
ruling. Frozen runs keep their materialized `make_round` and definitions.

make_round only appends to a Blocked Report ledger, and the host holds it
to that (issue #181, amending ADR 0081). In a guarded run the make_round
guard, before every make_round call and on the root's turn end, and the
host, at each Make gate, log the size and sha256 of each of this run's
ledgers in host state. Make acceptance refuses a ledger that no longer
begins with every logged read. `workshop fix` clones no source ledger into
`revision-work/`; the read-only `revision-source.zip` keeps it as the
source's record, and none of its reports, open or answered, holds or binds
the fix run.

A new run may also amend its own Design Contract inside Make (ADR 0085), but
only for a Contract Contradiction whose smallest fix no sealed reference
image shows. The root proposes it with `make_round --propose-amendment`, a
fresh `contract-reviewer` (the third fixed Make role agent) confirms that the
rows cannot both hold, that the change is the smallest and that no reference
shows it, and `--record-amendment-review` records the verdict in the CAD
project's `measure/contract-amendments.jsonl`. Only requirement and
Interface text change; `WISH.json` and the images keep their bytes, and
`make_round` reads the sealed contract with every applied amendment. At Make
acceptance the host replays that ledger against the sealed contract by
hash, derives each status from the verdict, and on Claude Code also requires
a `contract-reviewer` the guard saw start and read every sealed reference.
The Make gate receipt seals every amendment, and the run receipt lists every
amendment of every attempt from the ledgers. A refusal that only found a
smaller change allows one Smaller Retry (issue #96): the same rows, each new
text the refused `from` with only deletions applied, to another fresh
reviewer. The tool and the replay refuse any other proposal quoting rows an
earlier amendment quoted, and each retry names the amendment it follows as
`retry_of`.

The owner may answer a Contract Contradiction need on resume (issue #100):
`workshop resume <wish-id> --amend-contract CONTRACT.md`. The host diffs the
file against the contract the run reads now (sealed, then applied in-run
amendments, then earlier owner amendments), refuses anything beyond
requirement text, Interface text and prose, keeps the run's sealed name
line, and records an Owner Contract Amendment by hash in the run root's
`CONTRACT-AMENDMENTS.json` and its own host-correction ledger before the
session resumes. Rounds read the owner's rows, Components whose own rows
changed unlock, and in-run amendments close: Make acceptance refuses one
numbered after the owner's first amendment and refuses a run-root file that
does not hold exactly the owner amendments the host recorded. A run whose
frozen `make_round` or finalizer lacks the owner-amendment marker is
refused before anything is written.

A new run whose sealed Design Contract has an Interfaces section (ADR 0082)
also proves the meetings between Components before assembly. The Workshop
Manager builds samples of the Shared Helpers under `samples/` and runs
`make_round --shared-helpers`; a pass freezes the helpers by hash, component
rounds refuse to start before that freeze, and each later component round
reports a frozen helper it imports that changed, with every Component that
imports it. A component round of a separable Interface checks its Keep-out
Envelope with `check_envelope`. `make_round --interface <id>` runs the
coupled motion check of one Coupled Interface on its locked Components only;
a failure unlocks the contract's yielding Component with the check's
evidence, and `--require-component-passes` and the final verifier require a
current passing check of every Coupled Interface. The guard admits both
modes from the root alone. The final verifier lists each Interface with its
proof in `component-acceptance.json`; the Make finalizer copies the list
into `product.json`, and the host seals it into its Make receipt and the run
report. Contracts without the section and frozen runs keep the earlier
protocol.

The Claude Code adapter reports native token usage to the host through the
same per-turn contract as Codex: gross input and gross output, plus a
cached-input, cache-write-input and reasoning-output detail that travels
together or not at all. One `claude --print --output-format stream-json`
invocation is one host turn. The adapter reads the terminal `result` event's
`modelUsage` per-model totals, which Claude Code 2.1.x documents as covering
every model call in that invocation (main loop, subagents, compaction) and as
starting fresh on `--resume`, and sums them across models: gross input is
`inputTokens` plus `cacheReadInputTokens` plus `cacheCreationInputTokens`
because Claude's `inputTokens` counts only uncached input; cache reads are
cached input; cache creation is cache-write input; `thinkingTokens` is the
reasoning subset of `outputTokens`. Per-block `assistant` usage is never
summed (the CLI marks it non-final and repeats it per content block), an
earlier `result` is replaced by the latest running total rather than added,
and the result's `usage` and `total_cost_usd` are not read, so nothing is
double counted and no dollar figure is carried. A result without valid
per-model totals leaves that turn unmeasured; totals without a
`thinkingTokens` subset keep the gross counters and leave the economics
breakdown unavailable, exactly as a base-only Codex turn does. An error
result, whose totals Claude Code zeroes, is a failed turn, not a zero-token
measurement. `workshop status --json`, checkpoints and the public
`TOKENS.json` then say `measured`, `partial` or `unavailable` for a
Claude-managed run with the same schema-v3 shape as a Codex run.

Claude Code runs created from ADR 0078 on also carry the product token
allowance described below, enforced while the turn streams. The adapter then
passes `--forward-subagent-text`, so subagent requests reach the stream, and
reports a running total per invocation to the host. Each request counts once,
by message id, and the terminal `modelUsage` raises (never lowers) that total,
which adds compaction and final output. Each native session is one observed
thread of the ledger, named by its `session_id`: a resume's result totals the
whole session, so a resumed invocation replaces its session's charge with the
prior charge plus its streamed requests, raised by that result and never
lowered, and increments the thread's `invocations`; only a new session adds a
thread (#84). Threads recorded before sessions were named keep their recorded
charge, duplicates included. The host kills the turn as soon as the total reaches the cap,
records `token-budget-stop.json`, and keeps the session resumable. A request
that streams no event cannot be stopped midway, so a turn may overshoot the
cap by its last requests. Claude runs created before ADR 0078 keep their
unbudgeted policy on resume.

A Claude Code run that freezes `context-compaction-v1.md` passes
`--autocompact 256000`, so the session compacts in a 256k window instead of
growing toward the model's 1M context; the window is bound in the session
checkpoint and cannot change on resume. Codex keeps its profile's ceiling,
because 256k sits at the edge of Astra's window (ADR 0051). See
[ADR 0079](adr/0079-claude-runs-compact-in-a-256k-window.md).

## Product budgets and legacy timeouts

New Codex and Claude Code runs freeze `token-budget-v1.md`: `--max-tokens` defaults to
30,000,000 input-plus-output tokens across all stages, native children and
resumes. Cached input is included once; reasoning is already part of output.
The host persists completed-request usage from a Codex 0.153.4-or-newer rollout
adapter. The reader validates the exact rollout identity, task boundaries and
counter schema, so an incompatible newer format still fails closed. A valid
request awaiting its first usage report has no time
limit and remains explicitly pending. Unavailable, malformed, or regressing
established accounting fails closed. Oversized native compaction records are
validated in bounded chunks without retaining their history or recounting
embedded usage. Oversized visual `custom_tool_call_output` records receive the
same bounded framing validation and are discarded; other oversized response
items remain unsupported. Ancestry discovery reads only a bounded first metadata record
from each candidate; unrelated bodies are never usage inputs. Selected files
are streamed to their observed size without an aggregate file-size spending cap;
ordinary record bounds and identity validation remain.
Completed root-turn input/output usage is reconciled against the native terminal
event before a saved proposal or effect can advance. Supported terminal events
may report request-local deltas or cumulative root counters; both require an
exact monotonic relationship to the rollout ledger. Unresolved accounting
survives resume in private host state. Canceled or still-in-flight descendants
are not presented as completed usage. In-flight requests may overshoot the
observed cap.
`resume --max-tokens N` changes the total cap without resetting consumption.
Normal twenty-minute splits and aggregate time/turn allowances are superseded;
there is no wall-clock launch watchdog or native-turn, proposal-retry, or
lifecycle-round execution cap for token-budget products. Daydream is outside each product
allowance. The rollout and reconciliation details above are Codex's; a Claude
Code run meters its streamed invocations instead (ADR 0078). Other runtime
adapters retain their frozen policy. See
[ADR 0049](adr/0049-product-wide-token-budget.md). Quiet Arc completed a live
Spark/Codex/Astra/medium trial with same-session recovery and verified Factory
publication within its 10M-token allowance; physical manufacture is untested.

Older marked Codex runs freeze `lifetime-budgets-v1.md`, which supersedes the
command-clock behavior below: 40 minutes of native execution per stage and
60 minutes across the product, including explicit resumes. The host reserves
each turn's allowance durably before launching, then settles elapsed time.
A crash leaves its reservation charged. Resume cannot replenish it; missing
or invalid state fails closed. Status exposes `budget` with scope
`lifetime-native-execution`. Host verification and external effects are not
charged to this native allowance. Token telemetry remains separate and may be
partial. See [ADR 0047](adr/0047-motion-review-and-persistent-native-budget.md).

New Make instructions construct coupled-motion animation with the same
source assembly, occurrence index and pose table used by `check_motion`.
Schema-v2 evidence records the selected samples and camera; validation rebuilds
the state meshes and GIF after the independent `MOTION-REVIEW.json` is checked.
Rehashed files must still match the declared poses. Still images judge
appearance; mechanical gates retain their separate role. See
[ADR 0060](adr/0060-reconcile-declared-motion-states.md).
Spark may revise unsealed styling decisions with recorded provenance, without
discarding the Wish's required function or constraints. Frozen older runs do
not gain either review behavior on resume.

A run frozen with `.agents/skills/autonomous-workshop/references/budgets-v1.md`
uses the following limits and no turn counters:

| Clock | Limit | Bounds |
|---|---|---|
| One native turn | 20 minutes for budgeted Codex Spark v3; at most 60 minutes otherwise | one stretch of agent work |
| One step | 120 minutes | all of Invent, or Make, or Playtest, or Release |
| One toy | 6 hours | its sealed brief through its published page |

A turn is bounded by its launcher ceiling, its budgeted profile ceiling, and
whatever its step and command have left, whichever is smaller. Since
2026-09-06, budgeted Codex Spark v3 explicitly caps that result at 1,200 seconds
(ADR 0046). Unbudgeted sessions retain their existing runtime-policy binding.
A step may take as many turns as
it needs; when a turn ends without the stage finalizer having run, the host
resumes the same session and the same Goal automatically. A step gets room for
two maximum-length turns precisely so a slow turn can be resumed rather than
discarded. When a clock runs out the build stops with one sentence naming the
clock and the session stays checkpointed; `workshop resume` grants fresh
clocks.

These clocks are per CLI invocation, not durable lifetime limits: repeatedly
resuming the same toy can exceed six hours in total. A 20-minute turn limit
does not imply a 20-minute product or bound total spend across explicit resumes.

The Inventor's daydream loop (`workshop start`) is **not** bounded by these
clocks. They are created once per toy, so the loop dreams and builds until
`workshop stop` or Ctrl-C, and every toy begins with fresh clocks.

Retired for budgeted runs: the three-unfinished-turn window, the
two-recoverable-turn window, and the per-command native turn caps. Still in
force: the Invent-Make-Playtest round budget, the proposal rejection budgets,
and every deterministic gate, because those are quality rules rather than
timers. Runs frozen before this capability keep the historical behaviour
described below.

## Run profiles, review protocol, and recovery windows

These operator notes moved here from the README architecture section on
2026-09-02 so the README stays short. They describe the frozen per-run
economics profiles, the Make review protocol, and the bounded recovery
windows exactly as they stood; newer sections above take precedence where
they overlap.

Schema-v1 Codex Spark runs freeze low reasoning, a 64k automatic context-compaction
ceiling for their one persistent Make-to-Release session, and a 60-minute
boundary per native turn (20 minutes before 2026-09-03). A timeout resumes the
exact session and Goal through the existing bounded recovery path; it is not a
stage deadline.
Schema-v1 Forge and Quest runs begin Invent with a 20-minute high-reasoning turn and
use a 10-minute medium source handoff only when needed: finalize an existing
source first, or write then finalize before any refinement. A compact index
covers every exact Taste header before Codex reads only the best three full
Inventors. Make starts with one 16-minute medium real-state proof runway at 192k
context; after exact proof bytes are durable, a checkpoint-bound marker returns
control to the host and the same Make Goal resumes at high reasoning with a
15-minute source handoff before normal 60-minute recovery (30 minutes before
2026-09-03). Playtest and Release use medium, every stage compacts at 192k,
and one CLI invocation stops after eight native turns. The host binds a private
writable cache; the proof turn defers the broad CAD skill, batches its required
reads, makes source the next durable action, and batches generate/export/render
in one foreground call. It uses three distinct exact-state STLs and root
inspection for the early direction check
and reserves independent blind critique for final Make. Their novelty must come
from one strong relationship or interaction
that Make persists and has one independent critic inspect blindly as its first
proof—not gratuitous parts or mechanisms. The proof marker is only a liveness
boundary; it is not a gate or stage transition. If proof recovery is needed,
v13 retains v12's evidence-first seal before any new design work and the host
rejects stale generated or render bytes. An explicit operator resume after a
valid final-Make proof starts directly in normal recovery instead of replaying
the 15-minute source phase. A current thickness failure may load its complete
region table and the one print-optimisation reference before one all-regions
repair; unrelated reference browsing remains out of scope. Frozen deep-v12
retains its original operator-resume behavior, and deep-v11 retains its proof
recovery. Frozen deep-v10 runs retain
their original less prescriptive Invent recovery. Frozen deep-v9 runs share
the 192k compaction ceiling, viewpoint-only proof, and normal 30-minute final Make;
frozen deep-v8 runs retain their 24k compaction. Older runs keep the exact profile
they started with. These are
economics policies, not quality waivers: every effort still passes its full
deterministic product and publication gates.

The reverse arrows are evidence-bound repair routes, not free-form retries.
Make can return a Forge or Quest run to Invent only when exact saved evidence
shows that the sealed concept cannot be built as specified. Quest Playtest
returns directly to Make for a build defect or directly to Invent for a concept
defect. Each return starts a new stage Goal, invalidates stale downstream
artifacts, and consumes the run's shared revision budget.
If a Make or Playtest proposal cannot be safely reopened, Workshop quarantines
its exact bytes and returns bounded, hash-bound repair feedback to that same
stage instead of losing the run or weakening the gate.
The Make finalizer removes safe derived `__cadgen__` cache files and prunes
empty directories when its sandbox permits. Byte-free directories that the
sandbox protects from unlink are ignored by both finalizer and host inventory;
every file, symlink, special node, stable CAD export, source, measurement, and
render remains exact and fail-closed. Before resuming a frozen Make protocol
that still requires directory deletion, the trusted host also prunes only
empty product directories while holding the run lock; it never removes files
or follows links.
For new runs it also requires two inspected chromatic exact-product renders:
`<cad-project>/snap/iso.png` is the hero, while
`<cad-project>/snap/signature.png` shows the signature interaction, reveal, or
anti-generic detail without relying on marketing copy. When geometry changes,
it uses fixed-camera exact-state STEPs; motion-sheet poses of one shape are
only viewpoint evidence. Before spending that review, Make generates every
declared entry with `--write` and runs the print gates, and the review binds
the passing per-part thickness and overhang reports through
`print_gate_sha256s`. The
schema-v8 `SIGNATURE-REVIEW.json` records one bounded
independent critic's unprompted held object, volumetric form, subjects, action,
and spatial or causal relationship before the Wish is revealed. That same
critic then compares each dimension and the concept's anti-generic signature
with the exact Wish and canonical concept. It must enumerate every explicit
positive and negative held-form constraint, cite blind visual evidence for each,
and report no blocking visual defect. A prototype/device read, dominant exposed
mechanism, zoom-dependent signature, raw faceting, unclear state change, or any
visible caveat is blocking. This historical protocol permitted two review rounds;
new runs use four under ADR 0060 and then
performs one integrated final verifier. The finalizer accepts only the current
passing `final` report, so omitting a failed check cannot spend a host isolated
rebuild.
The final verification report must live inside the declared self-contained CAD
project, catching a misplaced build entry before the host pays for an isolated
rebuild.
The public toy README may use only this explicit presentation-render
family as its local hero; arbitrary diagnostic images and black/white likeness
masks are never promoted.
If a native turn simply returns before writing a proposal, Workshop continues
the same checkpointed Goal automatically, explicitly reminding the session
that its finalizer has not run. Three consecutive normally returned turns
without a proposal stop that command early with the exact session still
resumable; this prevents one stuck Goal from silently consuming the shared
32-turn command budget. An explicit `workshop resume` starts a fresh bounded
continuation window without creating a second root session.
A native timeout or recognized provider disconnect follows a separate, smaller
window: two consecutive recoverable turn failures stop the command with the
same session checkpointed. An explicit `workshop resume` starts a fresh
two-failure window. This prevents repeated profile-bound native timeouts from
silently rolling through the full 32-turn command budget.
The one automatic recovery turn also receives a fixed critical-path reminder:
reuse existing bytes, avoid restarting exploration, do not make finalization
depend on a child agent, and prioritize remaining deterministic checks plus the
stage finalizer.
When a concrete operator or environment condition truly blocks a stage, the
same run-local finalizer can write one checkpoint-bound `waiting` or `failed`
need with no artifact or transition. The host stops immediately and preserves
that reason in its private checkpoint; both the immediate command receipt and
later `workshop status` calls print it as `Need:`. Chat prose is never treated
as a durable need, and agents are explicitly forbidden from using this path
for ordinary unfinished or repairable work.

Saved explicit reasoning choices remain supported through `workshop resume
--effort medium`. The host validates its private `reasoning-effort.json`
history and uses that selection for subsequent turns; omission retains it.
The original MANAGER.json is provenance, not overwritten runtime policy.
The resumed Manager receives the choice for subsequent native child work.
This restores the existing operator override without changing the team's
motion-policy defaults or native usage reconciliation.

Historical per-response native usage remains supported alongside the newer
notification replay handling. If a rollout contains a response ledger, its
complete response/session identities, compaction references and notification
coverage are validated; malformed or incomplete ledgers never fall back to
notification totals. Ledger-free rollouts retain the team's replay rules.
The bounded oversized-record parser preserves compaction usage metadata and
continues accepting visual custom-tool output without retaining its body.
Offline replay on 2026-09-14 reproduced Cratercade's saved 608,046,967 tokens
across 29 threads exactly. This is accounting recovery, not Make completion.

For response-ledger sessions, a completed native turn may report a restored
notification baseline that differs from both lifetime totals and the current
invocation's delta. The reader exposes the last notification only after exact
response coverage is validated and no later response awaits notification.
Terminal reconciliation accepts an exact input/output match to that snapshot
only when lifetime root usage also advances; the complete ledger remains the
charged total. Ledger-free sessions keep the existing delta/cumulative rules.

Print-gate Markdown reports retain the same explicit `RESULT:` verdict emitted
on stdout, including failing verdicts. The frozen Make finalizer consumes that
report contract. Restoring the summary does not change measurements, thresholds,
or exit status; refreshed runs regenerate reports through the actual tools.

After an explicit tool refresh, an unaccepted Make outcome from the exact
recorded predecessor checkpoint is preserved in private quarantine and removed
from the pending slot. The same native session must finalize again against
the new tool bindings. Recovery walks only consecutive host correction records;
unrelated checkpoints and stages retain their normal refusal. This also repairs
an interrupted refresh without accepting or rewriting the old proposal.

Spark schema-4 Release packets reference the sealed Made contract through its
exact path, file hash, contract hash and product manifest hash. They do not
duplicate its potentially large file inventory into the bounded native packet.
The host still reads and validates the complete typed contract before preparing
publication; modified sealed bytes remain refused. No native Release turn is
introduced, and legacy PDF, Forge and Quest packet contracts remain unchanged.

Factory transport opts into compressed Packs only when an uncompressed Pack
would exceed the existing 50 MiB upload cap. Level-9 ZIP DEFLATE preserves all
files and the logical manifest identity; small/default Packs retain their
historical ZIP_STORED bytes. Validation enforces one compression method,
canonical headers/order, exact file hashes, the 256 MiB per-file (95 MiB before
2026-11-30) and 512 MiB
expanded-tree caps, and exact archive reconstruction. Compressed byte identity
is tied to the compressor implementation, not promised across zlib versions;
the actual uploaded archive hash remains part of effect reconciliation.
The local Factory backend import contract accepts ZIP compression and bounds
upload and expanded size separately. No package files or gates are omitted to
meet the transport limit.
