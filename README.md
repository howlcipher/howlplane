<div align="center">
  <h1>HowlPlane</h1>
  <p><strong>An AI Engineering Control Plane</strong></p>
  <p><a href="https://howlcipher.github.io/howlplane/"><strong>[ Documentation & Interactive System Console: howlcipher.github.io/howlplane ]</strong></a></p>
  <p>
    <img src="https://img.shields.io/static/v1?label=HowlPlane&message=Active&color=4a5aa8&style=for_the_badge" alt="HowlPlane Badge" />
    <img src="https://img.shields.io/static/v1?label=Skills&message=41&color=39ff14&style=for_the_badge" alt="Skills Badge" />
  </p>
  <p>
    <img src="https://img.shields.io/static/v1?label=Runtime&message=Python&color=3776AB&style=flat_square&logo=python" alt="Python Badge" />
    <img src="https://img.shields.io/static/v1?label=Binary&message=Go&color=00ADD8&style=flat_square&logo=go" alt="Go Badge" />
    <img src="https://img.shields.io/static/v1?label=Container&message=Docker&color=2496ED&style=flat_square&logo=docker" alt="Docker Badge" />
    <img src="https://img.shields.io/static/v1?label=Env&message=Linux&color=FCC624&style=flat_square&logo=linux" alt="Linux Badge" />
  </p>
  <p>
    <a href="https://github.com/howlcipher/howlplane/actions/workflows/release_installer.yml"><img src="https://github.com/howlcipher/howlplane/actions/workflows/release_installer.yml/badge.svg" alt="Release Installer" /></a>
    <a href="https://github.com/howlcipher/howlplane/actions/workflows/test.yml"><img src="https://github.com/howlcipher/howlplane/actions/workflows/test.yml/badge.svg" alt="Tests" /></a>
    <a href="https://github.com/howlcipher/howlplane/actions/workflows/docs.yml"><img src="https://github.com/howlcipher/howlplane/actions/workflows/docs.yml/badge.svg" alt="Docs" /></a>
  </p>
</div>

***

> **HowlPlane** coordinates AI-assisted engineering work across heterogeneous repositories through shared context, deterministic task routing, independent adversarial reviews, repeatable verification, durable evidence, and human-controlled authority boundaries.

### Core Directives
> - *AI proposes and implements work.*
> - *Policies constrain actions.*
> - *Independent reviewers challenge assumptions.*
> - *Deterministic tools verify claims.*
> - *Evidence records historical truth.*
> - *Humans authorize consequential risk.*

### Quick start

1. Install HowlPlane (see [Global Installation & Setup](#global-installation--setup)).
2. `cd` into a Git repository.
3. `howlplane setup` checks the repository, your AI workers and workspace trust, offers to prepare the repository (it asks before authorizing anything), and tells you what to run next.
4. `howlplane start` starts HowlPlane working on the repository. In scripts or any non-interactive shell, choose the authority explicitly: `howlplane start --authority safe`.
   HowlPlane starts in `local_only` mode, which forbids hosted AI workers. To let it use your installed AI CLIs, set `operating_mode = "connected"` in `~/.config/howlplane/config.toml`; `status` tells you when this is what is blocking work. Its `Workers` line counts only the workers routing could use, and names how many more are installed but not routable.
5. `howlplane status` shows whether it is healthy, what it is working on, and exactly what you need to do, if anything.
6. `howlplane logs --follow` shows the details as they happen.
7. If status says `OWNER REQUIRED`, run the command it prints: `howlplane approve ID` or `howlplane reject ID`. The id can be a task, a parked work item or a repository proposal; HowlPlane works out which.
   `howlplane reject ID` for a task does not touch the working tree. After recording the rejection it lists the changes that task left there (from its recorded baseline, so changes you made before the task are not included) and prints the `git restore` and `git clean` commands that would discard exactly those paths. It never runs them. If the baseline is missing or unreadable it says the changes could not be determined. With `--json` the decision gains one `leftover_changes` key.
8. `howlplane stop` pauses safely and keeps all state; `howlplane start` continues.
9. Something wrong? `howlplane doctor` (`--ready` gives a one-word answer for scripts).

Running `howlplane` with no arguments shows where this repository stands and what to do next. Add `--json` to `status` and `doctor` for a stable machine-readable contract; `howlplane status --verbose` shows the project diagnostics (verification plan, locks, task runs).

Three names to keep straight: **Plane** is the governed engine and control plane (this repository). **Board** is the rich human work surface; it reads the contracts Plane publishes and is not part of this repository. The **Factory** is the persistent engineering loop Plane runs; you never need to name it for daily use. `howlplane --help` lists the everyday commands first and the advanced ones after.

The persistent factory supervisor uses one lock per state directory. A second
process is rejected without changing the durable record of the active process.
Review, verification, and hygiene policy files remain human only, and skipped
required checks never authorize a merge. PR and merge boundaries reconcile
remote state before replay. Branch-push recovery accepts only the expected
remote commit and parks mismatches for human reconciliation. CI evidence is
bound to a stable, live PR head SHA before it can authorize a merge.

An expired Claude OAuth session is recorded as `AUTHENTICATION_REQUIRED` in
durable provider capacity state. Routing can consider another eligible worker;
authentication repair remains an operator action.

OpenCode 2.6.4 is available as an opt-in, text-only planning resource. It requires
explicit selection, an exact `opencode-go/...` model, and current operator
confirmation of included Go entitlement, disabled paid overflow, and reviewed
model privacy and region. Task content must be explicitly `public` or
`synthetic`; unclassified content fails closed. It cannot
read or edit repositories, run shell commands, participate in automatic routing
or fallback, or use another OpenCode provider account. Standalone execution keeps
its cwd and process group in the declared host or Distrobox environment. Live
inference stays blocked when entitlement, overflow, model, version, or privacy
requirements are unverified. See [OpenCode Go planning](documentation/OPENCODE.md)
for the operator checks, exact source-checkout commands, synthetic smoke, and
rollback.

For an interrupted orchestration session, explicit resume provider choices apply
before selecting a new orchestrator:

```bash
howlplane orchestrate resume --repo /path/to/project \
  --orchestrator claude_code --codex UNAVAILABLE --claude-code AUTO
```

`UNAVAILABLE` excludes a provider and `RESERVED` holds it out. Explicit `AUTO`
refreshes that provider's installed CLI, cached readiness and workspace trust
without invoking it. Fresh negative readiness and session capability, capacity,
model and timeout exclusions remain binding. A Claude five-hour CLI limit with a
valid timezone and clock records its UTC reset time. A repeated stop within the displayed reset minute waits until the next minute. Once that time has passed,
explicit `--claude-code AUTO` can release the matching session capacity and model
exclusions, including narrowly identified historical misclassifications. Omitted provider options preserve
the recorded availability. An unavailable explicitly selected orchestrator fails
actionably before dispatch; `--orchestrator AUTO` returns selection to routing
while retaining the selected lead until an actual takeover. A recorded rejection
still prevents shopping for another acceptance verdict.
Verification renews the coordinator lease before running commands and during
long checks. A superseded or unwritable lease prevents verification from starting.

Changed verification commands on resume run before review or acceptance. A
repository change during that verification requires fresh validation and review.
AGY's explicit print-timeout diagnostic is treated as incomplete work even
when its process exits zero. Partial changes must pass the existing timeout
candidate verification or failover path before they can advance.

### Factory: the everyday engineering command

From any ordinary Git repository, start a safe persistent engineering Factory
without supplying a state directory, worktree, PID, or service name:

```bash
cd /path/to/project
howlplane start
howlplane status
howlplane logs --follow
howlplane stop
```

`howlplane start|status|logs|stop` are the everyday front door and delegate to
`howlplane factory start|status|logs|stop`, which remain available unchanged for
scripts and experts. `howlplane start "goal"` records an optional durable
objective. After `howlplane stop`, `howlplane start` continues; it does not
silently restart work that stopped on a failure, it asks you to look first and
then use `howlplane start --retry`.

`status` is concise by default and shows health, current work, and the
next action. Add `--verbose` for supervisor IDs, ticks and history counts, and
`--json` for the stable contract (its `operator` object carries the state,
severity, `reason_code` and next action).

When `factory status` shows `OWNER REQUIRED` it prints the exact command to run.
For a repository proposal awaiting authority that is
`howlplane approve PROPOSAL_ID` (or `reject`, with an optional `--reason`). The id
alone is enough: HowlPlane finds the task, work item or proposal it names in the
current repository's campaign, refuses to guess when an id is ambiguous, and
uses the same decision path as before. `--work-item`, `--proposal` and
`--state-dir` remain as manual overrides. Approving records the decision and its evidence and marks
the proposal `accepted`; it does not create a repository by itself. An accepted
proposal is consumed only by `howlplane factory bootstrap --proposal PROPOSAL_ID
--state-dir DIR`, which refuses a contract changed after approval, creates a local
scaffold only (no remote, no credentials), and registers the capability as
verified only after the scaffold's own test passes.

On its first interactive start, Factory asks for an explicit authority choice.
The safe default uses the existing `strict` authority profile. In automation,
pass `--authority safe` or an approved `--authority-profile`; Factory never
infers expanded authority. It derives a stable campaign identity from the
canonical repository root and remote identity, stores durable state below the
XDG state home, and creates a separate managed worktree below the XDG data
home. A dirty user checkout is left untouched.

`factory start` is the background normal workflow. `factory run` remains the
foreground advanced/debug command, and explicit `--state-dir` and
`--target-repo` overrides remain available. `factory run-once` also uses the
zero-config resolver when those overrides are omitted.

`howlplane factory status --publish` writes a redacted snapshot to
`factory/status/remote-snapshot.json` in the current checkout. It reads the
existing supervisor and does not start a campaign. Remote operators read that
file from Git. See `factory/REMOTE_OBSERVATION.md`. The 2026-09-29 follow-on
sequence is `documentation/journals/2026-09-29_team_howlplane_backlog.md`
(improvements rows 70 through 74).

### Advanced persistent Linux user service

Generated user units include both the checkout's `src` directory and checkout
root in `PYTHONPATH`. A source checkout does not require an editable package
installation for module discovery. Runtime dependencies must still be installed
in the selected Python environment; rendering a unit does not start a service.

Default `factory status` and the everyday status surface do not initialize state
directories or records, quarantine corrupt artifacts, or persist derived process
states. Unreadable artifacts remain unchanged and are reported diagnostically.
Missing or malformed state has no inferred creation timestamp. Explicit
`--publish` and `--arm-periodic` retain their documented snapshot/marker writes.

`factory status` reports the persisted supervisor state without treating an
active dispatch as a process restart. Startup still reconciles interrupted work.

Factory worker deadlines can hand off to another eligible provider through the
existing bounded retry loop. This requires the failed attempt's baseline to be
restored and does not mark the timed-out provider globally exhausted.

An unsuccessful remediation worker produces durable failure and partial-patch
evidence. Plane preserves the cumulative task patch, restores the original
pre-task baseline (including undoing earlier remediation cycles), and returns the failure to the
existing retry policy; it does not report that remediation as complete.

Factory backlog ingestion retains each item's detailed problem statement and
acceptance criteria. Repeated discovery fills missing legacy context while
preserving active tasks, existing descriptions, and lifecycle dispositions.

Install the existing supervisor as a user service using a stable controller
checkout, a separate target worktree, and one persistent state directory:

```bash
python3 scripts/install_factory_service.py --state-dir /absolute/factory-state \
  --target-repo /absolute/target-worktree --python /absolute/venv/bin/python3
systemctl --user daemon-reload
systemctl --user enable --now howlplane-factory
systemctl --user status howlplane-factory
journalctl --user -u howlplane-factory -n 50
howlplane factory status --state-dir /absolute/factory-state --json
systemctl --user restart howlplane-factory
systemctl --user stop howlplane-factory
```

The selected Python environment must have HowlPlane's dependencies installed
and run on the service host. From a container, validate it on the host first.
Use `--worker-path` to supply a stable PATH containing installed worker CLIs.
The installer refuses to overwrite a customized unit. It never binds or renews
authority; existing campaign envelopes retain their original expiry.

SIGTERM wakes an idle supervisor immediately, or lets the current dispatch
settle before saving stopped state and releasing its lock. Systemd allows five
minutes for this, then terminates remaining workers; interrupted work is
reconciled on restart. Starting the service explicitly resumes stopped state
under the same supervisor lock. Unexpected failures restart after 30 seconds,
with a startup rate limit. Output goes to the host's bounded journal with a
per-service log rate limit. `last_successful_tick_at` records completed loop
ticks, including idle ticks, and does not imply shipped engineering work.
Use `systemctl --user stop` for a durable service stop. Starting at boot without
an interactive login additionally depends on the host's user-lingering policy.

***

## Everyday Workflow

HowlPlane's canonical direct command is `howlplane`. The future `howl` ecosystem
command is owned by the separate `howlcipher/howl` repository and is not shipped
by this repository. Run the direct command from inside any project repository on
your machine:

```bash
# Stand inside any repository and prepare a governed task run (plan & dry-run):
cd /path/to/project
howlplane work "fix the highest-value open bug"

# Genuinely execute the complete closed-loop AI engineering lifecycle:
howlplane work "fix the highest-value open bug" --execute

# Force a specific implementation agent (e.g. claude_code, codex, gemini_cli, agy, devin_cli):
howlplane work "refactor database adapter" --agent codex --execute

# Inspect active project context, verification suites, and task runs:
howlplane status

# Deterministically route a task and select reviewer roles without mutating code
# (--probe checks provider readiness first, read only):
howlplane route "patch authentication vulnerability" --probe

# Run system and toolchain preflight diagnostics:
howlplane doctor

# Execute deterministic verification suites on the active repository:
howlplane verify
```

### Interactive terminal (`howlplane tui`)

`howlplane tui` is a lightweight interactive terminal for one objective at a
time. Type an objective and it shows the configured AI resources, their
readiness and the route HowlPlane would take; `/agent ID` (or `/agent auto`)
chooses a provider within the eligible set, `/run` asks for a typed `y` before
anything runs, `/cancel` (or Ctrl-C) stops a run, and `/quit` (or Ctrl-D) leaves.

* **Keys.** The input line edits like a shell: Left, Right, Home, End,
  Backspace and Delete, plus Ctrl-A, E, K, U and W. Up and Down recall earlier
  lines of the session, which are kept in memory only. PageUp and PageDown
  scroll a screen taller than the terminal, and Ctrl-L redraws it.
* **Paste.** You can paste an objective, but a pasted `y` never confirms a run:
  the confirmation must be typed. A paste never presses Enter by itself.
* **Colour.** Failures are red; a selected route and a run that exited 0 are
  green; a blocked route and any other outcome are yellow; notices are cyan.
  The words carry the meaning either way. The global
  `--color auto|always|never` (or `HOWLPLANE_COLOR`) is passed to the runtime;
  `auto` colours only a terminal, with `NO_COLOR` unset and `TERM` not `dumb`.
* **Preview.** The inventory and the route are probed at the same time, so a
  preview takes about one probe. Typing a new objective while one is pending
  starts a new preview at once; the old reply is ignored when it arrives.

* The whole TUI is HowlFrame (`integrations/howlframe/tui/tui_app.howl`,
  ADR 0010), and so is its build: `scripts/build_tui_app.sh` is only
  `howlframe build` plus the HowlFrame program `scripts/tui_provenance.howl`,
  which records the artifact's hashes and packages it. The HowlFrame runtime owns the terminal, timers and the `howlplane`
  child processes, and each event's handler runs with no capability grant and
  a fresh budget. The launcher only grants seven exact `howlplane` command
  shapes (with your environment), the run's `.task_runs` directory (read) and
  the session log directory (write). The repository path must not contain
  whitespace or commas.
* Preview is read only and probes readiness, so a provider whose executable is
  gone is shown as excluded instead of selected. A run is exactly
  `howlplane work OBJECTIVE --execute --json` with your environment, so it keeps
  every authority, review and verification gate.
* Errors say what failed, why, whether a retry is safe and what to do next.
  Verification shown after a run is what HowlPlane reported; evidence stays in
  the evidence ledger.
* Session events are `howlplane.tui_event/v1` lines in
  `$XDG_STATE_HOME/howlplane/tui/logs/tui_events.jsonl` (owner-only files).
* Limits live in the `[tui]` table of `~/.config/howlplane/config.toml`
  (`max_instructions` and `max_memory_bytes` per event, `max_step_bytes` for the
  carried state, `max_objective_chars`, `progress_poll_seconds`,
  `cancel_grace_seconds`; `step_deadline_seconds` is accepted but no longer
  used); all are finite and validated.
* It needs a `howlframe` runtime whose `terminal_app` marks pasted lines and
  draws styles (HowlFrame `main` from `e64256e` on, so a release after v0.3.0;
  `HOWLFRAME_BIN` or `PATH`). The launcher reads the runtime's interop
  descriptor and refuses an older one, saying what to install, before anything
  starts. Without a TTY it falls back to line mode, so it can also be scripted.
  Dashboards and multiple sessions remain HowlBoard's.

#### Running it on HowlFrame alone

`howlplane tui` is a thin launcher: it works out paths and the grant profile,
then replaces itself with `howlframe run`. To skip it, print that command once
and run it yourself:

```bash
# in the repository: save the command as a private script, then run that
{ echo '#!/bin/sh'; printf 'exec '; howlplane tui --print-command; } > ~/.local/bin/howlplane-tui
chmod 700 ~/.local/bin/howlplane-tui
```

The line is the whole authority the TUI has, so it can be read before it runs:

| Grant | Why |
| --- | --- |
| `process:exec_inherit_env=<entry>` | the `howlplane` entry script gets your environment, so providers are found and can authenticate |
| seven `process:exec=<entry> ...` | exactly `providers`, `route --probe` (with and without `--agent`), `work --execute` (with and without `--agent`) and `cancel`; free text only after `--` |
| `filesystem:read=<repo>/.task_runs` | the run's progress stream |
| `filesystem:write=<state>/logs` | the session log |

`<entry>` is a private script the command prepares under
`$XDG_STATE_HOME/howlplane/tui/bin`. Each run starts its own session. Print the
command again after moving the repository, the Python environment or the
`howlframe` binary, or after changing `[tui]` limits.

Direct vendor commands (`claude`, `codex`, `agy`) remain available as escape hatches when full multi-agent orchestration is not desired; `howlplane work` remains the governed default.

`howlplane work --implementation-timeout SECONDS` sets the implementation time
limit for that one run. It is a whole number of seconds from 1 to 1800 (the
orchestration execution budget maximum); the default is 600 when the flag is
omitted. A value outside that range, zero, a negative number or a non-integer is
refused with exit code 1 and a usage error (`USAGE_ERROR` under `--json`) before
any repository, provider or run directory is touched; it is never clamped. The
remediation limit is derived from it and keeps its existing ceilings (three times
the limit, and the bounded-run ceiling), so a long implementation limit cannot
produce an unbounded remediation limit. The limit applies to the `work`
invocation that set it. It is recorded in the run directory as
`execution_limits.json` and printed as `implementation_timeout_seconds` by
`work --json` (including `--dry-run`) and by `resume --json`, for diagnosis only:
a resume does not re-run implementation and rebuilds its own configuration.

`howlplane work --task-class VALUE` accepts only a known task class (`automation`,
`bug_fix`, `docs`, `feature`, `infrastructure`, `other`, `refactor`,
`security_patch`, `test_improvement`). Anything else exits 1 with a usage error
that names the bad value and lists the allowed ones (`USAGE_ERROR` under
`--json`), before any repository or run directory is touched.

`howlplane resume ID --json` builds `work_result.reviews`, `verification`,
`duration_seconds`, `review_cycles` and `provider_execution` from the run
directory's own records. A value the records do not hold is `null`, never `0.0`
or an empty list: `verification.status` is `none` for a missing
`verification_result.json` and `unreadable` (with a `reason`) for a corrupt one;
a reviewer whose findings file is missing, empty or corrupt has
`finding_count: null` and verdict `findings_unrecorded` (or `findings`); and
`duration_seconds` is the run's duration only when implementation, review and
verification durations were all recorded.

### CLI Ownership and Migration

| Command | Owner | Status |
| --- | --- | --- |
| `howl` | `howlcipher/howl` | Future ecosystem umbrella command. Not provided by HowlPlane. |
| `howlplane` | `howlcipher/howlplane` | Canonical direct HowlPlane command. |
| `ai` | `howlcipher/howlplane` | Deprecated compatibility command. It writes a migration notice to stderr and then runs the same implementation. |

Migrate direct invocations from `ai ...` to `howlplane ...`. The legacy command
remains available during the transition so existing scripts keep their arguments,
exit codes, and stdout. Its notice is written to stderr so JSON and other
machine-readable stdout remain intact.

The Go project integration command is also available directly:

```bash
howlplane project validate /path/to/project
```

For the reusable Go command API and the future umbrella integration contract,
see [CLI composition](documentation/CLI_COMPOSITION.md).

---

## Closed-Loop Operating Model

HowlPlane mechanically enforces every stage of the engineering lifecycle. An agent claiming "Done." has no authority to move a task to `complete`; `complete` must be earned through clean git deltas, independent review falsification, remediation, deterministic verification, and human authority authorization:

```text
Human Objective / Backlog Item
              ↓
  Stage 1: Discovery & Context Audit (discovered)
  ├── Project stack discovery (.ai-project.toml, project_manifest.yaml, stack markers)
  └── HowlFrame capability-bounded shadow context audit (read-only dogfooding)
              ↓
  Stage 2: Deterministic Planning & Routing (planned)
  ├── Agent Selection (Claude Code, Codex, Gemini CLI, Devin CLI, Antigravity)
  └── Specialized Reviewer Selection
              ↓
  Stage 3: Repository Baseline Isolation
  └── Captures commit SHA, modified files, and untracked files prior to agent launch
              ↓
  Stage 4: Implementation Agent Launch (implementing)
  └── Subprocess execution with live stdio streaming and timeout enforcement
              ↓
  Stage 5: Task-Attributable Delta Capture
  └── Isolates newly created/modified diffs from pre-existing repository dirt
              ↓
  Stage 6: Independent Adversarial Reviews (reviewing)
  ├── Specialized Reviewer Roles (Correctness, Regression, Security, Test Falsifier, etc.)
  ├── Strict structured findings parsing (YAML/JSON with fail-closed malformed handling)
  └── Review Reconciliation Engine (confirmed, likely, disputed, requires_human)
              ↓
  Stage 7: Autonomous Remediation & Re-Review Loop (remediating ↔ reviewing)
  ├── Targeted re-review dispatching only to reviewers with open findings
  └── Configurable remediation cycle limits
              ↓
  Stage 8: Deterministic Verification (verifying)
  └── Executes test suites, linters, and repository hygiene gates (slopslint)
              ↓
  Stage 9: Human Authority Boundary Gate (awaiting_human)
  └── Enforces explicit operator authorization for high-risk actions
              ↓
  Stage 10: Complete Evidence Ledger & Run Finalization (complete / awaiting_human / failed)
  └── Writes structured artifacts to .task_runs/<task_id>/ and durable ledger
```

---

## Core Capabilities

1. **Deterministic Task Routing (`src/control_plane/router.py`)**: Capability-based matching without remote LLM calls. Routes tasks by risk tier, reasoning requirements, and agent capability profiles.
2. **Specialized Independent Reviewers (`src/control_plane/reviewers.py`)**: Generates targeted falsification briefs designed to uncover subtle regressions, contract mismatches, security boundaries, and test coverage gaps rather than cheerleading code.
3. **Review Reconciliation Engine (`src/control_plane/reconciler.py`)**: Synthesizes multi-reviewer findings into structured categories (`confirmed`, `likely`, `disputed`, `requires_human`). Blocker and high-severity findings require explicit non-empty resolution reasons before dismissal.
4. **Deterministic Verification Suites (`src/control_plane/verification.py`)**: Executes build, test, lint, and repository hygiene gates (`slopslint`) through deterministic subprocess execution.
5. **Durable Evidence Ledger (`logs/control_plane/evidence_ledger.jsonl`)**: Append-only structured record of task lifecycles, review findings, and verification outcomes with automated credential and token redaction. At 64 MiB the active file rotates into a gzip archive beside it (`evidence_ledger.jsonl.<UTC timestamp>.gz`); every read includes the archives, so no history is dropped.
6. **Human Authority Boundaries (`src/control_plane/human_boundary.py`)**: Enforces explicit human authorization on consequential actions (production deployments, infrastructure modifications, database drops, package releases, and repository hygiene policy weakenings).
7. **Reasoning Strategy Dogfooding (`src/control_plane/reasoning/`)**: Records bounded and redacted execution trajectories, immutable pre-registered baseline and candidate definitions, versioned strategy identities, deterministic comparisons, and evidence-linked observations. One shared coordinator supports every experiment type with durable definition, baseline, candidate, and evaluation checkpoints; a fresh process can resume the exact incomplete phase without duplicating trajectories or accounting. Strategy experiments remain orthogonal to authority and never store hidden chain-of-thought or change model weights.
8. **Configurable AI Resource Pool (`ProviderPoolManager`)**: Separates registered adapters, operator-enabled resources, non-generative readiness, role and capability eligibility, durable capacity, economic policy, deterministic cognitive recommendation, and final selection. Provider, interface, resource, and observed model identities remain distinct; unobserved model IDs stay null. Governed implementation and independent review consume the same pool, and schema-versioned trajectories preserve the full selection decision without hidden reasoning.

Milestone #60B used this machinery for a bounded evidence campaign and
accepted six new trajectories, bringing the current schema live set to eight.
Its context and routing comparisons remained `INCONCLUSIVE`, while its review
topology candidate was `FALSIFIED` for one fixture only. Every comparison still
had one sample per arm, cloud primary and successful repair evidence remained
sparse, and provider composition plus decomposition were unobserved. The
resulting decision was `COLLECT_MORE_TRAJECTORY_EVIDENCE`.

Milestone #60C completed six preregistered comparisons and accepted fourteen
new live trajectories. It added two samples per #60B context arm, a held
constant Claude versus Codex task, and a real bounded but unsuccessful repair.
Provider composition and task decomposition were executed as raw trajectories
but did not satisfy the milestone's meaningful-coverage criteria: the
composition task was trivial exact fact extraction whose provider events label
both invocations as `role=review`, and the decomposition task manufactured two
subtasks for a simple two-fact extraction. Both are preserved as live executed
attempts with coverage classified `NOT_OBSERVED`. A second empty-review-artifact
topology fixture was also collected. All six experiment evaluations remain
`INCONCLUSIVE`; cloud model and all cost fields remain `NOT_OBSERVED`. No
learned routing or strategy promotion occurred.

Milestone #60D then exercised the same immutable evidence system against real
historical engineering defects. Milestone #61 now extends the existing shared
provider pool into a configurable resource registry with separate operator
permission, readiness, capability, capacity, economic policy, deterministic
recommendation, and authority stages. The work remains on its feature branch
until the generic registry, CLI visibility, trajectory integration, local-only
proof, compatibility, and complete verification are merged.

The implementation extends the production Python `ProviderPoolManager` and its
existing registry, backend, review, marathon, and trajectory consumers. The
deterministic `TaskRouter` remains an advisory recommendation layer over an
already eligible candidate set; it does not grant provider permission, egress,
spend, capability, or execution authority.

Provider failure classification uses dominant structural evidence. Launch
outcomes and local harness budgets remain authoritative, while exact terminal
provider errors distinguish authentication and capacity exhaustion from tool
permission denials recorded earlier in a session. Ordinary transcript prose
cannot override a current structured denial merely by quoting a session or
quota warning.

---

## Operating Modes & Egress Governance

HowlPlane provides mechanically enforced runtime egress governance configured via `config/settings.yaml`:

- **`local_only` (Default):** Outbound network egress is blocked at the application runtime level. Hosted LLM provider dispatches are rejected in preflight, LangSmith telemetry is hard-disabled, and remote document sync operations are blocked. Local Ollama backends and local vector search operate fully offline.
- **`connected`:** Enables configured hosted providers (Anthropic, Google AI, OpenAI) and optional telemetry when explicitly authorized by the operator.

*Note:* Application-level runtime egress governance complements but is distinct from OS-level kernel network namespace sandboxing. For complete egress mappings, see the [Data Flows & Network Egress Reference](documentation/data_flows.md).

---

## Cross-Repository Operation

HowlPlane is designed to operate seamlessly across any codebase on your machine (Go, Python, TypeScript, Rust, C++, etc.). The control plane provides orchestration rules, reviewer roles, and verification schemas, while the target repository provides local truth: manifest configurations, local skills, and test/build commands.

### Talking to other Howl components

HowlPlane runs the other components as processes and reads their JSON, under the
[Howl interop contract](https://github.com/howlcipher/howl/blob/main/docs/INTEROP.md).
`howlplane interop --json` lists every command and flag, the exit codes, and every
command HowlPlane runs elsewhere (HowlChangeOps `evaluate|approve|execute --json`,
HowlFrame `run`/`build`, HowlInstinct `decide --json`, HowlDream, HowlCreate,
HowlWriter, and HowlProject `roadmap`); `howl doctor` checks those against the installed versions. Each
component is found through `HOWL<NAME>_BIN`, then `PATH`, then the Howl-managed
release, then `~/.local/bin`.

| Exit | Meaning |
| --- | --- |
| 0 | ok |
| 1 | error, including a usage or input error (`howlplane.error/v1` on stderr with `--json`) |
| 2 | awaiting a human decision (approval, handoff, confirmation); nothing else uses 2 |
| 3 | blocked by a boundary, readiness or verification gate |
| 4 | `write`: an owner-only decision HowlPlane will not relay |

### Driving HowlPlane from an agent

`howlplane work --execute --json` prints one `howlplane.work_result/v1` document
on stdout; progress goes to stderr. An agent reads `final_state` and runs
`next_action.command` (then `next_action.then`), or reads `next_action.detail`
when there is no command:

| `final_state` | `next_action` |
| --- | --- |
| `complete` | none: review the change and commit it |
| `awaiting_human` | `howlplane approve <id>`, then `howlplane resume <id>`; alternative `howlplane reject <id>`. Read `decision_packet` first |
| `failed` | none: the evidence is in `run_dir` |
| `prepared` | dry run only: rerun with `--execute` |

The document also carries `changes`, each reviewer's verdict in `reviews`,
`verification` with every step, `follow_ups` and `error`. A follow-up is a
finding recorded instead of fixed in this task, with its `reason`: a LOW
finding left at the remediation limit, or a finding the reviewer placed outside
the task's acceptance criteria (its `criterion` is then `none`). `howlplane resume --json` prints the same
document under `work_result`, alongside its existing output. Additive changes
keep `v1`; removing or renaming a key needs `v2`.

#### Working on HowlPlane itself

When `work`, `resume`, `orchestrate` or `verify` runs against the repository that
contains the imported `howlplane` package, HowlPlane re-executes itself from a
pinned copy of that repository's last commit, so edits made during the run cannot
change the tool that is running. Pins are detached Git worktrees under
`$XDG_DATA_HOME/howlplane/tool/` (`~/.local/share/howlplane/tool/` when unset);
at most 3 are kept, and the one in use is never removed. Stderr names the commit
sha it runs from. Uncommitted changes under `src/howlplane` are not used: a second
stderr line warns about them and says how many files are affected. The child runs
with `HOWLPLANE_PINNED_TOOL` set, which marks an already pinned run (any value,
including empty, stops further re-execution). If the pin cannot be prepared the
command exits 1 and never falls back to the working tree. Every other command or
repository runs as before.

---

## Native Creative Pipeline (HowlDream -> HowlWriter -> HowlCreate)

```bash
export HOWL_FORBID_LOCAL_INFERENCE=1
howlplane doctor --creative --command-config remote.json          # PASS / WARN / FAIL preflight
howlplane creative run --run-dir runs/c1 --objective "..." \
  --copy-spec copy-spec.json --command-config remote.json --sandbox /tmp/c1-site
howlplane creative resume --run-dir runs/c1                        # continue from the failed stage
```

Plane runs each component through its own CLI (`howldream`, `howlwriter` and `howlcreate`
on PATH, each in the environment that installed it) and passes only each component's
own contracts: a `howl.candidate/v1`, then a `howlwriter.copy_package/v1`, then a
`howl.development_result/v1`, then a sandbox manifest. Nothing in between is
handwritten. Every stage persists to the run directory.
`contribution-audit.json` traces the chain Dream ID → Writer proposal ID → Create
development ID → materialized artifacts. It credits each component only with
what that component's provenance records. The Dream source can be an export, a
run, externally authored ideas (clustered, never credited as generated), or a
remote Dream exploration.

---

## Writing with HowlWriter (`howlplane write`)

```bash
howlplane write run --run-dir runs/w1 --prompt "A short note on backups" --provider local
howlplane write run --run-dir runs/w2 --project lab02 --prompt "Discuss the results" --provider codex
howlplane write run --run-dir runs/w3 --input draft.md --provider local --voice plain   # humanize
howlplane write resume --run-dir runs/w2                          # after the owner acts
howlplane write status --run-dir runs/w2 --json
```

Plane hands the prompt to the `howlwriter` CLI on PATH and records each stage
(preflight, write, check, audit) in the run directory. The operation follows the
inputs (`--project` drafts that project, `--input` humanizes a file, otherwise
compose) unless `--operation` names one. `--provider` is required and is the only
model choice HowlWriter sees; a local model comes from `--local-model` or
`HOWLWRITER_LOCAL_MODEL` and is recorded either way.

The exit code is HowlWriter's: 0 ready, 3 saved but not ready (a project draft's
validation did not pass, or a composed draft cites a work or names an exact
identifier that nothing given to the model supports), 4 waiting for a decision only the owner makes, 2 a
missing choice or a remote model the project is not authorized for. Plane never
makes those decisions for the owner. Inside a Claude Code session `--provider
claude` needs `--allow-nested`, because it would start a second session on the
same account. See `documentation/adr/0008_howlwriter_write_pipeline.md`.

---

## HowlFrame Architectural Relationship & Dogfooding Position

HowlPlane serves as a **primary real-world dogfooding consumer** of the [HowlFrame](https://github.com/howlcipher/howlframe) toolchain:

```text
HowlPlane (AI Engineering Control Plane)
      |
      +-- normal deterministic tooling (Go, Python, Make, Git)
      |
      +-- AI coding agents (Claude Code, Codex, Gemini CLI, Devin CLI, Antigravity)
      |
      +-- HowlFrame bounded execution runtime (future constrained / policy execution paths)
```

- **What HowlFrame is:** An AI-native programming language and capability-bounded execution runtime.
- **Why HowlPlane dogfoods HowlFrame:** Smaller applications prove individual language features; HowlChangeOps proves governed consequential change execution; HowlPlane provides high-frequency real AI engineering workloads that pressure generated structured programs, capability boundaries, malformed AI output, instruction budgets, partial failures, result normalization, and structured evidence.
- **Independence:** HowlPlane remains completely usable without HowlFrame. HowlFrame is an optional runtime dependency for selected bounded tasks.

---

## Knowledge & Skills Layer Subsystem

The repository's shared context layer operates as an integrated subsystem within HowlPlane:

- **`AGENTS.md`**: Canonical global engineering context and grounding protocol loaded natively across agents.
- **Rules (`.agents/rules/`)**: Anti-manipulation, prompt sanitization, and safety constraints.
- **Skills (`.agents/skills/`)**: 40 domain skills covering software engineering, quality assurance, defensive security, database management, and systems logic.
- **Prompts (`.agents/prompts/`)**: Canonical multi-agent prompt library (`work_next_item`, `route_task`, `review_change`, `reconcile_reviews`, `verify_change`, `ship_check`). In a repository with a `.howlproject` marker, `work_next_item` starts from the HowlProject roadmap.
- **Grounding Profile (`USER_PROFILE.md`)**: Local user profile grounding personal context and career materials.

---

## Global Installation & Setup

HowlPlane's Python engine requires **Python 3.11 or newer** (tested on 3.11 to 3.14); pip refuses older interpreters at install time.

### Option 0: Howl Ecosystem Installer (Recommended)
`howl install` downloads and verifies the `howlplane` CLI (a checksummed release binary, from [GitHub Releases](https://github.com/howlcipher/howlplane/releases)) and the Python control-plane engine (a checksummed wheel from the same release, installed into an isolated venv Howl manages) together, as one dependency-ordered ecosystem install -- no local Go toolchain, source checkout, or `pip install -e` required. Everything except `project`-family subcommands is transparently delegated from the `howlplane` binary to the managed engine; see `internal/enginepath` for the resolution order.

### Option 1: Standalone Binary Installer
1. Download the latest `ai_installer` executable (Linux, macOS, Windows, `.deb`, `.rpm`) from the **[GitHub Releases](https://github.com/howlcipher/howlplane/releases)** page.
2. Run the executable in your terminal:
   ```bash
   ./ai_installer
   ```
   The interactive installer links global rules to Gemini CLI / Antigravity, Claude Code, Codex, and Devin CLI, and sets up your environment.

### Option 2: Script-Based Setup
```bash
# Linux or macOS:
chmod +x scripts/install_global.sh
./scripts/install_global.sh

# Windows (PowerShell):
.\scripts\install_global.ps1
```

On Linux and macOS, the script creates a stable `~/.howlplane` link and routes global skills, rules, and imports through it. If the repository moves or its mount path changes, run the script again. Global installs load `AGENTS.global.md`, which is generated from the marked part of `AGENTS.md`.

### Option 3: Developer / Source Install
```bash
go build -o build/howlplane ./cmd/howlplane
pip install -e ".[dev]"
```
This is the source-build path (Howl's `--profile developer` uses it too); the built `howlplane` binary reports its own version with `howlplane --version`.

### Test Impact Assessment evidence

Installed wheels include the Test Impact Assessment schema, so
`howlplane tia record` and `howlplane tia check` work outside a source checkout.
Recording requires a complete, schema-valid and internally consistent JSON
assessment. Invalid assessments are rejected before an evidence entry is
written. Checking a code-changing task requires valid recorded evidence for
that task. Use `--ledger-file` on both commands to select the same separate
evidence ledger. Newly created ledger files have owner-only permissions on
POSIX systems. See [Test Impact Assessment in the testing guide](documentation/TESTING.md)
for the required assessment and verification workflow.

### Configuration & Discovery Precedence
The `howlplane` launcher locates the HowlPlane control plane using the following order:
1. `--control-plane-dir <path>` CLI flag
2. `HOWLPLANE_HOME` or `HOWLPLANE_DIR` environment variable
3. `AI_KNOWLEDGE_LIBRARY` environment variable (deprecated fallback)
4. `~/.config/howlplane/config.toml` (canonical) -> `~/.config/ai-control-plane/config.toml` -> `~/.config/ai/config.toml`
5. Self repository root detection

`--repo PATH` (`-R PATH`) and `--control-plane-dir PATH` (`-C PATH`)
may precede the command or follow a command that lists them in its help.
For Factory commands, both also work between `factory` and its action, or
following the action. For example, these select the same repository:

```bash
howlplane --repo /path/to/repo factory status
howlplane factory --repo /path/to/repo status
howlplane factory status --repo /path/to/repo
```

The last explicit occurrence of each option wins independently. Omitted options
retain existing repository and control plane discovery; an omitted child option
never clears an explicit parent value. Each option requires a path value.

---

## Documentation Index

- [Control Plane Architecture](documentation/CONTROL_PLANE.md)
- [Roadmap Advice (`howlplane roadmap`)](documentation/ROADMAP_ADVICE.md)
- [ADR 0006 — Persistent Factory Supervisor](documentation/adr/0006_persistent_factory_supervisor.md)
- [Configurable AI Resource Pool](documentation/AI_RESOURCE_POOL.md)
- [Semantic Recommendation (HowlInstinct)](documentation/SEMANTIC_RECOMMENDATION.md)
- [User Guide & Operator Reference](documentation/USER_GUIDE.md)
- [Local AI Worker (Ollama) & Bounded Dogfooding](documentation/LOCAL_MODEL.md)
- [Data Flows & Network Egress Reference](documentation/data_flows.md)
- [Coding Standards & Hygiene](documentation/coding_standards.md)
- [Localizations & Languages](documentation/languages/README_en_US.md)
- [Change Log](change_log.md)
- [2026-09-29 remote snapshot follow-ons](documentation/journals/2026-09-29_team_howlplane_backlog.md)
- [TUI-00 interactive terminal feasibility gate](documentation/journals/2026-11-22_tui00_feasibility_gate.md) and [ADR 0009: interactive terminal host](documentation/adr/0009_interactive_terminal_host.md)
- [TUI-01: `howlplane tui`](documentation/journals/2026-11-23_tui01_interactive_terminal.md)
- [ADR 0010: pure HowlFrame TUI](documentation/adr/0010_pure_howlframe_tui.md) (`howlplane tui`)

Validation maintenance separates existing Bandit annotation reasons from rule IDs
and removes obsolete suppressions. It changes no runtime behavior or trust policy.

The generated-application CI suites compile and execute against HowlFrame source
`e8f3349a3526f53435d915413c04cb062af1ce99` (2026-11-27; HowlFrame `main` with persistent-vector VM
lists and re-entrant backends from howlframe#320, and the `--replay` recorder
fix of #321 that the TUI replay tests need). Fast, full and
nightly jobs use that same immutable commit. Before the move, the full suite,
including generated notes/todo acceptance and both packaged HFBC1 artifacts,
passed against it; the previous pins were `e64256e5059df32bef82ef42f9814750f3a06fad` (`terminal_app`
replay, line editing, paste-marked lines, styled views and `--color`, which
`howlplane tui` needs), `dffcb001222d9bedc2d6eb615541450b5f68bcd3` (the versioned runtime
error, exec process bounds, the `process:exec_inherit_env=` grant and
`terminal_app`), `928c00503f1de75e21487d020864076e67323eb4` (VM resource-bound fixes
for bugs #73 to #76) and `41d56cecd9e8f936cf9da35240331ab7da0244cd`. A moving sibling
default branch is still not a runtime compatibility guarantee: an earlier newer
revision failed generated notes/todo acceptance. The source pin records the
tested contract; it does not establish compatibility with newer Frame commits or
identify a published release by version.

### Bind a finite queue to an existing mission

Factory reserves a session ID before dispatch and records it in the queue
ledger. Recovery of these attempts reads that exact session.

`howlplane factory queue QUEUE.json --mission-contract BINDING.json --dry-run --json`
reads a pinned external mission and reports its accepted lineage, cumulative limits,
canonical queue, existing attempts, cycles and pending owner decisions. It grants no
authority and never rewrites these records. Continuous `factory run` refuses external
mission state; use the finite queue to retain existing session ownership and recovery.
See [mission binding](documentation/FACTORY_QUEUE.md#existing-mission-binding) for the
contract and deployment gates. A dry run or a rendered service unit proves neither
completed work nor automatic recovery.

The binding regression suite is `PYTHONPATH=src:. python3 -m pytest tests/test_factory_mission_binding.py tests/test_orchestration_verification_only.py`; the full project and unchanged repository hygiene gates still apply.

The optional `dream-api` extra pins the existing in-process HowlDream boundary. See [the API contract](documentation/HOWLDREAM_API.md) for offline integration evidence and its CLI fallback limits. Invalid stored orchestration state exits1; Frame version probes are declared in interop.

Combined installed Create intake exposed assessment-schema drift. The Python fallback and Frame evaluator now emit the current advisory assessment contract; bytecode and packaged copy are synchronized. No schema validation was relaxed.

The two packaged Frame programs additionally target the published Frame
v0.1.0 runtime: portable assessment source and unchanged audit source are compiled by that release into one HFBC1
artifacts. A dedicated CI job downloads and checksum-verifies the actual release,
executes every candidate-status/authority case without allowing Python fallback,
and verifies filesystem denial and finite instruction limits. The ordinary CI
runtime pin above includes the existing legacy-opcode reader correction and
executes the same artifact. This compatibility claim applies to both packaged assessment and project-context
artifacts, produced by the declared published compiler. Generated applications
retain their separately pinned compiler/runtime requirements. Artifact provenance and exact
rebuild commands are in [FRAME_ARTIFACTS.md](documentation/FRAME_ARTIFACTS.md).

Generated HTTP products declare child grants explicitly under the corrected Frame
runtime: runners permit reads under `static/` and `data/`, and writes only under `data/`.
Static and CRUD handlers explicitly inherit that filesystem subset; only CRUD
handlers receive database authority, and health handlers receive no effect grants.
A real-VM test rejects out-of-scope reads.

Operational integration evidence for the 2026-10-28 mission is tracked in [HOWL_ECOSYSTEM_OPERATIONAL_PROOF.md](HOWL_ECOSYSTEM_OPERATIONAL_PROOF.md). Its status distinguishes execution from verified success.

The explicit inference-free ecosystem test runner is `python scripts/run_operational_proof.py --root /path/to/checkouts --plane /path/to/howlplane --output /outside/checkouts/receipt.json`. Use repeatable `--group` to select existing component suites; `--check RECEIPT` checks recorded status and source freshness, not independent authenticity or approval. Receipts must be outside measured repositories. The operational-proof report records actual live workflow failures and the remaining warning-free completion gate.

### HowlLoop improvement intake

Install HowlLoop in the Plane environment and run
`howlplane factory improvement candidate.json --store EVENTS --state-dir FACTORY`.
Plane checks retained evidence and parks new work for owner review. Reintake keeps the
existing work item and its decision. Set `HOWLLOOP_STORE` to collect bounded status and
elapsed-time observations from finite Factory queue tasks.

For `howlplane orchestrate`, the same setting records separate monotonic wall
times for the provider call and the configured verification command. A finite
queue dispatch shares its run and task identifiers with those stage observations.
An orchestration session started directly correlates its stages by session ID.
Provider success describes the execution result. Verification reports its own
pass, failure, timeout, interruption, or unavailable outcome. The records carry UUIDs and
structured outcomes. Prompts, command lines, and subprocess output stay in
their existing workflow boundaries. CPU, memory, and token usage remain unknown
at these call sites.

### Linked approval recovery

For an awaiting-human task with a HowlChangeOps decision, approval requires an
affirmative terminal confirmation or an explicit owner-attested
`--owner-confirmed` flag, a writable audit ledger, and a successful native approval response. The
confirmation guarantee is `cooperative_confirmation_only`. A failed, unavailable,
interrupted or unconfirmed relay leaves a pending decision with a diagnostic
and returns a failure status. The generated decision packet digest and native decision linkage are bound to
durable task state. A missing or changed packet blocks approval. A definitive refusal or unavailable relay can be rejected. An interrupted or
indeterminate external operation, including an inaccessible native approval
artifact, requires owner reconciliation before approval or rejection can proceed.
The reconciliation requirement survives retries and process restarts. A partially
recorded rejection continues to deny approval and retries repair the terminal
task state and synchronize its audit entry. Resume still requires the existing
execution and verification gates.
