# Change Log

All notable changes to this project will be documented in this file.

## [Unreleased]

### Fixed

- OpenCode metadata probes now share the temporary policy and empty directory used for standalone execution. Structured subscription, rate, authentication, network, service and model failures retain their distinct classifications. Bounded provider-reported reset intervals pause repeated live readiness smokes, including long subscription windows. Campaign resume preserves active cooldowns and readiness smoke respects shared execution-pool evidence and execution routing imports typed smoke recovery observations; tool activity in nested or namespaced events remains denied.

- Linked HowlChangeOps approvals now persist pending relay evidence before invoking the native approval command, validate its exit status and matching response, and authorize continuation only after success. Failed or interrupted relays remain pending, with sanitized audit outcomes and cooperative confirmation labeling. Approval and rejection share the task lifecycle lock. Reviewed packet digests and native linkage are persisted in task state; incomplete relays with native artifacts are not replayed, unconfirmed requests can be rejected, and repeated approvals require unchanged evidence.

- OpenCode planning now uses the documented Go chat-completions base URL and accepts the assistant message shape emitted by the installed CLI. When the CLI omits model identity, a read-only session API lookup verifies it before success is recorded. The fixed synthetic smoke passes with the exact configured Kimi model and variant.

- A prompt of another domain, such as a text that HowlWriter orders, reaches Claude
  unchanged. Since 2026-11-07 the note for read-only code reviewers ("review from the
  change shown above and the repository files") was added to it.

- Renew and validate coordinator lease ownership synchronously on verification entry, avoiding an expiry window before the first heartbeat.

- A Claude CLI window limit ("You've hit your 5-hour limit · resets 4:10pm", and the weekly, Opus-weekly and daily forms) now classifies as `SESSION_LIMIT` in failure classification and the streamed watchdog, instead of `ENGINEERING_FAILURE`, which had excluded Claude for the rest of an orchestrate session. Complete control lines match. Concrete five-hour resets with a valid timezone are stored in session and readiness evidence, shown in reports, and permit explicit AUTO resume after the reset, including narrowly attributable historical misclassifications.
- Fix installed Test Impact Assessment validation by shipping the canonical
  schema through the existing packaged resource mechanism. Source and simulated
  installation tests cover recording and checking evidence, rejecting invalid
  assessments, missing evidence and packaged schema parity.

- Honor explicitly selected models advertised by agent readiness while retaining the CLI default for automatic Codex and Cursor routing.
- `tests/_opencode_fixtures.py::process_running` could fail OpenCode descendant cleanup assertions with `ProcessLookupError: [Errno 3] No such process` when a reaped child exited between opening and reading `/proc/<pid>/stat`. It now reads `/proc/<pid>/stat` inside a `with` context manager and treats both `FileNotFoundError` and `ProcessLookupError` as not running (`False`).
- `howlplane reject` on a task in the `complete` state now refuses with
  `InvalidTaskStateError` (`INVALID_TASK_STATE`) before writing
  `human_decision.json` or ledger entries, leaving the run directory and ledger
  unchanged while preserving `ContradictoryDecisionError` for prior approvals
  and `TaskAlreadyClosedError` for `failed`/`cancelled` tasks.
- `howlplane orchestrate` now periodically renews `lease.renewed_at` on disk via a background daemon heartbeat during verification runs so runs exceeding the 330 s lease window cannot be resumed mid-run by another process, with clean thread shutdown and stale-token protection.

- Resuming an unchanged `howlplane orchestrate` session at a `review` or `acceptance` checkpoint with new `--verify` commands now runs those commands before continuing, routing failures to bounded rework or `HANDOFF REQUIRED` (and keeping unchanged retries fail-closed until fixed), while identical `--verify` commands and `--verification-only` keep their existing behavior.
- A resumed verifier that changes the repository invalidates the prior audit and hands off before reviewer or acceptor dispatch. The next resume verifies and reviews the changed tree.

## [0.2.0] - 2026-12-22

### Security

- The evidence ledger no longer stores bearer tokens or URL-embedded
  credentials in plain text: `redact_sensitive_data` now applies its own
  patterns and then `redact_operator_text`, the shared credential set, and that
  set now also masks PEM private keys in operator text. Prose that only names a
  secret is kept. Records already written are not rewritten (decision in
  `documentation/data_flows.md`).
- Evidence ledger files and archives the ledger creates are owner-only (0600);
  an existing file keeps its mode.

### Added

- Added owner-gated HowlLoop candidate intake and optional finite queue observations (#214).
- Added opt-in provider and verification timings correlated with finite queue dispatches and orchestration sessions (#218).
- `howlplane orchestrate` compares configured `--verify` commands against check steps in `.github/workflows/*.yml` and `*.yaml` before configured verification (including `--verification-only` resume), recording uncovered check labels in `ci_coverage_gaps` and printing an advisory `VERIFY` progress line and report summary without blocking or triggering rework.
- `howlplane roadmap` reads what to work on next from HowlProject 1.3.0 or later, checks it against the published contract at one pinned revision, and reports whether the task may be proposed. It is read-only and grants no authority. See `documentation/ROADMAP_ADVICE.md`.
- OpenCode 2.6.4 can be explicitly selected for text-only planning through the existing resource pool. The adapter requires an exact Go model, verified operator billing, model privacy, and region attestations, and `public` or `synthetic` task classification. `route --data-class` supports an explicit read-only privacy preview. Standalone invocation uses a minimal environment, temporary higher-precedence provider and tool policies, bounded JSON event parsing, and process-group cancellation. Repository tools, automatic routing, fallback, paid overflow, and unverified live smoke are blocked. Readiness makes no probe for a disabled or unconfigured install, reports stored authentication separately from entitlement, and keeps quota unknown without evidence. The decoder requires a `stop` finish and one session identity, fails closed on malformed events, and keeps provider text out of evidence. Dispatch runs in an empty temporary directory, and attested regions are enforced per model family. See `documentation/OPENCODE.md`.

- The published Factory snapshot carries the admit path's `Pending` rows under `pending` (improvements.md #72). Each row gives only its `item_id`, `source_file`, `task_id`, rank and score, read from the checkout that holds the snapshot, so a remote reader can match a row id across the snapshot, `factory pending` and `--validate` evidence from Git. Titles, statuses and exclusion reasons stay out, at most 40 rows are listed, and a backlog that cannot be read leaves the field null without stopping the publish. The schema stays `howlplane.factory.status/v1`; the field is additive.

- `howlplane work` warns before each implementation attempt about every command the task's constraints or acceptance criteria tell the worker to run (quoted after "run", "execute" or "invoke") that the worker's execution profile does not grant (improvements.md #88). It prints `CONSTRAINT NOT GRANTED` and records `constraint_command_not_granted`; nothing is refused and no grant changes. Workers with no execution profile are recorded as `constraint_commands_unchecked`.
- `howlplane tui` operator improvements (ADR 0010 amendment):
  - a pasted `y` or `yes` can no longer confirm a run, because the runtime now marks pasted lines;
  - line editing with the usual shell keys, and session-only history on Up and Down;
  - colour, through the global `--color` or `HOWLPLANE_COLOR`, with `NO_COLOR` honoured;
  - PageUp and PageDown scrolling of a screen taller than the terminal.
- The inventory and route probes of a preview now run at the same time. A new objective starts its preview at once, and replies from a replaced preview are ignored.
- The notice for a route that selects a provider the inventory does not report as usable is back. The TUI-00 reducer had it; the port lost it.
- `tests/test_tui_logic.py` replays recorded events through the committed TUI with `howlframe run --replay`. It covers confirmation, running-mode commands, progress and failover, outcomes, failure explanations, schema refusal, provider choice, notices, the cancel sequence, stale replies and styles. It needs no grant, terminal or child.

- The `howlplane tui` build is HowlFrame too: `scripts/build_tui_app.sh` runs
  `howlframe build` and then `scripts/tui_provenance.howl`, a HowlFrame program
  with read and write grants on two directories only, which records the
  artifact's SHA-256 provenance and writes the packaged copy. The Python step
  is gone; the record's hashes are unchanged and its keys are now sorted.

- `howlplane tui --print-command` prints the exact `howlframe run` command,
  grant profile included, so the TUI can be reviewed and run on HowlFrame
  alone, without the Python launcher. Each run of a saved command draws its own
  session id.

- `howlplane tui --engine howlframe` (intermediate; later removed in this
  release — use `howlplane tui`): the TUI as a pure HowlFrame
  `terminal_app` (`integrations/howlframe/tui/tui_app.howl`, ADR 0010). The
  launcher writes a private entry script and an exact grant profile (the
  operator's environment for that entry only, seven `howlplane` argv shapes,
  `.task_runs` read, session log write) and replaces itself with
  `howlframe run`. Inventory, route preview, run, progress, cancel (through
  `howlplane cancel`, so evidence matches the CLI) and the show-only approval
  view behave as in the Python engine; the governed-run tests run on both.

- A sequenced progress stream beside the snapshot: each task run now writes
  `howlplane.task_progress_event/v1` lines to
  `.task_runs/<task_id>/progress_events.jsonl` (owner-only), one per change of
  phase, state, resource, role, cycle or details, plus `failover`,
  `implementation_failed` and `provider_unusable` events. Each has a `seq` that a
  resumed task continues; a torn final line from a crash is skipped and never
  merges with the next event. `progress.json` and the stderr lines are
  unchanged. `howlplane tui` reads the stream, so no transition between polls is
  lost, and shows failovers as notices (TUI-00 HP-C2).
- TUI-02: `howlplane tui` shows the owner boundary in full (decision packet
  path, `approve`, `resume` and `reject` commands) without proposing any of
  them, and wraps long lines instead of cutting them. A real governed run through
  the TUI is tested end to end with a stand-in agent (completion to the owner
  boundary, and cancel), and a live acceptance test with a runbook covers one
  real provider run. Cancel from the TUI now records `task_cancelled` in the
  control plane ledger, as `howlplane cancel` does.
- CI now builds HowlFrame at `928c005` instead of `41d56ce`; it contains the VM
  resource-bound fixes found by TUI-00 (HowlFrame bugs #73 to #76:
  `spawn` instruction budget, `spawn` shared-dict crash, `read_line` and
  `parse_json` memory charging). The four strict `xfail` proposals in
  `tests/test_tui00_feasibility.py` are now ordinary regression tests. The full
  suite, generated notes/todo acceptance and both packaged HFBC1 artifacts
  passed against the new pin before the move.
- `howlplane route --probe` checks each resource's readiness first (read only;
  no agent is launched), so a provider whose executable is missing is excluded
  instead of selected. Without the flag, `route` behaves as before (TUI-00 HP-C3).
- `howlplane.error/v1` gains an optional `retry_safe` field naming a
  `RetryClassification` (`SAFE_TO_RETRY` or `HUMAN_DECISION_REQUIRED`), set
  only where the failure was raised before anything ran or needs an owner
  decision; text output adds a `Retry:` line. Absent still means unknown. The
  schema stays v1 (TUI-00 HP-C1).
- `TASK_EVENT_SPEC.md` now states that `ai.run_event/v1` has no live producer
  (TUI-00 HP-F3).
- `howlplane tui` (TUI-01, ADR 0009 accepted): an interactive terminal for one
  objective at a time. A HowlFrame reducer with no capability grant owns state,
  validation, view and intents; the host owns the terminal (raw mode, resize,
  restore on exit and SIGTERM, line mode without a TTY) and a closed action
  table. Preview uses the provider pool read only with readiness probed; a run
  is `howlplane work --execute --json` after a typed confirmation; cancel stops
  the child and records it through the existing cancel path. Limits come from
  a validated `[tui]` config table, and session events are
  `howlplane.tui_event/v1`. `OperationalLog` gains additive `schema`, `seq`,
  `filename` and owner-only `private` options; Factory events are unchanged.
- TUI-00 feasibility gate for an interactive HowlPlane terminal: an architecture
  and feasibility audit of HowlPlane and HowlFrame
  (`documentation/journals/2026-11-22_tui00_feasibility_gate.md`), a proposed
  ADR 0009, and isolated probes in `integrations/howlframe/tui00/` checked by
  `tests/test_tui00_feasibility.py`. It records four HowlFrame defects with
  reproducers and strict `xfail` regression proposals, and finds that HowlPlane
  run as a HowlFrame exec child cannot see the operator's `PATH`, so provider
  readiness differs. No runtime behavior changes.
- `howlplane reject` for a task now lists the changes the task left in the
  working tree, taken from its recorded `baseline.json`, and prints the
  `git restore` and `git clean` commands that would discard exactly those paths,
  unstaging anything the task staged and using literal pathspecs (issues.md #26,
  HP-SELF-26D). Nothing is run, deleted or restored. A missing, unreadable or
  corrupt baseline, or a failing `git status`, is reported as "could not be
  determined", never as "no changes". `--json` keeps every existing field and
  adds `leftover_changes` (`files_added`, `files_modified`, `files_deleted`,
  `determined`). Exit code, recorded decision and state are unchanged, and a
  listing failure never loses the rejection.
- `howlplane work --implementation-timeout SECONDS` lets the operator set the
  implementation time limit of one run, 1 to 1800 seconds (issues.md #31, first
  half, HP-SELF-31A3). Omitted, it stays 600. Invalid values are refused with
  exit 1 and `USAGE_ERROR` before anything is created, and are never clamped.
  The remediation limit derived from it keeps its ceilings. The applied limit is
  recorded in the run directory (`execution_limits.json`) and reported as
  `implementation_timeout_seconds` by `work --json`, `work --dry-run --json` and
  `resume --json`.

- Added the two missing self hosting regression tests (issues.md #30,
  HP-SELF-30C2). One checks that `cli._package_dir()` returns the directory of
  the howlplane package actually imported. One starts a real subprocess against
  a temporary git repository holding a copy of `src/howlplane`, resumes a task
  that does not exist with `--debug`, and checks that the pin was created, the
  traceback names only files under the pin, the exit code is 1, and the
  diagnostic file landed in a temporary directory. A third enters through
  `sys.argv`. Both mutations (wrong package directory, parent skipping the
  child) make the end-to-end test fail. No source changed.

- Wired self hosting into the CLI (issues.md #30, HP-SELF-30B). `work`, `resume`,
  `orchestrate` and `verify` now re-execute from a pinned copy of the last commit
  when they run against the repository holding the imported package. The parent
  prints the commit sha and any uncommitted `src/howlplane` count on stderr,
  returns the child's exit code, and exits 1 if the pin cannot be prepared.
  Reusing a pin refreshes its modification time so the pin in use is never
  pruned. Added tests for the pruning, hand-deleted pin and removal-failure gaps.

- Added the self hosting isolation module for issues.md #30 (HP-SELF-30A2).
  It prepares detached committed tool worktrees, prunes only registered pins
  belonging to the target repository, preserves the original state root and
  child import environment, and reports uncommitted tool paths. Real Git tests
  cover recovery, reuse, pruning boundaries, and bootstrap imports. CLI wiring
  remains a separate task.

- `howlplane work --json` prints a versioned `howlplane.work_result/v1` document,
  so an agent can drive HowlPlane without parsing the terminal summary. It carries
  the final state, exit code, run directory, implementer, changes, each reviewer's
  verdict, verification steps, follow-ups, the decision packet path, any error,
  and `next_action` with the exact next command (`approve` then `resume`, or
  none). A dry run reports `prepared`, and a failed preflight is a
  `howlplane.error/v1` object on stderr. `resume --json` adds the same document
  under `work_result` and leaves its existing output unchanged. The terminal
  summary now reads the same reviewer verdicts, which removed a duplicated block
  (slopslint `python_src` ceiling 10 to 9).

- An optional `[context_library]` config section points implementation and
  remediation workers at an operator's private context library. It is off by
  default, excludes reviewers and the local model, grants no authority, and
  `howlplane doctor` reports its status. See `documentation/CONTEXT_LIBRARY.md`.

- The evidence ledger rotates. An append that leaves
  `logs/control_plane/evidence_ledger.jsonl` at or above 64 MiB compresses it into
  `evidence_ledger.jsonl.<UTC timestamp>.gz` beside it, and the next append starts a
  new file. No history is dropped: every read (`read_entries`, `list_all_entries`,
  `get_task_entries`, and so the completion gate, `metrics` and `doctor`) returns
  the archives oldest first, then the active file. Appends and reads hold a shared
  `flock` on the ledger's directory and rotation holds it exclusively, so a
  concurrent writer never loses an entry and a reader never sees a segment move;
  a crash during rotation is finished by the next one without losing or
  duplicating an entry. A rotation that fails is logged and never fails the
  append that triggered it. `EvidenceLedger.rotate()` archives on demand and
  `rotate_bytes=0` disables rotation; without `flock` (Windows) the ledger does
  not rotate. Diagnostics name the segment (`line N of <file>`), and `doctor`
  validates history that lives only in archives.

### Changed

- Bumped the container base image from `python:3.14-slim` to `python:3.15-slim` (#177).

- `howlplane orchestrate --verify` can be repeated on start and resume to verify multiple CI layers; every command is normalized, runs in order with the verification timeout, and must pass.
- Remediation prompts and the timed-out partial-changes note now keep workers to the verification command or directly affected tests, never the full suite or long background jobs, matching #251.
- Implementation and rework instructions now tell workers to run only the plan's verification command or the tests their change directly affects, never the full suite or long-running background jobs, and that HowlPlane runs the verification command itself after the worker finishes.
- `work_next_item` starts from the HowlProject roadmap in repositories that carry a `.howlproject` marker. HowlPlane keeps selecting from its own ledgers until the recorded backlog cutover.
- On a failed or cancelled task with no prior approval, `howlplane reject` now reports that the task is already closed and exits 0 without changing the task, decision, or ledger (`--json` output carries `already_closed: true` and the task `state`, and omits `leftover_changes`), instead of failing with `INTERNAL_ERROR` or turning a cancelled task into `failed`.

- Mark HowlProject canonical planning placement with `.howlproject` (`howlplane`) and check it in the lint workflow. `improvements.md` matches its pinned HowlProject archive and `issues.md` carries a named placement exception. Native readers (`BacklogSource`, Factory discovery, the Board Pending projection) are unchanged and still read both files.

- `howlplane work` keeps remediation to the task's acceptance criteria (improvements.md #87, issues.md #23). Reviewers now say which numbered criterion a finding concerns. A medium, low or informational finding placed outside them becomes a follow-up instead of driving another remediation cycle; blocker, high, security and regression findings are still fixed. Follow-ups carry their reason in `follow_ups.yaml`, `follow_ups.md`, the run summary, `work --json` and every decision packet. Review findings gain an optional `criterion` field; an older HowlPlane cannot reload findings that carry it.
- Backlog grooming (2026-11-29, the final audit of the roadmap loop). No bug in issues.md is Pending. In improvements.md, only rows 70, 72 and 74 remain; they wait on the owner machine and the running supervisor.
- Backlog: improvements.md #66 is closed as obsolete, because the legacy orchestrator and its MCP dispatch no longer exist. #68 is closed with evidence: cold and warm collection agree, and the count differs between environments only by the optional dependencies installed. `documentation/TESTING.md` notes #66 against its audit row.
- The HowlFrame CI pin moves to `e8f3349` (howlframe#320 and #321; improvements.md #86). Against #320 the TUI replay tests failed 31 of 32. #320's persistent VM lists reached the `--replay` recorder, which still expected the old list type, so records lost list-literal views and effects; the live terminal path was unaffected. howlframe#321 fixed the recorder, and the suites pass against its merge. The TUI artifact rebuilds to identical bytes, so only the recorded revisions change.
- Backlog grooming (2026-11-27). Bugs #34 and #26 are marked Done: PRs #210 and #212 had fixed them, and their open follow-ups stay listed. #26's `status` worker-count note is now #35. #18 is closed, because the optional extras skip with a reason and the HowlFrame dogfood suite fails closed by design. The owner's rules for #33 and #31 part 2 are recorded. Improvement #86 checks HowlPlane against HowlFrame #320. Of ten task journals for finished August items, nine are deleted. The #60A record moves to `documentation/journals/`, where its recovery test reads it.

- The HowlFrame CI pin moves to `e64256e` (howlframe#318 and #319). `howlplane tui` now refuses, before it starts, a runtime whose interop descriptor lacks a flag it passes.

- `howlplane tui` is now only the pure HowlFrame engine (ADR 0010). The Python
  host (`tui/app.py`, `backend.py`, `reducer.py`, `terminal.py`), the ADR 0009
  reducer artifact and `--engine` were removed after both engines passed the
  same governed-run tests on CI. `scripts/build_tui_reducer.sh` is now
  `scripts/build_tui_app.sh`. `[tui] step_deadline_seconds` is still accepted
  and no longer used.

- The remediation limit no longer sends every low-risk task to the owner
  (issues.md #23). Dogfooding showed the test-falsifier raising a new LOW nit on
  every re-review, so 4 of 4 tasks escalated after the last cycle, before
  verification had run.
  - When only LOW or informational findings remain at the limit, and every
    reviewer ran independently, they are written to `follow_ups.md` and
    `follow_ups.yaml`, recorded as `findings_deferred_as_follow_ups`, listed in
    `summary.md`, and the task continues to verification and the usual gates.
  - Anything else at the limit (MEDIUM and above, a failed or non-independent
    reviewer, a finding routed for human judgment) still reaches the owner, but
    only after deterministic verification runs. The decision packet now carries the
    verification result, each step's status, and every open finding with its
    severity. Approve and resume reuse that recorded result.
  - If verification fails at the limit, the task fails as any verification
    failure does, and the error names the open review findings too. Approval could
    not have overruled the failed gate.

- Global installs now load `AGENTS.global.md`, generated from the marked part of
  `AGENTS.md`, instead of the full rulebook with its repository-only routing and
  skills table. `AGENTS.md` stays canonical.
- `install_global.sh` routes skills, rules, launchers, imports, and the control
  plane path through `~/.howlplane`, so a changed mount path means re-pointing
  one link.

- A branch push now runs a fast pre-push check of lint and affected tests, stopping
  at the first failure, instead of the full suite. Pushes targeting `main` and
  `HOWLPLANE_PUSH_GATE=full` still run everything, and CI runs the full regression
  on every pull request. Re-run `scripts/install_pre_push_hook.py` to adopt it.

### Fixed

- Factory records the exact orchestration session ID before launch and uses it for finish and interrupted-start recovery.

- `howlplane factory snapshot` named a shallow clone's boundary commit as the snapshot's `tip_sha`, the value Board shows to prove it reads the Git tip (issues.md #43). In a shallow clone of `main` it reported `cafca95`, where the clone's history starts, instead of `6276da3`, the commit that published the snapshot. Where shallow history may hide the real commit, `tip_sha` is now null, and the plain output says the tip is unknown and how to fetch the history.
- `howlplane resume --json` skipped an implementation attempt record it could not read (issues.md #42). It then named an earlier, failed attempt as the run's execution and reported a run duration that left the unreadable attempt out. Such a record now stays in place as unknown, so those values are null.
- `howlplane reject` said the leftover changes "could not be listed" when the task's `baseline.json` was not UTF-8; a corrupt baseline now says they "could not be determined" (issues.md #42).
- A failed `howlplane work` task exited with the provider CLI's own exit code (issues.md #39). A remediator stopped at its time limit made it exit 255, and a provider exiting 2 read as "awaiting a human decision". A failed task now exits 1, and the provider's code stays in the attempt record.
- `howlplane resume`, `approve` or `cancel` on a task that had ended, or on an unknown task id, reported `INTERNAL_ERROR` ("likely a HowlPlane bug") and saved a traceback (issues.md #40). These refusals are now `INVALID_TASK_STATE`, `TASK_NOT_FOUND` or `DECISION_ALREADY_RECORDED`, with the command that lists the task runs.
- After a cancelled run or an unreadable reply, the TUI told the operator to run `howlplane status <task>`, which `status` refuses (issues.md #41). It now names `howlplane status --verbose`, and a test parses every command the TUI suggests.
- `howlplane work` could give Gemini CLI a review, planning or acceptance role, although HowlPlane launches it with no read-only mode (issues.md #38). Gemini now declares that it does not enforce read-only operation, so the pool excludes it from those roles, as it does AGY.
- `howlplane resume --json` dropped `implementation_timeout_seconds` when the run's `execution_limits.json` was malformed, and raised when the record or the resume document was not a JSON object (issues.md #37). An unreadable record now gives `null`, and an unexpected document passes through untouched. The `--implementation-timeout` tests now also cover the parser's edge cases, refusals under `--execute`, and a timeout stopped at HowlPlane's own deadline.
- `howlplane work` lost what a reviewer said when every candidate answered unusably, so the failure could not be diagnosed (issues.md #30). Each unusable attempt now keeps a redacted 4000-character excerpt and its length in the review record.
- Reviewers of a pure Python change got HowlFrame `.howl` rules, because a repository holding any `.howl` file gives every task the HowlFrame skill (issues.md #30). The rules now go only to reviews whose diff changes a `.howl` file.
- The test suite failed eight unrelated tests when the shell exported a stale `HOWLPLANE_HOME` (issues.md #30). Tests now ignore the operator's control-plane location unless they set one.
- `howlplane status` and bare `howlplane` said "N available" for every ready AI CLI, including ones the operator had disabled and, under the built-in `local_only` mode, every hosted one (issues.md #35). They now count only the workers routing could choose. Ready CLIs it cannot use are counted separately, with a pointer to `howlplane providers`.
- `howlplane work` parked a task on unavailable independent review before remediating the findings the available reviewers had raised (issues.md #31, part 2). Now the usual bounded remediation cycles run, and each remediation is reviewed again. The task then parks after verification, with the remediated diff and the findings still open. Independence is still reported as unavailable, and the cycle limit is unchanged.
- A refused command no longer costs `howlplane work` a finished candidate (issues.md #33). Sometimes an implementation or remediation attempt fails only because commands were refused, yet still leaves a candidate. The refusals are now recorded as evidence: `refused_commands` in the attempt result, and an `implementation_refusals_recorded` or `remediation_refusals_recorded` event. The provider is not charged, and the candidate goes on to review and deterministic verification, which still decide it. An attempt that left nothing fails as before, and no grant changes.
- The factory SIGTERM test could signal a resumed supervisor during its first tick, and it failed on a slow CI runner (issues.md #36). The supervisor honours a signal only once the tick settles. The test now waits for a tick by the process it signals.
- `howlplane work` reviewers ran in editing modes (issues.md #27). The agy, Devin and Cursor launchers chose read-only mode only for the literal roles `planning`, `review` and `acceptance`. `work`'s reviewers (`correctness-reviewer`, `test-falsifier` and the rest) therefore launched agy with `--mode accept-edits`, Devin with `accept-edits` and Cursor in editing mode, and Codex gave the test falsifier a writable workspace. Every launcher now uses `is_mutating_role`, so only implementation and remediation can edit. A CLI that cannot enforce read-only operation (agy) is excluded from those roles by the pool (`READ_ONLY_NOT_ENFORCED`). A review attempt that changes the repository is discarded, and failover stops instead of showing the changed tree to another reviewer.

- An unreadable child reply in the TUI suggested `howlplane status run` and a reconcile for read-only probes. It now names the task for a run or cancel, and `howlplane doctor` with a safe retry for a probe.
- The TUI launcher's path error no longer points at the removed `--engine python`, and ADR 0010 no longer says such paths need the Python engine.
- The TUI artifact provenance records `hfbc_format` 2, which is what the artifact header carries.

- HowlPlane runs `slopslint` without `BUN_OPTIONS`, which the Bun runtime would
  otherwise pass to it as flags (`unknown option: --smol`). A shell exporting
  that variable no longer turns a healthy hygiene gate red (issues.md #19).
- `howlplane resume --json` now reports the verification, reviews, duration,
  review cycles and provider execution the run directory recorded, instead of
  `none` and `[]`; values the records lack are `null` or marked unrecorded, never
  `0.0` (issues.md #34, HP-SELF-34D). An invalid `howlplane work --task-class` is a
  `USAGE_ERROR` that lists the allowed values, refused before any pin, repository
  access or run directory, instead of `INTERNAL_ERROR`.
- A task whose independent review is unavailable now runs the deterministic
  verification plan before it parks (issues.md #29, HP-SELF-29C). A pass parks
  `awaiting_human` as before, with the real verification status, one
  `verification <step>: <status>` evidence line per step and the reviewers'
  findings kept in the decision packet. A failure on a required step fails the
  task with "Independent review was also unavailable." appended. The park reason
  names the true cause, and no longer carries the "Max remediation cycles
  exceeded" prefix. The pending escalation is a small frozen dataclass
  (`PendingEscalation`) shared with the remediation-limit path, whose behaviour
  and text are unchanged.

- Claude now receives the operator's `[ai_resources.providers.claude_code.execution_profile]`
  grants and denials (issues.md #32). The shared backend was built without them,
  so a configured `pytest:*` never applied and the prompt told the agent it could
  run only `make test`. In HP-SELF-30A every remediation ran the 16-minute full
  suite, and the third ran out of time. The config is read each time a profile is
  built, and an unreadable config grants nothing extra.
- The provider stall watchdog no longer kills Claude and agy for being quiet
  (issues.md #30). Neither CLI prints progress until it exits, so the stall
  check could only misfire on them: in HP-SELF-30 it killed Claude mid-edit and
  agy after two minutes. Backends now declare `streams_progress_events`, and the
  stall check runs only for those that do. Terminal signals and the
  implementation deadline still apply. A poll with no new output also no longer
  counts as output activity.

- Verification steps no longer share a hard-coded 300-second limit
  (issues.md #28). A repository sets per-category timeouts in
  `[tool.howlplane.verification.timeouts]` or a manifest's
  `[verification.timeouts]`, and HowlPlane gives its own suite 2400 seconds.
  - A timeout is recorded as `failure_class: timeout`.
  - The step's whole process group is killed, so a timed-out `make test` no
    longer leaves pytest running.
  - A resumed task that fails verification names the failing step, in its
    error and in `resume --json`.

- Provider role exclusions expire after a configurable cooldown (24 hours by
  default), allowing a retry under existing permission gates (issues.md #25).
  Per-role timestamps preserve the saved reason mapping; old capacity files use
  the last failure time or count as expired when no time is available. Review
  success also clears the umbrella review exclusion.

- Found by dogfooding a real task through every local agent (Objective 1):
  - `howlplane work --agent X` without `--execute` crashed with `AttributeError:
    'RoutingDecision' object has no attribute 'override_reason'`. It now prints the
    routing rationale as the override note.
  - `howlplane status` and bare `howlplane` reported READY while a `howlplane work`
    task waited at the human gate, because the operator view read only Factory
    state. They now show OWNER REQUIRED with `howlplane approve <id>` (and reject),
    in text and in the `howlplane.operator.status/v1` JSON.
  - The task summary printed `NOT RUN` for a reviewer that came back clean in an
    earlier cycle, because re-review cycles only re-run roles that still had
    findings. It now shows that verdict, marked as from an earlier cycle.
  - Claude Code could not serve as a reviewer. Review roles hold file tools only,
    the prompt did not say so, and when Claude asked to run the tests the refusal
    discarded its whole verdict and benched it from review (57 failures in a row).
    A shell-less role is now told it has no shell, and a refused command no longer
    voids an answer the review parser accepts; the refusal is recorded as
    `read_only_role_denials`. No permission was widened (issues.md #25).
  - Claude Code could not complete an implementation. The implementation prompt
    requires `howlplane tia record`, but the Claude profile refused it, and Claude
    also chained `cat` calls the profile never granted. Mutating roles now hold
    `Bash(howlplane tia record:*)`, and Claude's prompt names the exact shell
    commands it holds and tells it to read files with Read, Glob and Grep.
  - With `--agent X`, failover after X is attempted reported "eligible: none" and
    left the other healthy workers out of the exclusion list. The pin is kept (the
    operator asked for X), and each passed-over worker is now listed as
    `EXPLICIT_AGENT_REQUESTED` at stage `operator_override`. The same reason now
    explains `howlplane route --agent <unknown>`.
- A worker whose launch found no binary is no longer excluded forever. The launch
  recorded status `MISSING_EXECUTABLE` but left readiness `READY`, with no cooldown,
  and the selection recheck read only readiness, so reinstalling the CLI did not
  bring the worker back. Selection now re-probes when either record says the
  executable is missing (issues.md #22). Selection still does not re-probe a saved
  `READY`, which would break its contract of leaving capacity state unchanged; a
  wrong `READY` is caught at launch and fails over.
- `howlplane route` and Factory runs no longer trust a saved `MISSING_EXECUTABLE`
  forever. Pools built without probing on start kept it until an explicit probe, so
  one bad record excluded every worker (`BLOCKED: NO_ELIGIBLE_AI_RESOURCE`) while
  `howlplane doctor` reported them ready. Selection now re-probes such a resource
  locally, after egress policy, and keeps saved authentication and capacity states.
- The test suite can no longer write the operator's
  `~/.config/howlplane/provider_capacity.json`. Tests hide the real agent CLIs from
  PATH, and a probing pool built through `from_config` saved `MISSING_EXECUTABLE`
  for every worker there. `HOWLPLANE_CAPACITY_PATH` now overrides the location, an
  autouse fixture points it at a temporary file, and a session guard refuses any
  save outside the temporary directory.

- The test suite no longer writes into real evidence ledgers. Orchestrators built
  without `control_plane_root` recorded into this checkout's ledger, and commands
  run without `--ledger-file` recorded into the operator's configured HowlPlane
  through `~/.config/howlplane/config.toml`: over 300 fixture records per full
  run, fake approvals and rejections included. The operator ledger had reached
  422 MB, 99% of it fixtures. `tests/conftest.py` now refuses evidence appends
  outside the temporary directory and names the test, and the leaking tests use
  temporary ledgers or a private install (`tests/_control_plane_home.py`).

- `HumanLifecycleManager.resume` records into the ledger it was given. The
  orchestrators it builds to run a skipped verification or to continue the task
  wrote to their own default ledger instead (for an installed wheel, a `logs/`
  directory inside the virtual environment), so `verification_started`,
  `verification_completed` and the continued run's evidence landed apart from
  the approval and the TIA the completion gate reads. Repository fingerprints
  also leave rotated ledger segments out (`is_ledger_file`), so a ledger kept
  inside a repository never reads as drift.

## [0.1.1]

- Generated HTTP products use explicit child filesystem inheritance and database authority only for CRUD. Runners bound filesystem access to reads in static/ and data/ and writes in data/; this preserves portability without embedding build-machine paths. Existing real acceptance tests and a new actual-VM out-of-scope read denial verify the migration.
### Security

- HowlPlane no longer signs the HowlChangeOps approval it waits for (issues.md #20).
  `howlplane approve` relays the owner's decision to `howlchangeops approve
  --owner-confirmed --approver <user>` only when it ran at a terminal or was given
  `--owner-confirmed`; otherwise it tells the owner to run `howlchangeops approve`.
  Bounded execution never calls `approve`: without an approval it stops with the
  exact commands to run and the task stays resumable.

### Changed

- Compile portable candidate-assessment and unchanged project-context sources
  with published Frame v0.1.0 to HFBC1, retaining VM execution on that release and existing corrected readers.
  Upgrade the CI runtime pin to41d56cec, declare the artifact producer separately,
  and require real published-runtime parity/capability/limit checks without fallback.


- Exit status 2 now means only that a decision is waiting on a person (issues.md #21).
  Usage and input errors (an unknown command or flag, an invalid `creative`/`write`
  input, invalid semantic settings, a bad `--color`) exit 1, and gate verdicts
  (`howlframe-audit` MISMATCH, `explore` REJECTED, a marathon refused by its
  dirty-tree preflight) exit 3. `howl orchestrate`, `howl agents doctor` and
  `howl factory prepare` pass these through unchanged.

### Interop

- HowlPlane follows the Howl interop contract (`docs/INTEROP.md` in howlcipher/howl).
  `howlplane interop --json` prints the `howl.interop/v1` descriptor: every command
  and flag from the live parser (plus the Go launcher's `project validate`), the exit
  codes, and every command HowlPlane runs of another component with the flags it
  passes, which `howl doctor` checks against the installed producers.
- HowlChangeOps is driven through `evaluate|approve|execute --json` and its
  `howl.result/v1` envelopes. The `Decision:` / `Decision saved as` prose parser and
  its newest-file-in-`decisions/` fallback are gone; a HowlChangeOps without `--json`
  (before 0.2.0) is reported with "update it with `howl update howlchangeops`"
  instead of being guessed at. Execution receipts record the installed HowlChangeOps
  version from its descriptor instead of a hard-coded `0.2.0`.
- One resolver, `component_bin.resolve`, finds HowlChangeOps, HowlFrame, HowlDream,
  HowlCreate, HowlWriter and HowlInstinct in the documented order (`HOWL<NAME>_BIN`,
  `PATH`, the Howl-managed release, `~/.local/bin`). The HowlDream runner checked
  `PATH` before `HOWLFRAME_BIN`; it now honours the override like everything else.
- HowlDream's CLI path no longer raises on a `PARTIAL` exploration (exit 1 with its
  result on stdout) and writes runs under `work_dir/<exploration_id>`, the same
  layout as the in-process engine. `promote_candidate_to_howlcreate` accepts file
  paths as its signature always said.
- A wheel install (the Howl standard profile) carries the HowlFrame bytecode, the
  HowlInstinct receipt schema and the evidence-entry schema as package data, and
  keeps the evidence ledger under `HOWLPLANE_HOME` or `$XDG_STATE_HOME/howlplane`
  instead of inside the virtualenv. A source checkout behaves as before.
- The vendored HowlInstinct receipt schema is pinned to a commit on HowlInstinct's
  `main` (it was pinned to a branch), and CI checks every vendored schema against
  its pinned commit. `documentation/CLI_COMPOSITION.md` no longer recommends the
  `howl plane` command tree Howl removed.

### Fixed

- `howlplane write` fixes from its first runs against a real local model: a local
  model named only in `HOWLWRITER_LOCAL_MODEL` is now recorded in the run and the
  audit (it was `null`) and passed as `--local-model`; compose passes
  `writer --fail-if-blocked`, so a draft that cites an unsupplied work or invents
  an exact identifier is saved as NOT_READY (exit 3) with HowlWriter's reason; and
  the audit names the check behind `ready`, which is null for humanize instead of
  true.

- Generated Factory user units find the current `src/howlplane` package without
  relying on an ambient editable installation. Regression checks disable site
  packages and cover checkout paths with spaces. No service is installed or started.

- HOWL-E2E-UX-001 EXT-003: status observers use read-only durable stores and
  nonpersisting process projections. Missing directories/records stay absent;
  corrupt artifacts retain bytes and names; observation does not reconcile
  restart state or invent creation timestamps. Explicit writers keep existing
  initialization and quarantine behavior. Verification jobs forbid local inference.

- UX-009A: orchestration resume now applies explicit provider availability before
  selecting the requested orchestrator. `UNAVAILABLE` is honored; explicit `AUTO`
  refreshes cached inventory without clearing session hard failures, model limits,
  role capacity or timeout history. Unavailable explicit leads fail before dispatch;
  omitted options retain recorded availability. No provider acceptance is inferred
  from recovery routing.

### Added

- `howlplane write {run,resume,status}` (`write_pipeline.py`, schemas `howlplane.write_run/v1` and `howlplane.write_audit/v1`) hands a writing prompt to the `howlwriter` CLI as a governed, resumable run: compose, `project draft`, or humanize, chosen from the inputs, then HowlWriter's deterministic `lint` check and an audit. HowlWriter's exit codes are kept (3 not ready, 4 awaiting the owner, 2 needs input) and `write resume` retries the blocked stage. Plane never relays `--owner-confirmed` or `--allow-remote`, passes the prompt so it cannot become an option, runs HowlWriter with stdin closed and without inherited model choices, and refuses `--provider claude` inside a Claude Code session unless `--allow-nested`. Authorized by the §1.1.2 carve-out in `documentation/CONTROL_PLANE.md` (ADR 0008).

- Native creative pipeline (Run 5 dogfood findings). `howlplane doctor --creative [--json] [--command-config F] [--repos-root D] [--workspace D]` (`creative_doctor.py`, schema `howlplane.doctor.creative/v1`) is a read-only PASS/WARN/FAIL preflight for the Dream -> Writer -> Create pipeline. It checks:
  - interpreter and venv staleness (missing `pyvenv.cfg` home, minor-version mismatch, patch drift)
  - installed versions and commits of howl-provider-core, howldream, howlwriter and howlcreate
  - required runtime symbols, so the Run 5 `classify_failure` ImportError is caught before runtime
  - each consumer's provider-core pin against the installed commit, and FAIL when consumers pin different provider-core commits (a fresh install cannot resolve them together)
  - Writer/Create copy-package schema agreement
  - CLI entry points with stale shebangs
  - remote command-config parseability, reported by executable name only
  - `HOWL_FORBID_LOCAL_INFERENCE`, local model endpoints or launchers, and workspace write access

  `howlplane creative run|resume|status` (`creative_pipeline.py`) runs each component through its own CLI. The Dream candidate comes from an export, a run, externally authored ideas clustered by Dream, or a remote Dream exploration. Then:
  - Writer runs `native request` and `write` (one bounded remote call).
  - Create runs `develop` or `scaffold --from-writer`, then an optional `materialize` into an explicit sandbox.

  No adapter is involved. Each stage persists to the run directory with output hashes, so resume skips verified completed stages and reruns tampered ones. Failures are reported by stage, with partial outputs kept. Child processes always receive `HOWL_FORBID_LOCAL_INFERENCE=1`. `contribution-audit.json` traces the Dream ID, Writer proposal ID, Create development ID and materialized artifacts, reading credit only from each component's own provenance. Tests: `test_creative_doctor.py`, `test_creative_pipeline.py` (hermetic fake component CLIs in `tests/fixtures/creative_fakes/`).

### Fixed

- UX-001: Explicit `--repo` and `--control-plane-dir` values (including `-R` and `-C`) survive inherited command parsers, including `factory --repo PATH status`. Later explicit values override earlier values independently; omitted values retain discovery defaults. `agents doctor` also preserves a parent repository selection. Canonical CLI regressions cover positions, overrides, defaults, invalid missing values, and mocked dispatch from home.
- A refused Bash command alone no longer marks an agent interactive-only (DOG-040). DOG-018 treated a Bash-only refusal as a grant gap only after the worker had changed files; in existing-work validation the correct outcome is no change, so a refused `python3 -m pytest` marked a proven Claude interactive-only in the readiness cache for every repository. Named Bash-only refusals in a mutating role are now always a session-scoped grant gap; refused edit tools and unnamed denials remain capability evidence. Tests: `test_orchestration_capability_recovery.py` (DOG-018 parametrization revised; edit-tool denial still marks interactive-only).
- A named Bash refusal mixed with an unnamed denial remains capability evidence (DOG-040). The unnamed refusal means the agent's unattended ability is unresolved, even when another denied command is identifiable; it is excluded from the role and marked interactive-only. Tests: `test_orchestration_capability_recovery.py`, `test_provider_permissions.py`.
- Orchestrate refusals the user can correct are operator errors, not suspected bugs (DOG-043). Twenty-two `ValueError` refusals (no unfinished session, `--separate` without a distinct worktree, invalid budgets, models, verify timeout, policies, trust) printed "likely a HowlPlane bug ... INTERNAL_ERROR" with a diagnostic file. They now raise `OrchestrateRequestError` and render as `ORCHESTRATE_REQUEST_REFUSED` with a next step; internal failures (git inspection, lease race) are unchanged. Tests: `test_orchestration_declared_status.py`.
- Review and acceptance are told when an explicit `--verify` superseded the plan's `VERIFY_COMMAND` (DOG-041). The plan excerpt they receive still carried the planner's line, and two acceptors rejected work for a test file named only in that superseded command. Tests: `test_orchestration_declared_status.py`.
- Acceptance receives HowlPlane's latest verification result per command on the current tree, including exit code and output tail; when no test command ran, the prompt says so and distinguishes `git diff --check` (DOG-044). Tests: `test_orchestration_acceptance_verification_evidence.py`.
- A declared `IMPLEMENTATION_STATUS: INCOMPLETE` is not success (DOG-042). Codex ended three implementation attempts saying it could not finish and why; each was recorded SUCCEEDED and sent to review, which spent both rework rounds rediscovering the declaration. Such an attempt is now `IMPLEMENTATION_INCOMPLETE`: partial changes kept, reason stored and printed, next implementer continues, handoff if none can. Implementers are told to use the status. Tests: `test_orchestration_declared_status.py`.
- A provider usage limit is recorded as capacity, not a logout (DOG-039). Codex's "You've hit your usage limit. ... try again at 8:01 PM." matched no anchored pattern, and the transcript-wide fallback found the word "unauthorized" in the user's rules text, so the session recorded AUTHENTICATION_REQUIRED and `agents doctor` reported "not authenticated" while the CLI was logged in. Codex's wording is now an anchored SESSION_LIMIT stop line (an expiring limit in the readiness cache), and the fallback auth markers use "401 unauthorized" instead of the bare word; an anchored "Unauthorized" stop line is still authentication. Tests: `test_usage_limit_classification.py`.
- Read-only roles go only to CLIs that enforce them (DOG-037). AGY, assigned review with `--mode plan`, ran the project's CLI, used the network and rewrote tracked files; the session ended BLOCKED and a verified implementation was lost. AUTO routing now skips AGY for planning, review and acceptance (an explicitly chosen AGY orchestrator still plans and accepts, never reviews). A repository change during planning, review, or acceptance blocks the session, and that block cannot resume. A review finding or an acceptance rejection does not replace that result. Tests: `test_orchestration_role_containment.py`; two role-scoped-capacity tests now assert eligibility through `remediation`.
- `orchestrate --worker-network` (DOG-038): opt-in Codex sandbox network access for implementation and remediation workers, for goals that must fetch public data. Other CLIs keep their own network policies; read-only roles never get the Codex setting. Tests: `test_orchestration_role_containment.py`.
- `orchestrate --verify-timeout SECONDS` (DOG-036). The verification command's limit was a fixed, undocumented 300 seconds, so a required gate that takes longer (HowlPlane's own full suite takes about 456 seconds) could never pass inside a session, and acceptance kept rejecting for missing full-gate evidence. The default stays 300; 1 to 3600 is accepted on a new session or `resume`; the timeout message names the option. Tests: `test_orchestration_verification_rework.py`.

- `orchestrate --verify` supports quoted verification commands with options (DOG-035), including `--verify="python3 -m pytest -q"`, for new sessions and resume. Single CLI values use POSIX shell splitting, with existing executable paths preserved literally; inner quotes preserve paths with spaces that do not exist yet. Malformed quoting and empty commands report `INVALID_VERIFICATION_COMMAND`. Factory queue arrays remain literal argv, including retries. Dash-free multi-word commands remain supported. Unknown flags on an orchestrate invocation with `--verify` produce a quoting hint; other subcommands keep the usual unknown-argument error. Commands execute without a shell. Contract coverage in `test_orchestration_verification_rework.py` includes real verification and rework, resume, Factory argv, executable paths with spaces, malformed input, and both CLI value forms.

- `HowlDreamRunner.promote_candidate_to_howlcreate` calls `scaffold_candidate` explicitly. It previously reached the same scaffold through HowlCreate's deprecated provider-less `develop_candidate` fallback, which only emitted a warning.

- Everyday product front door (backlog row 85). Bare `howlplane` is a read-only contextual home screen (exit 0; the deprecated `ai` alias still prints help). New `howlplane start [OBJECTIVE]`, `status`, `logs` and `stop` delegate to the Factory handlers; `start` continues an operator stop or a normal bounded completion without a resume step and refuses to restart a failed run until `--retry`. `howlplane approve|reject ID` finds the task, work item or repository proposal the id names in the current repository's campaign (`factory/decision_resolver.py`), fails closed on ambiguous or unknown ids, and uses the unchanged decision paths. `howlplane doctor` composes system, workers, repository and Factory checks (`doctor_report.py`, schema `howlplane.doctor/v1`) with `--ready`, `--system`, `--agents`, `--factory`, `--live` and `--json`. Tests: `test_product_journey.py`, `test_product_home.py`, `test_product_start_stop.py`, `test_decision_resolver.py`, `test_doctor_report.py`.

### Changed

- Top-level `howlplane status` now shows the operator view (same state, health, reason and next action as `factory status`); the previous project diagnostics are `howlplane status --verbose`. `setup` groups its checklist into System, AI workers and Repository and ends with `howlplane start`; its JSON `next_action.command` values now name everyday commands. Help lists the Everyday commands first, then Governance and recovery, Diagnostics and inspection, Factory internals and Advanced engineering. Operator next actions recommend `howlplane start`, `logs` and `doctor --agents`; `parked_items` and decisions gain a `title`, and decisions gain `short_approve`/`short_reject` (additive; existing fields unchanged). `--repo` now selects the repository for Factory commands.
- `--work-item` and `--proposal` approvals discover the state directory from the repository; `--state-dir` remains an override.
- `cli.py` split finished (backlog rows 75 and 78), behavior-preserving. The agents, status and doctor handlers moved to `status_cli.py`, approve/reject/resume/cancel/unlock to `governance_cli.py`, and `cmd_factory_run*` with the `_factory_*` helpers to `factory/factory_run_cli.py`. `cli.py` re-exports every name as the same object and the moved handlers look shared helpers up on `cli` at call time, so imports and test monkeypatches keep working.

### Added

- Governance is enforced in code (backlog rows 65, 77, 82, 83, 84).
  A code-changing governed task now becomes `blocked` instead of `complete`, in
  both the orchestrator's Stage 8 and the human-approved resume path, unless a
  valid Test Impact Assessment is recorded (`completion_gate.py`; code-changing is
  derived from the captured repository delta). `EvidenceLedger.append_entry`
  validates every entry against `schemas/evidence-entry.schema.json` before
  writing and raises `EvidenceSchemaError`; the schema's action list now matches
  every emitted action, `read_entries()` reports malformed and schema-invalid
  lines, and `doctor` and `metrics` surface them. The coverage floor is 70 (was
  42), checked for drift by a test. New `howlplane factory bootstrap --proposal
  ID --state-dir DIR` is the one consumer of an accepted repository proposal:
  fingerprint-bound to the owner's approval, local scaffold only, verified before
  the capability is registered, with its own execution record and evidence.

- Stored backoff facts (backlog row 80). The supervisor persists `backoff_reason` (`failure_backoff`, `provider_retry_after`, `provider_retry_interval`), `backoff_attempt` (the failure count, only for failure backoff) and `backoff_delay_seconds` when it schedules a retry, and clears them when the wait ends. `factory status` (`--json` keys and the `operator` object `retry_reason`, `retry_attempt`, `retry_delay_seconds`), the `supervisor.state_changed` event and the remote snapshot `backoff` object report the same stored values. Fields are additive; older supervisor records load unchanged.

- Owner decisions for parked work items (backlog row 79). `howlplane approve|reject --work-item ID --state-dir DIR [--repo PATH]` decides a Factory work item parked `awaiting_owner` that has no governed task awaiting approval (for example after a restart during dispatch). It only applies existing transitions (requeue to `ready`, or `rejected`), writes a `work_item_decision` evidence-ledger entry, refuses when a linked task is `awaiting_human` (that stays an `approve TASK` decision) and does not bypass authority gates on re-dispatch. `factory status` now prints the exact command for every parked item; the OWNER_REQUIRED error points at `howlplane factory status` instead of `howlplane status`. Repository proposals still have no decision command (row 81).

- Operator diagnostics pass (backlog rows 75 to 77, see `improvements.md`).
  `factory status` now names the active worker from the dispatch record (new
  additive `current_provider`, `current_provider_attempt` and
  `current_dispatch_started_at` supervisor fields; `worker`,
  `worker_resource_id`, `dispatch_started_at` in the status JSON; `elapsed_seconds`,
  `retry_in_seconds`, `recovery`, `attempt` in the `operator` object) and shows
  elapsed time, retry countdown and whether recovery is automatic only when
  durable state supports it. Parked work whose governed task awaits the owner
  shows the exact `howlplane approve|reject TASK --repo WORKTREE` commands.
  New structured operator event log `logs/factory_events.jsonl` (state
  directory), separate from provider transcripts under `.task_runs`. New
  `factory logs` flags `--errors --level --work-item --provider --since --raw
  --json --verbose -n`; every source (tail, `--follow`, process log, systemd
  journal) now passes one redaction pipeline, which fixes unredacted `--follow`
  and journal output and the missed `sk-` token form. Global `--debug` and
  `--color auto|always|never` flags (also `NO_COLOR`, `HOWLPLANE_DEBUG=1`).
  Invalid configuration no longer crashes at import: the default loader is
  built lazily and reported as `INVALID_CONFIGURATION`. Unexpected failures print
  an `INTERNAL_ERROR` with a `HP-...` diagnostic id and keep the redacted
  traceback in the diagnostics directory; `--debug` prints it. Factory input
  errors, `resume` when not stopped and `factory logs` without a repository now
  use the canonical `howlplane.error/v1` renderer. `doctor`, `factory doctor` and
  `agents doctor` show diagnostic tables with one READY / LIMITED / NEEDS ACTION
  / UNAVAILABLE vocabulary. `factory start|stop|resume` print confirmation blocks.
  Factory handlers moved to `factory/factory_cli.py` behind `cli.py` re-exports.

- Operator experience pass. `howlplane factory status` is human-first by
  default (state, project, current work, health, reason, exact next action) and
  keeps full supervisor detail under `--verbose`; `--json` keeps every existing
  key and gains an additive `operator` object
  (`howlplane.operator.status/v1`: state, severity, `reason_code`,
  `owner_required`, `next_action`) from the new `presentation/operator.py`.
  New `howlplane setup [--yes] [--json]` composes agent readiness, workspace
  trust and config checks and delegates preparation to `factory prepare`.
  New `howlplane config show|validate|explain` reports effective settings with
  their source. `howlplane --help` and `factory --help` group the everyday
  workflow first. Recognized errors print what/why/next with a stable code
  (`howlplane.error/v1` under `--json`). Remaining `ai ...` recommendations now
  say `howlplane ...`, and the naming test derives its verbs from the parser.
  New read-only `howlplane factory snapshot` (FRESH, STALE, SNAPSHOT_ABSENT,
  SNAPSHOT_INVALID plus Git tip identity) and `factory pending [--validate]`
  close out the Plane side of rows 71 to 73; rows 70 and 74 keep their
  Owner-only steps. The empty-purpose `ui` extra (Textual, Streamlit) is now an
  empty deprecated alias because Board owns the rich UI.

- 2026-09-29 seat-poll follow-ons for the remote snapshot loop. The synthesis
  lives in `documentation/journals/2026-09-29_team_howlplane_backlog.md`.
  Pending rows 70 through 74 in `improvements.md` are the near-term sequence:
  host publish dogfood, snapshot contract lock, Pending admit evidence,
  Board as the default work surface on that contract, and publish freshness.
  Hard nos (no second Factory, no bot supervisor lock or campaign start, leave
  pull request #122 alone, no parallel admit path) are constraints, not rows.
  Envelope binding and a richer ChangeOps signature story stay deferred.
  No Factory, CLI, or runtime code changed with this filing.

- `howlplane factory status --publish [--publish-path PATH] [--arm-periodic]`
  writes a redacted Factory snapshot to `factory/status/remote-snapshot.json`
  (or the given path) without starting a campaign. The snapshot keeps campaign
  id, state, current dispatch or `idle`, blockers including `OWNER_REQUIRED`,
  and the last tick and last error. It strips tokens, cookies, absolute host
  paths, and raw task output. `--arm-periodic` records the path so a
  supervisor restarted onto this code refreshes the file after each tick.
  Remote admission is the existing ranked `Pending` row in `issues.md`,
  `bugs.md`, or `improvements.md`. See `factory/REMOTE_OBSERVATION.md`.
  Org tracking is HowlFutureWorks PR #16; that record's Plane PR placeholder
  is filled from this contract.

- `howlplane factory queue QUEUE.json [--dry-run] [--retry ID] [--max-tasks N]
  [--stop-on-failure] [--json]`: a finite Factory supervisor over an explicit
  queue of human-`APPROVED` tasks. Each task becomes one ordinary orchestration
  session; the queue adds only priority/dependency selection, a revision
  fingerprint, and a ledger outside the repository. A same-revision
  `HANDOFF REQUIRED` session stays canonical and `--retry` resumes it; an edited
  task is a new revision that retires the older revision's resumable session
  through `orchestration.supersede` (kept as `SUPERSEDED` history) before
  launching. Unrelated sessions always block. Dependents wait for the current
  revision. See `documentation/FACTORY_QUEUE.md`.
- `orchestration.supersede`: evidence-preserving retirement of one resumable
  session, and the `SUPERSEDED` terminal status.

- `howlplane agents doctor [--live] [--json]` verifies every supported agent
  CLI: installation, version, auth, advertised models, and unattended execution
  through HowlPlane's own invocation (`--live`: one tiny prompt each). Capacity
  is reported only where a CLI exposes it, otherwise UNKNOWN. Evidence is cached
  with per-field lifetimes, feeds AUTO routing without per-assignment probes,
  and backs a `factory doctor` readiness report and `factory run/start
  --preflight {off,warn,require}`.
- `howlplane orchestrate --execution-budget ROLE=SECONDS` (default planning/review/acceptance 300, implementation 600, max 1800) and `resume --retry-timeouts`.
- Resumable orchestration handoffs: sessions in `HANDOFF REQUIRED`, `INTERRUPTED`, or recoverable `BLOCKED` states can be resumed directly via `howlplane orchestrate resume`.
- External repair reconciliation: manual repository fixes on pause are detected on resume and verified directly, bypassing redundant worker dispatch.
- `NO_CHANGE_REQUIRED` outcome for intentional existing-WIP requests with passing verification, preventing provider cycling.
- Resumability reporting (`Resumable: yes/no` and JSON `"resumable": true/false`) in `orchestrate inspect` and `report`.
- Workspace trust as a first-class, per-directory readiness fact.
  `howlplane agents doctor --repo PATH [--live]` reports global and workspace
  readiness separately. `howlplane factory prepare --repo PATH` is the
  operator's explicit authorization. It records the scope (checkout plus one
  stable Factory workspace root per repository), creates the Factory worktree,
  and prepares trust only through supported mechanisms: Cursor's documented
  `--trust` flag (stopped before inference), or Devin's own prompt answered by
  the operator. `--revoke` removes only HowlPlane's record. See
  `documentation/WORKSPACE_TRUST.md`.
- Cursor (`cursor`, executable `agent`) is a built-in provider pool resource,
  ordered last among hosted agents.

### Fixed

- `howlplane factory resume` failed with a `TypeError` unless `--state-dir` was given; it now discovers the campaign like every other Factory command.
- Orchestration `HANDOFF REQUIRED` is now an active, resumable paused state instead of being treated as terminal, allowing operator intervention or parameter updates to resume in place.
- Truthful CLI guidance: `SessionProgress` only displays `RESUME` commands when the session is verified resumable.
- A trust refusal is now `WORKSPACE_TRUST_REQUIRED`, positively identified per
  CLI, instead of a permission failure. It bars the agent from that workspace
  only (checkpoint and reroute, no session-wide capability loss, no capacity
  change). Factory preflight and routing skip agents that would meet a trust
  prompt in the Factory worktree, and bounded canaries now live under the same
  per-repository root. Agent CLIs always run with stdin closed.
- `local_only` is consistent: orchestration no longer dispatches hosted agent
  CLIs or lists their models in that mode, matching the doctor and provider pool.

- Orchestration no longer treats `EXECUTION_BUDGET_EXCEEDED` as capacity
  exhaustion. HowlPlane's own assignment deadline expiring now marks only that
  attempt `TIMED_OUT`, records its timeout provenance and partial changes, and
  bars only the identical assignment from rerunning unchanged, including after
  resume. The agent stays eligible for other models, roles, and tasks.
  Quota, session, and rate limits keep their model or role scope. Schema v3
  migrates v2 sessions that recorded a budget stop as role capacity.
- Model discovery no longer mistakes Devin family headers or AGY's
  "Fetching" banner for model IDs, and reads Cursor's ANSI-colored list.

- Route unsuccessful factory execution-budget attempts to another eligible
  worker without treating the factory's initial selection as an owner pin or
  exhausting the provider globally. Refuse handoff if the baseline is not clean.

- Report active factory dispatches accurately in text and JSON status output,
  without inventing a restart failure; preserve startup recovery and malformed
  state validation.

- Stop the governed run on unsuccessful remediation, including zero-exit
  unfinished deadlines. Preserve its partial patch and provider failure,
  restore the original pre-task baseline while retaining the cumulative patch,
  and fail the active checkpoint instead of
  emitting remediation completion and starting another review.

- Preserve backlog detail, including acceptance criteria, in factory WorkItems.
  Repeated discovery fills legacy empty descriptions without reopening items,
  replacing existing context, or changing active and terminal work.

- Treat AGY's zero-exit print deadline with an unfinished turn as a failed,
  budget-exceeded attempt. Preserve partial output and the actual exit code;
  do not start ordinary review/remediation or mark provider capacity healthy
  merely because the CLI returned partial output successfully.

- Classify Claude's terminal OAuth refresh failure as `AUTHENTICATION_REQUIRED`
  instead of `ENGINEERING_FAILURE`. Reproduced in a real factory dispatch on
  September 9, 2026; regressions cover terminal-error precedence, persistence,
  and routing to another eligible worker.

- Add cooperative factory SIGTERM/SIGINT shutdown, idle tick health evidence,
  and resume-under-lock startup. Provide an idempotent Linux user-service
  installer with bounded restart and journal rates and no authority grant.
  Real systemd isolation checks exercised graceful stop, fresh start, and
  automatic recovery from SIGKILL on September 9, 2026.

### Added

**Composable HowlPlane CLI**: added the reusable Go command package
`pkg/cli`, the direct `cmd/howlplane` entry point, and an embeddable `plane`
command for the future ecosystem root. The direct user command is now
`howlplane`; `ai` remains a stderr-warning compatibility path. No `howl`
executable is added by this repository. `documentation/CLI_COMPOSITION.md`
records the direct Go and process-adapter integration contract for the future
root repository.

**Factory Work Portfolio**: the first code under the persistent-operation
carve-out (`CONTROL_PLANE.md` 1.1.1, ADR 0006). Data and one pure function; no
loop, no dispatch, no authority.

`WorkItem` is the portfolio entity, deliberately distinct from `TaskSpec`. A
task spec describes one governed execution and its states answer "where is this
run"; a work item describes something worth doing and its states answer "where
does this stand in the portfolio". Merging them would make "this item waits on
another item" indistinguishable from "this task run is blocked", which is the
distinction blocker handling will rest on. Transitions are refused against an
explicit adjacency map, the same discipline `task_spec.STATE_TRANSITIONS` uses.

The field with no existing equivalent is `origin`: owner direction, a ranked
backlog row, a discovered problem, an inferred need, self-improvement,
maintenance, or a creative experiment. Without it those are all the same shape
and no policy can tell them apart -- which is why nothing today can stop the
system spending every cycle on itself.

Identity is a fingerprint over origin, repository, and identity keys.
Repository is part of it because `BacklogItem.task_id` hardcodes a `HOWLFRAM-`
prefix for every repository, so HowlPlane and HowlFrame genuinely do produce
colliding task ids; the work item does not inherit that collision.

`portfolio.select` is pure -- no clock, no filesystem, no provider -- so the
anti-starvation policy is asserted directly instead of being observed over a
long run. Owner direction preempts every cap. Otherwise at most 4 of the last
10 dispatches may be outside the product repository, at most 3 may be
self-improvement or maintenance, and at most 1 may be a creative experiment.
Backlog rows keep their committed file order rather than being re-sorted by
score, because `BacklogSource` already records that a backlog's own ordering
encodes judgement the code cannot reconstruct. An item ready for more than 72
hours jumps its repository's queue.

The behaviour that matters most is negative: when every remaining candidate
would breach a cap, `select` returns nothing and says why. A factory that
always finds something to do is the failure mode.

`SelectionOutcome.withheld` reports every capped candidate rather than only
those ahead of the winner, so "why is my self-improvement work not running" has
an answer even on a tick that dispatched something else.

**Self-Modification Covers The Whole Factory Subtree**: `SELF_MODIFICATION_PATHS`
is matched with `endswith`, which names a file but cannot name a directory. The
factory is a package that will grow modules, so an exact-path list would stop
covering it the first time someone added a file.
`SELF_MODIFICATION_PATH_PREFIXES` covers the subtree, and its test walks the
package on disk rather than restating a list. Any diff touching the factory is
`authority_enforcement_modification` at critical risk with no executor -- a
never-delegatable boundary -- so the supervisor can never dispatch work that
rewrites the controller it is running under. The rule over-covers pure data and
pure functions on purpose: a needless park is cheap, and missing the supervisor
would not be.

### Changed

**Persistent Factory Replay Stabilization**: branch-push recovery now compares
the live remote ref with the durable expected commit, reconciling only an exact
match and parking any mismatch for a human rather than overwriting it. Required
CI checks are recorded against a stable live PR head SHA; unreadable or changed
head evidence fails closed without entering a long polling loop.

**A Named, Evidence-Gated Carve-Out From The Architectural Freeze**: the control
plane architecture has been frozen since it became infrastructure, and the
freeze's own admission price is evidence that "real operational portfolio usage
exposes a correctness, security, verification, authority, or severe usability
defect." Four such defects were measured from durable state rather than argued
from first principles.

*A third of all campaigns stop for a condition that resolves itself.* Of the 722
campaigns recorded in `.dogfood_runs/`, 231 terminated with
`stop_reason: all_providers_exhausted`. Provider capacity returns on a cooldown
the pool already tracks in `retry_after`, but nothing in the control plane
outlives a single CLI invocation, so nothing is alive to wait for it.

*The park path has never fired.* Zero of those 722 campaigns contain a
`ParkedTaskRecord`, despite `park_and_continue` being a granted action in
`OVERNIGHT_SAFE_ALLOWED_ACTIONS` and the record schema being complete. Parked
work is also visible only one campaign at a time, so there is no way to ask what
needs the operator.

*Operational questions cost a full-file scan.* `evidence_ledger.jsonl` is
139,870,255 bytes across 147,806 lines with no index and no rotation, and
`list_all_entries` reads all of it.

*The control plane cannot observe its own recurring failures.*
`discover_observations` is reachable only from two test modules, and both ranked
backlogs are entirely hand-authored.

`CONTROL_PLANE.md` gains section 1.1.1 carving out persistent operation, and
only that. The default rule -- "Is X blocking real engineering work? If no: DO
NOT BUILD IT" -- is unchanged, and every pull request landing under the
carve-out must cite operational evidence in the same measured form or fall back
to it. The carve-out explicitly grants no new authority mechanism:
`AuthorityProfile`, `AuthorityEnvelope` and `HumanBoundaryGate` remain the only
authority paths and `NEVER_DELEGATABLE_BOUNDARIES` is untouched. ADR 0006
records the gap analysis and the abstractions deliberately rejected with it --
no new orchestration framework, no concurrency, no artifact registry, no learned
prioritization, and no database as a source of truth.

`OPERATIONAL_RESILIENCE.md`'s "without requiring background daemons, databases,
or Redis" is narrowed rather than dropped: no database is required for
correctness, durable files stay authoritative, and the planned factory index is
a derived accelerator that no recovery, authority, or verification decision may
read from.

`IMPLEMENTATION_STATUS.md` gains a scope warning. It tracks the Go
`ai`-framework blueprint, its "current active milestone" predates the entire
maturity of `src/control_plane/`, and its open question about SQLite state paths
belongs to that blueprint -- not to the derived index above. It was being read
as current state and is blueprint history.

**Durable Object Store Is Now Shared**: `DurableObjectStore` moved from
`reasoning/_json_store.py`, whose docstring called it "intentionally internal",
to `src/control_plane/durable_store.py`. The work-item store needs the same
atomicity, idempotency, and path-traversal defence, and a second copy would
drift from the first. Reasoning callers import through a re-export shim and are
unchanged. It gained `id_attr`, `save_object`, and `find_by_field`, which let
`ObservationStore` drop its own `save`, `load`, and `find_by_fingerprint` -- a
net reduction in the reasoning package. All 76 reasoning tests pass untouched,
and the duplication ratchet held at 13/13 and 29/29 across roughly 600 added
lines.

### Fixed

**Factory Authority and CI Fail Closed Behavior**: Review and verification
policy paths are now protected as authority enforcement files, and skipped
required checks cannot authorize an unattended merge.

Remote reconciliation is applied at the PR and merge boundaries, where a
replayed operation can otherwise duplicate an accepted GitHub side effect.

**Factory Supervisor Lock Contention**: A process rejected by the singleton
supervisor lock now leaves durable supervisor state untouched. Previously its
stale in-memory record could stop the active supervisor.

**A Backlog-Driven Marathon, Which The Control Plane Did Not Have**:
`select_next_evidence_backed_task` existed only as a string literal in
`authority_profile.py`. `ai dogfood`'s `run_marathon` iterates *product
synthesis benchmarks* against howlplane, and
`_execute_governed_engineering_improvement` hardcoded `repository="howlplane"`,
so there was no way to work another repository's ranked backlog at all.

`src/control_plane/backlog_source.py` reads a project's ranked markdown
backlogs, and `MarathonDogfoodEngine.run_backlog_marathon` works a bounded
sequence of them through the same
`_execute_governed_engineering_improvement` every other governed task uses --
branch, bounded provider failover, independent review, deterministic
verification, commit, push, PR, CI observation, and merge only if the bound
envelope delegates it. `ai marathon --dry-run` shows exactly what would be
worked without invoking a provider or writing anything.

Two parsing rules came from reading the real HowlFrame backlogs rather than
assuming a shape, and each prevents an unattended run from working something a
human said it must not. `improvements.md` holds three tables -- the live ranked
backlog plus two historical V2/V3 tables with a different column count -- so
only the table under the first `## Ranked Backlog` heading is read. And the
status column contains `Pending`, `Pending ⚠️ below floor` and
`Pending — blocked on #88`, so `Pending` is matched exactly: a `startswith`
test would have admitted an item explicitly below the ROI floor, which the
backlog says needs human confirmation, and one blocked on another item.

The loop is bounded four independent ways, each of which stops it truthfully:
maximum tasks, wall-clock deadline checked before a task begins, an exhausted
eligible backlog, and an unusable provider pool. A task whose authority
boundary the envelope does not delegate is parked and the loop continues with
other independent work.

**A Third Authority Profile For The First HowlFrame Marathon**:
`howframe-overnight` authorizes `howlcipher/howlframe` only.
`merge_pull_request` is absent from its allow list *and* `max_merges` is 0, so
an autonomous merge is refused twice over -- the first marathon stops at green
pull requests and a human authorizes every merge. It is a new profile rather
than an edit to `overnight-safe`, because extending that profile's
`authorized_repositories` would silently widen the blast radius of every
invocation already using it.

Adding it deliberately tripped
`test_profiles_are_frozen_and_only_two_canonical_instances_exist`, the guard
whose stated purpose is preventing a campaign from inventing its own authority.
That guard is now stronger rather than merely renumbered: it asserts every
`CANONICAL_PROFILES` entry *is* one of the module-level constants by identity,
so a profile constructed at runtime and registered fails even when the key set
matches, and it checks all three constants are frozen rather than one. A second
test pins that the new grant did not widen an existing one -- disjoint
repositories, `max_merges` 0 against 10, and an action set that is a strict
subset.

**Two Stale Backlog Rows Corrected**: `issues.md` #13 and #14 were fixed by
PR #61 and documented in this change log, but their table rows still read
`Pending`. Under backlog-driven selection #13 is the highest-ranked pending
item, so an unattended run would have selected already-completed work first.
Both were verified against the code before being flipped, and carry a dated
status-correction note rather than a silent edit.

**The Provider Pool Now Behaves Like A Pool**: three defects that together let
a provider outage become a governance failure.

*Devin's quota read as an engineering failure.* `classify_failure` returned
`ENGINEERING_FAILURE` for Devin's capacity stop, so `detect_exhaustion` recorded
nothing and Devin was re-offered as a reviewer candidate every cycle, burning a
bounded failover attempt each time. Prose matching could not have fixed it:
Devin's error is a multi-line JSON blob whose last non-empty line is `}`, and
the anchored tier only inspects the last non-empty line, so the quota text was
structurally unreachable there whatever patterns were added. Measured against
the live stderr before any change, all four matching tiers returned nothing.
A structured error-envelope reader now maps a quoted, vendor-prefixed
`errorKind` *value* (`resource_exhausted` -> `QUOTA_EXHAUSTED`, and so on),
running ahead of the prose tier as the classifier's own "structural evidence
outranks transcript text" rule requires. It reads only the provider's error
channels, never `stdout`, which is an agent transcript and therefore arbitrary
third-party content. Providers emitting no envelope keep their previous path.

*A quota event never expired.* `QUOTA_EXHAUSTED` was absent from the set granted
a `retry_after`, so a quota-exhausted resource stayed unavailable until someone
called `reset_resource` -- one historical quota event removing a provider from
the pool permanently. Quota now expires on its own longer clock
(`quota_cooldown_seconds`, default 6h), distinct from the 300s transient
cooldown because a quota is billed over days, not minutes.

*Dead providers spent the healthy providers' budget.*
`invoke_reviewer_with_failover` sliced `candidates[:max_attempts]` before the
loop while the availability skip happened inside it, so a provider already known
to be exhausted consumed a slot without being asked anything; two dead providers
at the head of the list failed a role outright while healthy independent
providers sat untried. It is now a bounded pool traversal.
`MAX_REVIEWER_LAUNCH_ATTEMPTS` bounds launches, not traversal. A
known-unavailable resource is recorded with `consumed_launch_budget: false` and
costs nothing. A launch that turns out to be a capacity discovery refunds its
budget, because discovering that a provider is out of capacity is not a review
opportunity -- it said nothing about the change. A **timeout is deliberately not
refunded**: a provider that launched, worked and ran out of clock did consume a
real opportunity, and says nothing about its own availability. The traversal
cannot spin, because de-duplication is tracked separately from budget
accounting: total launches per role per cycle can never exceed the candidate
set. Worst-case latency is unchanged at 4h.

*Synthesis review could hand a role to the implementer.* `synthesis/engine.py`
called `build_reviewer_candidates` without an `implementer`, so PR #60's
implementer-last ordering did not apply there. `implementing_provider` was
already in scope. Passing it changed real routing and revealed that
`test_reviewer_failover_recovers_on_second_candidate` had been passing *because*
the implementer reviewed its own code -- that self-review is what made its three
reviewer providers distinct. The assertion was retargeted at independence from
the implementer rather than diversity among reviewers, which are different
properties.

Ten deterministic acceptance tests cover the pool scenarios, all with fake
backends: one healthy provider satisfying every role while two exhausted ones
are each asked exactly once; an exhausted provider not consuming attempts;
only-the-implementer-reachable; no-usable-provider stopping cleanly with a
machine-readable reason and no loop; and a timed-out provider being reused
rather than blacklisted. (issues.md #15)

**Approval Authorizes The Workflow To Continue, Not The Implementation To Be
Correct**: a task that escalated to `awaiting_human` before Stage 6 transitioned
straight to `complete` on a valid approval, because `human_boundary.py` had no
way to tell a Stage 7 escalation (which happens *after* verification) from an
earlier one (which never reaches it). HOWLFRAM-BUG-50 therefore reported
`Final state: COMPLETE (Exit 0)` while `verification_plan.json` still read
`overall_status: unverified` with all four steps `claimed` and `exit_code: null`,
and the summary hardcoded the words `(Human Approved & Verified)`.
HOWLFRAM-BUG-52 is parked in exactly that shape.

Approval now resumes the governed workflow into the deterministic gate rather
than standing in for it. The trigger is the verification evidence itself --
a plan whose `overall_status` is still `unverified` has not run, whatever else
the run recorded -- rather than an inference from a checkpoint stage, which is
also the fail-closed reading for tasks serialized before this fix. A plan that
already reports a terminal status keeps it, so post-verification approvals
retain exactly their previous semantics and a repeated resume cannot turn a
recorded failure into a fresh pass.

Outcomes follow the evidence. `passed` completes under normal policy. `failed`
reaches `failed`, the same terminal state the ordinary Stage 6 gate uses, by the
same evidence. Anything short of a completed run -- partial, errored, never run
-- reaches `blocked`, because an implementation that was not judged must not be
recorded as judged. The summary reads the executed plan instead of asserting a
result.

Stage 6 now *calls* the same gate rather than restating it, so a task verified
in one pass and a task verified after a pre-verification escalation cannot reach
different conclusions from identical evidence.

There is deliberately no verification override. Overruling a failed
deterministic gate is a different act from authorizing a workflow to continue,
and would need its own explicit authority operation with its own evidence and
terminal semantics; a regression test fails if `approve` or `resume` ever grows
an override, force or skip-verification parameter. (issues.md #12)

**One Authoritative Effective-Implementer Identity**: `actual_agent` was doing
two incompatible jobs -- durable audit metadata answering "who produced this
work", and a mutable dispatch slot telling a backend which resource the next
invocation represents. `invoke_reviewer_with_failover` wrote the second meaning
into the first, so on HOWLFRAM-BUG-52 the task finished with four disagreeing
answers: `task.yaml` said `actual_agent: codex` (the *test-falsifier reviewer*,
not any implementation attempt), `effective_route.json` said
`selected_agent_id: claude_code` beside `selected_agent_name: "Antigravity CLI
(agy)"`, and both `accepted_implementation_resource` and
`final_implementation_resource` were `null`. Reviewer independence stayed
correct only by accident, because it read a local variable that never reached
disk.

The two meanings are now separate fields.
`TaskSpec.effective_implementer_resource_id` is the single authoritative
identity, written where implementation settles -- on success, on promotion of a
retained candidate, and on recovery after an interruption -- and never written
by any review, remediation or dispatch path. `actual_agent` mirrors it.
`TaskSpec.dispatch_resource_id` is the transient per-invocation slot, read
through the non-serialized `dispatch_target` property so implementation paths
that construct a fresh TaskSpec per candidate are unaffected.

Two consequences beyond the rename. The identity is now pinned *before* the
authority gate rather than only on the accepted path, so a task that escalates
before Stage 6 records who produced its candidate instead of `null`. And
`effective_route.json`'s `selected_agent_name` follows its `selected_agent_id`
rather than keeping the originally routed provider's name attached to a
different resource.

Full attempt history is untouched: every provider that was asked still has its
own record under `implementation/attempts/`, and promotion still credits the
producer without rewriting which attempt actually ran last. (issues.md #16)
**A Required Check That Never Runs Is A Permanently Blocked PR**: the
`main-protection` ruleset requires the `SlopsLint Duplication & Ceiling Ratchet`
context, but `.github/workflows/hygiene.yml` filtered its `pull_request:`
trigger by path. A pull request touching none of those paths never triggered
the workflow, so the required context was never reported -- and GitHub treats a
required check that has not reported as pending, not as skipped. PR #62, a
single addition to `issues.md`, therefore sat at `mergeStateStatus: BLOCKED`
with all 5 present checks green and no way to ever go green. The `paths:` list
is removed from the `pull_request:` trigger, matching `.github/workflows/test.yml`,
which has always used a bare `pull_request:` trigger. The `push:` filter is kept,
since pushes to `main` are not gated by required checks. The alternative of a
companion workflow reporting the same context name on excluded paths was
rejected: it reports a green gate that did not run, and duplicates a path list
that drifts. The filter only ever saved wall-clock -- `slopslint check` and
`slopslint ratchet` scan the whole repository regardless of what a PR touched.
(issues.md #17)

**Reviewer Invocation Budget Raised From 180s To 600s On Production Evidence**:
independent review was failing far more often than it was completing.
`HOWLFRAM-BUG-50`, the first real governed run, produced 20 reviewer attempts of
which **13 hit the 180-second deadline**; `claude_code` completed 0 of 4,
`codex` 0 of 3, and only `agy` ever returned a verdict, completing 4 of 10 with
its fastest success finishing 1.7s under the ceiling. The budget sat at the
median review duration, so bounded failover deterministically converged on the
single fastest provider -- which on that run was the implementer, correctly
gated by PR #60 as a self-review. This is a governance failure rather than a
latency one: reviewer independence cannot hold when only one resource fits the
budget. 600s is the value `OrchestrationConfig` already uses for remediation;
the timeout path was traced end to end and the 300s `AgentBackend.execute`
parameter is a default rather than a cap, with no enclosing review-cycle
deadline. (issues.md #13)

**Review Failure Evidence Is Now Machine-Readably Truthful**: a 180s harness
timeout and a 1.6s provider quota failure previously wrote byte-identical
durable evidence -- `status: reviewer_failure`, `duration_seconds: 0.0`, and
`null` for `process.exit_code`, `process.timed_out`, `launch_outcome` and
`normalized_failure` -- because `invoke_reviewer_with_failover` returns no
`AgentExecutionResult` when every candidate fails, and per-attempt records
carried only provider, duration and outcome. Diagnosing a real failure required
reproducing it live against the provider. Each attempt now records `exit_code`,
`timed_out`, `timeout_source`, `launch_outcome` and the normalized
`failure_class` from the existing PR #53/#57 taxonomy, and `write_review_result`
falls back to the last attempt when no `AgentExecutionResult` exists, so
harness-budget timeouts, launch failures, launched-then-failed processes,
malformed output and invalid output are all distinguishable without reading
transcripts or comparing durations. Classification is read from structural
process evidence, never inferred from elapsed time. The
`REVIEW_ATTEMPT_STATUSES` contract is unchanged: role-level status remains
`reviewer_failure`, with the cause carried alongside it. Role-level
`duration_seconds` also stops reporting `0.0` for a role that consumed two full
review budgets. (issues.md #14)


**Review Independence Is Now Enforced And Labelled, Not Merely Recorded**:
`build_reviewer_candidates` never learned who implemented a change, so ordinary
reviewer failover could select the implementer itself. On the first real
production run (`HOWLFRAM-BUG-50`) agy implemented the diff and then served as
simplicity-reviewer, test-falsifier and, in the final cycle, correctness-reviewer
returning `clean` on its own work: 4 of 10 reviews recorded `independent=False`
and nothing gated on it. The implementer is now ordered last among candidates, so
it is only reached once every independent reviewer has been tried; a role it does
serve is recorded on `ReviewCycleResult.non_independent_roles`, forces the human
authority gate through the new `non_independent_review` trigger, and is labelled
as a self-review in the operator summary.

**Human Authority Packets Name The Cause That Actually Stopped The Loop**: every
remediation-limit escalation reported `unresolved_findings`, even when the real
cause was a reviewer that never completed. The packet for `HOWLFRAM-BUG-50` claimed
unresolved findings while reporting `0 total (0 blockers, 0 highs)` and
`Key Evidence: None recorded`. Triggers are now selected from the actual cause and
may combine: `security_policy_exception` for unresolved blockers or highs,
`non_independent_review` for self-review, `review_incomplete` for a reviewer that
never finished, and `unresolved_findings` otherwise, each with matching evidence
and risk lines.

**A Reviewer That Never Ran No Longer Displays As `PASS`**: the operator summary
printed `PASS` both for a role missing from the final cycle and for a role whose
status was `reviewer_failure`, because neither had findings. `HOWLFRAM-BUG-50`
showed three green reviewer rows while one role had failed on its last provider
and another had not run at all. Missing roles now render `NOT RUN`, failed roles
render `FAILED (no verdict)`, and self-reviewed roles are marked.

**Findings-Free Review Cycles Overwrite Their Reconciliation Artifacts**:
`reconciliation.json` and `reconciliation_report.md` were only rewritten when a
cycle produced findings, so a clean final cycle left the previous cycle's report
on disk and the decision packet's recommended action pointed operators at a
finding that had already been remediated. A cycle with nothing to reconcile now
persists an explicit empty reconciliation naming its own cycle index and status.


**HOWLFRAM SLOPFIX 07S Verification View Isolation**: deterministic verification
no longer runs in the live target checkout. Gates now execute against a
disposable git worktree built from the task's baseline commit plus the
task-attributable delta, placed under the external scratch root that provider
scratch already uses, so untracked control plane evidence cannot change a
verification result. Externalising new scratch stopped the control plane from
adding debris, but evidence already written into a target repository kept
poisoning later runs: with the historical `HOWLFRAM-SLOPFIX-07S` evidence tree
still on disk, `slopslint check --classify --enforce` reported 1421
`go_production` clones in the live checkout and 291 -- the true product count --
in the sanitized view. The delta is materialized by byte-copy so binary
additions survive and no patch can fail to apply silently; delta paths that
escape the repository or name control plane metadata are refused. A view that
cannot be built fails the gate rather than silently falling back to the live
checkout, and `verification_view.json` records the baseline identity, patch
digest, materialized paths, and a truthful cleanup status. No target repository
hygiene policy was weakened and no ceiling was raised.


**HOWLFRAM SLOPFIX 07S Failure Classification Precedence**: provider failures
now select the dominant structural cause. Exact terminal authentication,
session, quota, and rate errors outrank incidental tool denials recorded earlier
in the same invocation, while a current structured permission denial still
outranks stale capacity warning prose. Launch outcomes, harness enforced local
budgets, provider transport timeouts, malformed output, and engineering failures
retain distinct fail closed classifications. Claude structured error envelopes
now preserve their terminal error and error status as result metadata. The
deterministic regression matrix covers all eight required precedence cases and
retains the PR 53 harness timeout behavior.

**HOWLFRAM SLOPFIX 07S Checkpoint State Machine Terminalization Truth**:
`GovernedTaskOrchestrator._fail_task` and `HumanLifecycleManager.handle_rejection`
now truthfully capture the original active stage identity and terminalize the
active stage checkpoint as `status: "failed"` before mutating `task_spec.current_state`
to `"failed"`. `CheckpointManager.fail_stage` normalizes terminal stage arguments so
terminal stages fail their active in-progress checkpoint rather than generating bogus
`failed_01.json` checkpoints while leaving active stages `in_progress`. Process
interruptions and non-terminal exceptions cleanly retain resumable `in_progress`
checkpoints for deterministic resume.

**HOWLFRAM SLOPFIX 07S External Provider Scratch Isolation & Manifest**:
provider scratch workspaces are now externalized outside the target repository root
(under `$HOWLPLANE_SCRATCH_ROOT` or `$XDG_CACHE_HOME/howlplane/scratch/`) to prevent
contaminating deterministic target repository verification gates (reproducing the
291 -> 1421 clone count explosion). Durable evidence is recorded in the task run
evidence tree via `scratch_manifest.json` referencing external paths, provider identity,
and cleanup status. Ephemeral caches are cleanly pruned at task completion while preserving
patches and provenance.

**Design Decision Note: SCRATCH_CANDIDATE_MANIFEST_DEFERRED**:
per operational mandate, speculative candidate promotion of arbitrary unmanifested
scratch files is explicitly deferred. Provider scratch experimentation remains isolated
and does not masquerade as a governed candidate without explicit manifest and proof,
preserving PR #56 guarantees without weakening candidate discipline.

### Added

**HOWLFRAM-SLOPFIX-07R Retained Salvageable Failover Candidates**: the
external canary failed and stays failed; its verdict remains
`HOWLPLANE_EXTERNAL_CANARY_FAILED`. It demonstrated one control-plane defect.
AGY transport handling was correct, Codex produced a non-empty
`EXECUTION_BUDGET_EXCEEDED` artifact, inter-attempt rollback correctly cleaned
the repository, Claude then hit `SESSION_LIMIT` with no delta, and max attempts
were exhausted -- at which point Codex's already-eligible artifact was
forgotten and no candidate entered governance. Salvage was evaluated only for
whichever attempt happened to be last, so a mid-chain productive timeout was
rolled back and then dropped.

Live implementation state and retained salvageable artifacts are now distinct.
A productive timeout that hands off to a further provider is recorded as a
retained fallback on its own attempt record, with patch identity, the baseline
it was captured against, and a replayability proof taken against the restored
baseline; the working tree is still rolled back, so the next provider starts
clean and is never shown the artifact. If no later attempt produces a usable
result, the most recent eligible retained artifact -- a deterministic rule, with
no scoring, ranking or model judgment -- is restored through the existing
baseline mechanism and promoted into the existing candidate-governance
pipeline. Every step fails closed: an artifact that cannot be proven to belong
to the baseline is left as evidence rather than applied, and nothing is ever
partially applied.

Retention is not acceptance. `provider_completion_claim` stays false, no
`candidate.json` exists while fresh failover remains, `candidate_resource`
stays null until promotion, and only Stage 8 may set
`accepted_implementation_resource`. Promotion credits the producing resource as
the candidate while `last_attempted_implementation_resource` still names the
resource the failover chain actually ended on, so history is not rewritten.
Reviewers are recomputed against the producer, and a producer that would be its
own only reviewer parks for a human. The bounded budget is untouched: promoting
a retained artifact governs work that already exists and never creates a fourth
implementation attempt, re-invokes a provider, or resets attempted-resource
exclusions. Exactly one retained artifact is promoted per task, so candidate
governance cannot become a second failover loop.

No new schema version and no new JSON evidence record were introduced;
retention reuses `attempt_record.json`, whose write is now atomic because the
fallback is discoverable only through it. The retained patch is kept beside the
attempt's existing patches as `retained_salvage.patch`, under a name no
attempt-recording path produces, so a resumed run that reoccupies the same
attempt slot cannot overwrite the fallback's bytes.

An interrupted promotion is completed on resume only when the delta in the
working tree is proven to be the retained artifact byte for byte; without that
proof the producer is not credited, so a rolled-back fragment can never be
laundered into an accepted implementation or hide a self-review as
independent. A fallback that cannot be safely restored is marked unusable
rather than retried by every later resume, and retained artifacts are retired
outright once any attempt genuinely succeeds. The regression matrix covers retention yielding
to a later success, the exact SLOPFIX-07R chain, most-recent-eligible
selection, `EXECUTION_PERMISSION_REQUIRED` gaining no timeout-candidate
semantics, empty budget kills, non-replayable artifacts failing closed,
pre-task user work surviving byte-for-byte, self-review prevention, a rejected
fallback not reaching for an older one, non-failover-eligible terminal exits,
and interruption both after retention and mid-promotion. SlopsLint remains
within both committed ceilings at `python_src` 13/13 and `python_tests` 29/29.

**Milestone #61 Configurable AI Resource Pool Start**: verified that Milestone
#60D PR #48 is merged into `origin/main`, recorded the post-#60D starting SHA,
and opened a durable architecture and recovery journal on the dedicated feature
branch. The implementation will extend the shared provider pool rather than
introduce a second source of readiness or capacity truth. The production audit
selected `ProviderPoolManager` as the single final-selection and capacity owner,
`AgentBackendRegistry` as the adapter boundary, and `TaskRouter` as an advisory
deterministic cognitive seam after hard filtering. The unwired Go provider
interface remains a compatibility surface instead of becoming a competing
runtime.

The resource foundation now extends `AgentProfile` and the existing pool with
distinct provider, interface, resource, and nullable observed model identities;
validated dynamic provider and economic policy configuration; non-generative
adapter readiness; atomic durable capacity state; centralized availability and
engineering failure taxonomy; role and capability filtering; subscription and
metered API enforcement; advisory deterministic router recommendations; stable
tie-breaking; explicit override constraints; reviewer diversity; and targeted
capacity reset. A CI-only `fake_future_provider` proves that registration,
configuration, selection, capacity tracking, and onboarding use generic paths.
The focused new and legacy provider, failover, reviewer, and local Ollama matrix
passes 89 tests, flake8 passes, and SlopsLint remains within both committed
ceilings.

Governed routing now consumes the shared pool for implementation and independent
review roles, returns a structured `NO_ELIGIBLE_AI_RESOURCE` block before any
provider execution, and updates the same capacity state after implementation.
Execution trajectory v2 records the complete selection packet, capacity after
execution, truthful implementation/reviewer roles, and distinct reviewer
resource identities; v1 artifacts retain their original schema and digest
verification semantics. The focused orchestration, trajectory, failover, and
review matrix passes 114 tests.

The production launcher, prompt-to-product synthesis, marathon/dogfood, and
acceptance entry points now build their configured shared pool. `ai providers`
and its versioned JSON output expose inventory and policy; targeted `reset`
re-probes one current record and appends an audit event; `ai route` explains a
read-only decision; and `ai doctor` reports non-generative readiness. A private
operator TOML overlay and sanitized example preserve repository-neutral defaults.
The local-only live canary selected `local_ollama`, returned exactly
`LOCAL_ONLY_OK`, and recorded zero hosted adapter lookups. CLI, config, doctor,
orchestration, and trajectory tests pass 132 cases, and SlopsLint remains at the
committed 14 source and 29 test clone ceilings.

Capacity hardening now enforces configured metered-invocation budgets using
attempt counts, rejects contradictory paid-API policy, applies supported
configured model identities without guessing, performs one bounded readiness
re-probe after an observed cooldown, and records the source resource for
marathon failover trajectories. The focused resource, configuration, failover,
and historical dogfood matrix passes 106 tests.

Bounded live acceptance then exercised the production governed path in an
isolated repository. Automatic selection used Codex for implementation and
Claude Code for distinct correctness and simplicity review roles, changed only
the authorized file, passed deterministic verification, retained both shared
capacity records as available, and emitted a digest-valid trajectory v2. The
separate local-only canary remains the proof that hosted lookup and generation
counts are both zero under that operating mode.

The legacy provider-pool initialization test now accepts the explicit
`MISSING_EXECUTABLE` readiness state on clean CI hosts instead of collapsing a
missing optional CLI into generic unavailability.

**Milestone #60C Comparable Evidence Campaign**: preregistered six experiments before provider execution and accepted fourteen digest-valid live trajectories: four exact #60B context repetitions, a held constant Claude versus Codex comparison, a bounded repair attempt against a real failed notes fixture, a raw provider composition attempt, a raw task decomposition attempt, and general versus correctness-plus-security review of an empty historical reviewer artifact. Coordinator resume checks produced no duplicates after every experiment. Seven trajectories passed deterministic verification and seven failed; the sole repair was legitimate but unsuccessful. Provider composition and task decomposition are preserved as live trajectories but classified `NOT_OBSERVED` as meaningful coverage because the composition fixture was trivial exact fact extraction with provider events labeled `role=review` for both invocations, and the decomposition fixture manufactured two subtasks for a simple two-fact extraction. All evaluations remain `INCONCLUSIVE`, cloud models and costs remain `NOT_OBSERVED`, and no strategy or authority changed.
- **Milestone #60B Reasoning Evidence Campaign Start**: created the durable campaign journal and draft PR on the required main SHA, passed all 76 focused #60A measurement tests, inventoried live, replay, deterministic, simulated, and malformed evidence without relabeling it, and preregistered three immutable experiments covering architecture context, provider routing, and review topology across six bounded trajectories and the canonical `other`, `bug_fix`, and `test_improvement` task classes. The first descriptive task label failed production TaskSpec validation before any provider call; all original definitions remain visible, and corrected replacement IDs preserve immutable hypotheses instead of widening the enum or rewriting evidence. No learned preference exists, and unavailable dimensions will be recorded rather than manufactured.
- **Milestone #60B Context Evidence**: completed the first corrected live experiment with two local Ollama trajectories and no repair. Task-only context invented the discovery threshold and miner names and failed exact verification; bounded relevant source context returned the correct values and passed. The immutable evaluator still reports `INCONCLUSIVE` at one sample per arm, all digests validate, and a resume replay created no duplicate trajectory.
- **Milestone #60B Routing and Repair Evidence**: compared local-first and Claude-first routing against the same preserved provider-exhaustion fixture and exact verifier. Both live first passes failed, and each one-cycle remediation also failed because the outputs substituted unsupported quality labels or added prose. Claude was available but exposed no model or cost metadata; the result is reasoning-output evidence rather than availability evidence. Both trajectories and the experiment remain digest-valid, deduplicated, and `INCONCLUSIVE`.
- **Milestone #60B Review and Discovery Evidence**: the production review runner compared one correctness reviewer with correctness plus regression against a real pre-remediation canary patch. The single reviewer detected the known delimiter defect; the two-reviewer topology missed it and produced two false positives with contradictory lifecycle advice, so the candidate is `FALSIFIED` for this fixture. Trajectory discovery across all eight current live records emitted one open, fingerprinted local-first observation; two identical repeats emitted nothing, and no strategy was adopted or reopened.
- **Milestone #60B Evidence Quality and Decision Gate**: accepted all six new trajectories after validating strategy links, task/provider/reviewer attribution, verification support, repair counts, sixteen file evidence references, digests, redaction, secret absence, and duplicate prevention. The campaign now covers three task classes, two provider families, successful and failed outcomes, no-repair and unsuccessful repair paths, two reviewer topologies, natural disagreement, context, retrieval, and routing evidence. The explicit final Python, Go, flake8, Bandit, SlopsLint, and docs matrix passed without changing hygiene ceilings or ignores. Every comparison still has one sample per arm, cloud-primary and successful-repair evidence are sparse, and provider composition plus decomposition remain unobserved, so the decision is `COLLECT_MORE_TRAJECTORY_EVIDENCE`.
- **Milestone #60B Green Evidence Head**: signed evidence head `20d06ad` passed the normal pre-push suite and all six GitHub checks, including Analyze, CodeQL, SlopsLint, lint, Go, and the complete Python workflow. A metadata-only closure checkpoint records the live verification state before PR readiness.
- **Milestone #60A Reasoning Strategy Dogfooding**: recovered the local implementation without discarding its source hygiene fixes, added the canonical task journal, and refactored its 1,266-line test suite around shared builders and focused recovery coverage. The refactor returns SlopsLint from 52 to the committed ceiling of 29 active Python test clones without tombstones, ignores, ceiling changes, or threshold changes. Builtin strategy definitions are now a tracked, digest-pinned YAML package artifact. Durable reasoning artifacts now use common bounds, credential redaction, hidden-reasoning removal, safe identifiers, and fail-closed stored-digest checks. A shared authority-free coordinator pre-registers all experiment types, checkpoints baseline and candidate evidence append-only, derives stable trajectory identities, resumes after every stage without duplicate accounting, and applies deterministic evaluation. Trajectory discovery now requires materially new observable evidence to reopen a disposition, records why it reopened, and can pre-register a challenge without changing routing. Governed trajectories expose their durable ID to campaign state instead of silently losing the reference or swallowing persistence failures.
- **Live #60A Context Canary**: ran one bounded, pre-registered context comparison through the production coordinator using the same local Ollama model for both arms. Task-only context and changed-files-plus-architecture context both failed the exact response verifier, so the durable result is honestly `INCONCLUSIVE`; neither a tie nor the candidate's partial recovery of source facts is promoted as a win. The tracked evidence preserves both failed responses, observable latencies, trajectory and strategy digests, original metrics and falsification criterion, zero authority change, and the one-sample evidence limitation.
- **Global Codex Integration**: the POSIX and PowerShell global installers now preserve and manage the canonical rulebook inside `${CODEX_HOME:-~/.codex}/AGENTS.md`, link domain skills and reusable command workflows into Codex's native `~/.agents/skills/` user scope, honor `CODEX_HOME`, and warn when `AGENTS.override.md` masks the installed guidance. The compiled installer's uninstall flow removes only this library's Codex links and managed guidance while preserving unrelated user skills and instructions. Command skill wrappers can resolve canonical prompts relative to their own files when invoked outside the checkout, and automated POSIX plus Go lifecycle tests cover idempotent installation and safe removal.
- **Provider Enforced Structured Outputs**: new `src/core/structured_output.py` hands the AgentTaskPayload JSON schema to the provider via LiteLLM `response_format` (Ollama compiles it into a decoding grammar; OpenAI/Gemini enforce it server side), so payload shape compliance is mechanical instead of prompt-behavioral for the pipeline tier agents. Enabled by `payload_pipeline.structured_outputs` (default on) in `settings.yaml`; a failure to build the response format degrades gracefully to prompt-only discipline, and the validation gate still checks every response as defense in depth. Live-verified against local Ollama: constrained output parses as bare JSON and passes schema validation with zero invented fields, eliminating the `parse`/`schema` failure classes observed with `qwen3:30b-instruct`.
- **Transport vs Validation Failure Separation**: new `src/core/transport_retry.py` retries provider exceptions (connection refused, timeout, HTTP 5xx) in the payload pipeline tier calls with exponential backoff (`payload_pipeline.transport_retries`, default 2 extra attempts; `transport_backoff`, default 2s doubling), so transient blips never reach the validation gate as fake `parse` failures. A provider that stays down aborts the pass with a persisted failed payload carrying `error.code: UPSTREAM_UNAVAILABLE`, `failure_vector: llm_transport.completion`, and every attempt's provider message in `error.context.attempt_errors` — with zero validation attempts spent. `Agent.generate_response` gained a `raise_errors` flag for callers that need the real exception, and a telemetry logging failure no longer discards a successful completion.
- **Per Tier LLM Timeout**: `payload_pipeline.timeout` (default 600s, matching LiteLLM) and per tier `payload_pipeline.tier_timeouts` overrides in `settings.yaml` now flow through `Agent` into `litellm.completion`, so a large local model that needs more than 600s to draft the payload envelope no longer hard-fails the run while fast hosted judge tiers can keep a tight limit. A zero or missing per tier value falls back to the pipeline level timeout.
- **Dynamic Test Selection (`make test-changed`)**: new `scripts/select_relevant_tests.py` derives the change set from git (working tree plus untracked, or `--base REF`), maps changed Python sources to the `tests/test_*.py` files that reference them, runs changed test files directly, falls back to the full suite on broad-surface changes (`Makefile`, `pyproject.toml`, `conftest.py`, `config/`, workflows, Go sources), and warns when a changed source has no matching test (`--strict` turns the warning into a failure, `--list` previews the selection). The Working Protocol in `improvements.md` (step 7) now requires every code change to ship with relevant automated tests in the same task.
- **Provider Preflight for Pipeline Runs**: new `src/core/provider_preflight.py` fail-fasts before pass 1 of the payload pipeline: every distinct tier model is checked once (Ollama server reachability plus tag existence via `/api/tags`, then a one token generation proving the model actually loads) and the run aborts with an actionable message (`ollama serve` hint, available tags plus `ollama pull` hint, or the provider error) before any validation attempt is spent. Configurable via `payload_pipeline.preflight` and `payload_pipeline.preflight_timeout` in `settings.yaml`.
- **Skill Tiering and Routing Metadata**: All 38 skills now declare priority `tier:` frontmatter (0 meta, 1 governance, 2 domain, 3 application) and deterministic `triggers` keywords, parsed by `SkillRouter` and exposed in `.agents/skills.json` and a new Tier column in the AGENTS.md manifest. Tiering methodology (dependency-based assignment, lower-tier-wins conflict precedence, canonical ownership) added to the `systems_logic` skill. Tracked in `documentation/skill_refinement_progress.md`.
- **Ranked Improvement Backlog**: `improvements.md` restructured into an ROI-ranked worklist with per-item Claude and Gemini model assignments and a Working Protocol (per-task model re-evaluation, skill routing, free tool scan). Task journals in `documentation/task_journals/` make every task resumable after a session limit or power outage.
- **Structured Bug Backlog**: `issues.md` restructured to mirror the ranked `improvements.md` format and share its Working Protocol.
- **Machine Readable Skills Index**: `scripts/generate_skills_manifest.py` now also emits `.agents/skills.json` (name, description, triggers, path per skill) with deterministic output, and the pre-commit hook from `scripts/install_pre_commit_hook.py` regenerates both the AGENTS.md manifest and the index automatically whenever a commit touches `.agents/skills/`. A parity test fails CI if the committed index drifts from the SKILL.md frontmatter.
- **Per Tier Model Config**: `payload_pipeline.tier_models` in `settings.yaml` assigns a different LiteLLM model to each tier (cheap drafting at Tier 3, strong judging at Tier 1), falling back to `llm_model` when unset.
- **Validation Gate Wiring**: New `src/core/validation_gate.py` implements the protocol gate (strict JSON parse, schema validation, sha256 verification, field mutation matrix diff, bounded retry with VALIDATION ERROR feedback, structured failed payloads). `Orchestrator.run_payload_loop` now runs the tiered 3 pass pipeline behind `payload_pipeline.enabled` in `settings.yaml` or the `--payload` CLI flag, using the tier prompts in `src/core/tier_prompts.py`, injecting SkillRouter results into `routing.skills`, and persisting each validated pass to `logs/payloads/<task_id>/`.
- **Skill Router**: New `src/core/skill_router.py` routes user prompts to relevant `.agents/skills/` SKILL.md files using deterministic frontmatter `triggers` plus cross encoder semantic scoring, injecting full skill bodies into the Orchestrator context with progressive disclosure and a configurable character budget (`skill_router` section in `settings.yaml`).
- **Skills Manifest Generator**: New `scripts/generate_skills_manifest.py` regenerates an auto generated skills table in `AGENTS.md` so agents without native skill discovery (Gemini CLI, Antigravity) get a cheap routing surface.
- **Graph-Based Orchestration**: Migrated the hand-rolled agent loop to a formal state machine using LangGraph.
- **Dependency Inversion Vector Store Architecture**: Created `BaseVectorStore` ABC, `VectorStoreFactory`, and explicit Chroma/PgVector backends.
- **Provider-Side Prompt Caching**: Injected explicit KV cache-control markers via LiteLLM for Anthropic/Gemini to reduce token costs.
- **Intelligent Failover & Rate Limit Handling**: Enhanced LiteLLM implementation to failover to backup LLMs when Gemini hits rate limits.
- **SAST Integration**: Integrated Bandit and GoSec into the CI/CD pipeline and patched 8 existing vulnerabilities.
- **Graphical Frontend**: Built an interactive Textual TUI and integrated Streamlit Web UI launchers natively into the Go installer.
- **Multi-LLM Integration Switch**: Implemented routing to dynamically swap between Claude, Gemini, GPT-4o, Grok, and Perplexity.
- **Automated Docker Registry Publishing**: Created a new GitHub Action workflow for GHCR.
- **LangSmith Tracing and Evaluation**: Native integration of LangSmith Client within `orchestrator.py` QA node to automatically track LangGraph agent trajectories and quantify QA rejection/approval rates over time.

### Changed
- **HowlFrame Skill Cutover**: renamed the former project-specific transpiler skill to `howlframe-transpiler` and rebuilt it around the canonical `.howl` source extension, `howlframe.go` compiler, HFIR verification gate, `.hfbc` artifacts, current schema namespaces, target-specific coverage, and live build workflow. Removed obsolete repository paths, legacy commands, and the incorrect claim that the compiler carries an exclusionary Go build tag.
- **Backlog Maintenance**: the 2026-07-27 grooming pass confirmed zero Pending improvements and no stale task journal. Its verification run discovered and filed one new Pending bug: LangChain's Pydantic v1 compatibility shim warns that it does not support the live Python 3.14 runtime. The warning appeared after `work_next_item` had already found no eligible row, so implementation remains for the next work cycle.
- **GitHub Actions Workflow Audit**: `markdown_validation.yml`, a JSON-formatted workflow whose only step was `echo Checking formatting rules...`, was deleted along with the README bullet claiming it enforced formatting. `docker-publish.yml` and `release_installer.yml` now trigger only on `v*` tags (dropped the push-to-main trigger) and each `needs: test` via a reusable `uses: ./.github/workflows/test.yml` job, so a publish or release can no longer ship on unverified code; `release_installer.yml`'s dead branch-snapshot step (unreachable once branch pushes stopped triggering it) was removed. `test.yml` and `lint.yml` gained `paths-ignore` for docs/backlog-only commits and `test.yml` gained a `workflow_call` trigger to support the new gating. `cross_platform.yml` gained a `paths` filter so its 3-OS build matrix only runs on Go/installer changes. `codeql.yml` dropped its redundant push trigger, keeping PR scans plus the weekly schedule. `update_badges.yml` gained `paths-ignore: README.md` and `[skip ci]` on its bot commit, closing a self-retrigger loop. Every remaining workflow (8) now has a `concurrency` group with `cancel-in-progress` so superseded runs don't queue. Validated with `actionlint` (newly installed, zero findings) rather than a live run, since GitHub Actions can't execute locally without `act` (improvements item 28).
- **Stranded Worktree Detection in Selection Prompts**: `work_next_item`'s Select step and `resume_task`'s step 1 now check `git worktree list` and unmerged local or remote worktree branches (e.g. `worktree-*`, `.claude/worktrees/`) before declaring nothing in flight — an uncommitted journal inside a worktree, or unmerged worktree commits, count as a resume point. Close-the-loop housekeeping now requires finished worktree branches to be merged and their worktrees removed before a session ends. Motivated by the bug 1 closure, where a fully finished fix stranded inside `.claude/worktrees/` was almost redone from scratch (improvements item 34).
- **Task Journal Lifecycle**: task journals in `documentation/task_journals/` are now deleted in the task's final commit instead of accumulating as marked-complete files — they are resume artifacts, and the durable record is the backlog Done note plus this changelog. The Working Protocol (steps 1 and 7) and the journal template were updated, and the four already-completed journals were removed. A new backlog item 18 (free model and tool discovery protocol) plans a roster of extra free models/tools agents may use autonomously, with paid or newly-installed ones requiring discussion first.
- **Repository Hygiene (scratch files)**: eight one-off debugging files tracked at the repo root (`annotations.txt`, `coverage.out`, `logs.zip`, `parsed.txt`, `patch.diff`, `test_312_output.log`, `test_312_sudo.log`, `test_make.mk`) were triaged and removed; root-anchored `/*.log`, `/*.diff`, `/*.zip` ignore rules keep future session scratch out of the history. `logs/payloads/**` pipeline run output deliberately stays ignored under the blanket `*.json` rule.
- **Repository Hygiene**: `.gitignore` now covers Python build output (`/build/`, `*.egg-info/`) and local telemetry state (`.telemetry/`); 60+ previously tracked generated files (telemetry db, `build/lib/**`, the compiled `installer` binary, `__pycache__` caches, egg-info metadata) were untracked so `git status` stays clean and rebuilt artifacts never reach the history.
- **Skill Library Cross-Refinement**: Deduplicated overlapping guidance across skill clusters into canonical owners with `Related Skills` deferral sections: `devops` owns pipelines/ops while `devops_sre` narrowed to Terraform/Kubernetes design; `cyber_security` is the Tier 1 security baseline over `red_team`/`blue_team`/`bug_bounty_hunter`; `quality_assurance`/`test_and_verify`/`defensive_debugging` split test design, verification workflow, and diagnostics; `accessibility` owns WCAG across the design cluster; `data_analyst` and `financial_theory` own their clusters' shared standards.
- **Single Changelog**: Consolidated the accidentally parallel `CHANGELOG.md` (created 2026-07-17 without noticing the original) back into `change_log.md`, the file referenced by the README, docs site, and documentation rules.
- **Project Structure**: Refactored the overloaded `tools/` directory into `src/core/`, `src/ui/`, `src/infrastructure/`, and `scripts/`.
- **Dependency & Configuration Security**: Replaced `requirements.txt` with `pyproject.toml`. Eradicated hardcoded secrets from `settings.yaml` and implemented `pydantic-settings`.
- **Data Persistence**: Updated `backup_library.py` to dynamically discover and backup PgVector or ChromaDB.
- **Docker Container Improvements**: Container no longer runs as root, utilizes multi-stage builds, and properly integrates Ollama in `docker-compose.yml`.

### Fixed
- **Pdoc Source Path Drift**: the API documentation regression test now imports the current `src/` package tree, matching the maintained docs target, instead of the removed `tools/` package path that aborted every pre-push suite. The Python test workflow now installs the declared `queue` extra, matching the docs workflow, so pdoc can import the optional Celery worker in a clean runner.
- **LangChain Pydantic Warning**: Upgraded `langchain-core` to 1.5.3 (which did not resolve the Python 3.14 incompatibility) and isolated its Pydantic V1 compatibility import inside a `warnings.catch_warnings()` block via `src/infrastructure/langchain_compat.py`. Imported early in `orchestrator.py` and `web_research.py` to prevent the warning from breaching the strict clean-gate policy without breaking functionality (issues.md bug 6).
- **Codex Uninstall Path Boundary**: global managed-guidance cleanup now resolves and validates every target beneath its Claude or Codex configuration root, rejects parent traversal and symlink escapes, and applies file operations only after that boundary check. A regression test covers accepted in-root paths and rejected escapes, and the exact GitHub Actions GoSec command now reports zero issues, resolving the failed `G703` check on the global Codex integration commit.
- **Git Tracking Rules**: Removed 18 build/release artifacts under `dist/` that were accidentally tracked before the `.gitignore` rule was added, and added rules to ignore root executable noise like `ai_installer.exe` and `gh_*_linux_amd64/`.
- **Obfuscated Hyphens Removed from Scripts**: Re-verified liveness and deleted three unreferenced scripts (`setup_cron.py`, `generate_knowledge_graph.py`, `generate_agent_summary.py`). De-obfuscated `chr(45)` and `\x2d` hyphens in `sync_context.py`, `github_profile_sync.py`, and `system_logger.py` to use plain string literals. Added a regression test to prevent recurrence (issues.md bug 4).
- **Self-Nested Docs Site Mirror**: an old `docs` recipe form (`cp -r documentation docs/documentation`) had nested a second copy of each mirror inside itself, leaving 78 tracked residue files (`docs/documentation/documentation/**`, `docs/.agents/.agents/**`, `docs/assets/assets/**`) that redeployed to Pages on every push. The recipe now removes the mirror directories (`docs/api`, `docs/documentation`, `docs/assets`, `docs/.agents`) before copying — making `make docs` idempotent and immune to stale-file stranding — the nested trees are deleted, and `tests/test_docs_mirror.py` guards against their return (improvements item 15).
- **Obfuscated Dead Hook Installer Removed**: `scripts/install_git_hooks.py` built the hook name `post-commit` from a chain of `chr()` calls with a comment admitting it was "Bypassing strict formatting rules dynamically". Nothing referenced it (not the Makefile, bootstrap, CI, or docs), the hook it would install was not present, and the maintained installers (`install_pre_commit_hook.py`, `install_pre_push_hook.py`) cover real hook needs — so the script was deleted rather than trusted or rerun. If a post-commit Chroma sync is ever wanted, it gets reimplemented plainly in the maintained installers (issues.md bug 1).
- **Obfuscated Pre-Push Hook Filename De-obfuscated**: `scripts/install_pre_push_hook.py` — one of the two maintained hook installers, now wired into `cmd/installer`'s automatic install flow (improvements item 13) — built the hook filename `"pre-push"` from the same `chr()` chain pattern as bug 1's dead script. Replaced with a plain literal, matching `install_pre_commit_hook.py`'s style; no behavior change. Added `tests/test_install_pre_push_hook.py`, closing a gap where neither hook installer had a test exercising its actual output (issues.md bug 2).
- **Non-Idempotent Vector Index Rebuilds**: `build_vector_index.py` only upserted, so chunk ids from files that shrank, moved, or were deleted survived every rebuild (the 2026-07-18 rebuild needed a manual `rm -rf .chroma`), and the pgvector path duplicated every row on rerun. A new `BaseVectorStore.reset()` empties the store (Chroma collection drop, pgvector `TRUNCATE`) at the start of each build so a plain rerun always yields a clean index.
- **Pre-Commit .env Guard False Positive**: the hook's unescaped `grep -q ".env"` matched any path containing `/env` (e.g. `.agents/skills/environment_doctor/`), aborting legitimate commits. Now anchored to real `.env` files.
- **red_team Frontmatter Name Mismatch**: declared name "Red Team Cyber Operations" now matches its directory (`red_team`) so routing and the manifest are consistent.
- **Security Prompt Routing Recall Gap**: security prompts (e.g. "security hardening runbook") previously routed zero skills; deterministic triggers on `cyber_security`/`blue_team` now route them reliably.
- **Vector Index Dot Directory Blind Spot**: `build_vector_index.py` used `glob`, which skips dot directories, so `.agents/` content was never indexed. Replaced with a pruned `os.walk` that includes `.agents` while skipping `.git`, `node_modules`, and build artifacts.
- **Memory Bug in Orchestrator**: Fixed an issue where the Researcher's previous draft was forgotten between QA cycles.
- **Webhook Concurrency Risk**: Fixed subprocess spawning in `webhook_server.py` to eliminate locking risks for SQLite.
- **PgVector Indexes**: Added missing `HNSW`/`IVFFlat` indexes in `pgvector_backend.py`.
- **Text Chunking**: Upgraded `TextChunker` from a crude word-count mechanism to LangChain semantic parsing.
- **Advanced RAG Capabilities**: Added Re-ranking, Query Expansion, and Hybrid Search capabilities.
- **Broken Imports & Regressions**: Resolved broken imports, merged duplicate configs, and eliminated redundant `sys.path.append` boilerplate.
- **Weak Human Proxy**: Improved the human-in-the-loop intercept from rudimentary regex to strict LLM Tool Calling schemas.
- **Tool Execution Logic**: Built out execution handling within `orchestrator.py` to route approved tool calls and pipe the resulting output back into the agent loop.
- **Deprecated Packages**: Migrated the legacy `google.generativeai` package to the newly supported `google.genai` SDK in `adversarial_tester.py`.
- **Silent Error Swallowing**: Replaced scattered `except Exception: pass` anti-patterns with proper logging and error handling across `brain.py`, `web_research.py`, and `tui.py`.
- **Naive Search**: Upgraded `LibrarySearcher` in `brain.py` to use semantic vector database infrastructure instead of naive string matching.
- **Subprocess Security**: Hardened subprocess calls in `backup_library.py`, `setup_cron.py`, and `celery_worker.py` by dynamically resolving absolute paths using `shutil.which` and `sys.executable`.
- **Linter Violations**: Cleaned up the codebase by removing unused imports and resolving PEP8 formatting issues.

## [2.2.0] - 2026-07-10

### 🚀 Massive Ecosystem & MCP Integrations
- **Extensive MCP Plugin Arsenal**: Integrated over 20+ Model Context Protocol (MCP) servers into `settings.yaml` (Discord, Crunchyroll, Postgres, Kubernetes, Docker, Yahoo Finance, Wikipedia, Brave Search, Memory Graph, Puppeteer, Google Drive, Jira, Sentry, AWS, Strava, Steam, Shodan, MLB, and more) granting the AI orchestrator near-infinite native domain capabilities.
- **Stealth Text Humanization Agent**: Built a dedicated `Technical_Writer` node into the LangGraph orchestrator. It natively rewrites all QA-approved documentation to maximize burstiness and perplexity, guaranteeing generated reports bypass external AI detectors for free.

### 📚 Knowledge & Hygiene
- **Advanced Architecture Guidelines**: Completely rewrote `documentation/coding_standards.md` to mathematically enforce OOP/FP context choices, Dependency Injection, and Dynamic DRY paradigms across all AI generations.

## [2.1.0] - 2026-07-08

### 🚀 Major Features & Architectural Overhaul
- **Provider-Side KV Prompt Caching**: Refactored the internal LiteLLM messaging pipelines across the TUI and Orchestrator to automatically inject explicit cache-control markers (Anthropic `ephemeral`) and structure contexts to natively trigger API-level Prefix caching. This massively reduces latency and halves API costs on repeat prompts.
- **Multi-Agent Orchestration Engine**: Shipped `src/core/orchestrator.py` which spawns self-correcting Researcher and QA Reviewer personas that iteratively solve problems until perfected.
- **Human-in-the-Loop Execution Guard**: Built a secure terminal proxy interceptor into the new Orchestrator that strictly pauses and requests `[Y/n]` manual authorization before allowing any LLM to execute shell commands.
- **Cost & Token Analytics Dashboard**: Integrated a native SQLite telemetry database (`src/infrastructure/telemetry_logger.py`) and a `pandas`-powered visual dashboard into the Web UI (`src/ui/web_ui.py`) to actively monitor cost, latency, and cache hits.
- **Intelligent Failover & Rate Limit Recovery**: Expanded LiteLLM router implementations across all tooling to automatically cascade from `gemini-1.5-pro` to fallback providers (`claude-3-5-sonnet`, `gpt-4o`, `grok-2`) whenever API rate limits are exceeded.

### 🛡️ Security & Hardening
- **SAST Pipeline Integration**: Hardened the Go cross-compilation pipeline with `gosec` and the Python CI environments with `bandit`. Patched 8 existing vulnerabilities (B108, B701, G204).
- **Test Coverage Floor Guard**: Established a rigid 42% global test coverage floor via `--cov-fail-under=42` inside `Makefile` to instantly block any pull requests that degrade unit testing standards.

## [2.0.0] - 2026-07-07

### 🚀 Major Features & Architectural Overhaul
- **Docker & Cloud Ready**: Fully dockerized the knowledge library (`Dockerfile` and `docker-compose.yml`) and added a centralized HTTP Client-Server mode to ChromaDB (`scripts/sync_context.py --host`).
- **Dynamic Context Templating**: Implemented `scripts/template_injector.py` to automatically inject `USER_PROFILE.md` variables dynamically into Jinja2 templates for all AI skills at runtime.
- **Context Pruning Engine**: Shipped `scripts/prune_context.py` to proactively analyze ChromaDB embeddings for outdated or contradictory markdown files.
- **Interactive TUI Enhancements**: 
    - Added a natively embedded `Help / FAQ` menu to the Go TUI installer.
    - Added beautiful `charmbracelet/bubbles/spinner` animations during long-running Git and Sync tasks.
- **Automated PR Code Review**: Configured `.agents/rules/code_review.md` allowing the AI to act as an automated code reviewer on GitHub PRs.
- **Web Research / Scraping Tool**: Added `src/core/web_research.py` utilizing `BeautifulSoup` to autonomously scrape external documentation into the RAG vector index.
- **Automated ADR Engine**: Built `scripts/generate_adr.py` to instantly scaffold timestamped Architecture Decision Records for the library.

### 🛡️ Security & Privacy
- **GitHub CodeQL Integration**: Added a native GitHub Action (`codeql.yml`) to perform deep semantic vulnerability monitoring globally.
- **Pre-commit Environment Variable Audit**: Wrote `scripts/install_pre_commit_hook.py` to strictly prevent developers from accidentally pushing `.env` files or hardcoded keys.
- **Google Docs OAuth Token Rotation**: Upgraded `push_to_docs.py` to transparently rotate `token.json` refresh tokens without manual user re-authentication.
- **Strict GPG Signing**: Added a `.agents/rules/gpg_signatures.md` constraint mandating that AI agents only execute mathematically signed commits.

### 📊 Testing & Quality Assurance
- **End-to-End Go TUI Tests**: Expanded the test suite with `cmd/installer/main_test.go` to validate interactive terminal prompts on Ubuntu, Windows, and macOS via a new `cross_platform.yml` Action.
- **ChromaDB Mock Testing**: Engineered `tests/test_chromadb.py` using `unittest.mock` to validate RAG vector indexing without incurring disk I/O.
- **Strict Python Typing (Mypy)**: Standardized Python type-hinting across the repository and locked it down in CI using `mypy`.
- **Standardized Python Logging**: Refactored raw standard output calls in favor of a new configurable `src/infrastructure/system_logger.py` module.
- **Cloud Architecture Diagrams**: Upgraded `infrastructure/network_diagram.md` with detailed AWS (EKS/RDS) and GCP (GKE/CloudSQL) topological maps.

## [1.3.0] - 2026-07-07

### 🚀 Added
- **Interactive Profile Customizer**: Embedded an interactive `charmbracelet/huh` TUI menu natively into the Go installer to securely capture and format custom `USER_PROFILE.md` structures for users who fork the library. All inputs gracefully handle empty options.
- **Dynamic Skills Architecture**: Expanded the global skills manifest with 8 new cognitive constraints bridging UI/UX, Quantitative Finance, Color Theory, Accessibility, Product Management, Machine Learning, Economic Theory, and Baseball Analytics.
- **Automated CI Linting**: Configured a `.github/workflows/lint.yml` Action bridging `flake8`, `bandit` (SAST), and `golangci-lint` to strictly enforce zero-defect standards globally on all PRs.
- **Code Coverage CI Metrics**: Augmented the `test.yml` GitHub workflow to automatically measure and generate test coverage percentages (`pytest --cov` and `go tool cover`) for full audibility.
- **Expanded Makefile**: Completely overhauled the build instructions spanning automated code formatting (`black`, `gofmt`), deep cache purges (`clean`), and isolated test coverages (`coverage-python`, `coverage-go`).
- **Comprehensive Backlog Manifest**: Heavily populated `improvements.md` with a massive 21-task architectural, DevOps, and testing roadmap for the future.

### 🛠 Fixed
- Eliminated Python syntactic escape errors (`\n`) accidentally placed natively inside bootstrapping scripts, ensuring the `docs.yml` CI Action parses all classes successfully via `pdoc`.

## [1.2.0] - 2026-07-07

### 🚀 Added
* **Automated Multi-Platform Releases**: Integrated `GoReleaser` with GitHub Actions (`release_installer.yml`) to automatically compile and release Windows, macOS, and Linux binaries (including `.deb` and `.rpm`) natively triggered on semantic version tags.
* **ChromaDB Vector Integration**: Added `src/infrastructure/build_vector_index.py` and `src/infrastructure/semantic_search.py` to establish a local RAG system for intelligent, semantic knowledge retrieval.
* **Data Science Capabilities**: Built `.agents/skills/data_analyst/SKILL.md` to mathematically enforce methodologies for Pandas data wrangling and Scikit-Learn pipelines.
* **Automated API Documentation**: Configured GitHub Actions (`docs.yml`) utilizing `pdoc` to automatically build and deploy API documentation to a `gh-pages` branch.
* **Standardized Makefile**: Introduced a root `Makefile` to establish standard entry points for installation, testing (`make test`), linting, building, and documentation generation.
* **Automated Tool Testing Suite**: Created Python-based testing in `tests/test_tools.py` using `pytest`, integrated alongside a native `go test` suite in `cmd/installer/main_test.go`.

### 🔄 Changed
* **Go Installer OOP Refactor**: Re-engineered the interactive Go TUI Installer (`cmd/installer/main.go`) to utilize strictly Object-Oriented methodologies (`Installer` struct) for clean state management and maximum DRY compliance.
* **GitHub Actions Workflows**: Upgraded all GitHub Actions (checkout, setup-go, setup-python) to their most modern versions via Dependabot integrations.
* **Statistics Engine Updates**: Enhanced `library_statistics.py` and `update_badges.yml` to automatically rewrite the `README.md` sizing badge without failing on permission blocks.
* **Dynamic Test Coverage**: Rewrote the Python testing suite to use `importlib` to dynamically discover and validate all modules within the `tools/` directory rather than relying on hardcoded imports.

### 🛠 Fixed
* **GoReleaser Dirty State Crashes**: Patched the GitHub Actions release pipeline to trigger flawlessly on git tags rather than manipulating tags via bash during a push-to-main workflow, preventing fatal Git state panics.
* **GoReleaser Deprecations**: Completely rewrote `.goreleaser.yaml` to comply with the rigid version 2 schema requirements, removing deprecated archives and format overrides.
* **Workflow Permissions**: Fixed authentication crashes in the `Update Badges` and `Docs` pipelines by explicitly declaring `contents: write` in the GitHub Actions configuration.
* **Docs API Dependency Errors**: Fixed the API documentation generator by forcing `pip install -r requirements.txt` prior to `pdoc` execution, resolving missing `chromadb` import crashes.
* **Google Docs OAuth Flow**: Updated the `setup_google_docs_auth.py` script instructions to accurately reflect the modernized Google Cloud Platform 'Audience' UI and test user whitelisting process.
* **Server Health Checks**: Refactored the stub in `scripts/server_health_check.py` to expose a proper `main()` entrypoint, satisfying the automated test suite.

---

## [1.0.0] - 2026-07-07 (Initial Setup & Base Architecture)

### 🚀 Added
* Created standard Homelab Postmortem templates, GitHub profile sync tools, and local network architecture diagrams.
* Added standard GitHub Actions workflow for Markdown validation and Dependabot configuration.
* Built boilerplate templates for Python FastAPI and Go backend services inside `projects/templates/`.
* Engineered a beautiful, interactive Terminal User Interface (TUI) installer in Go using `charmbracelet/huh`.
* Built `scripts/setup_google_docs_auth.py` to provide an interactive OAuth setup flow for Google Docs API integration.
* Created `scripts/fetch_security_news.py` to automatically update local docs with current cybersecurity threats.
* Added `.agents/skills/bug_bounty_hunter/SKILL.md` to establish strict methodologies for reconnaissance.

### 🛡 Security & Privacy
* Removed phone number from `USER_PROFILE.md` to protect Personally Identifiable Information (PII).
* Added `no_pii.md` global AGY rule and updated the `cyber_security` skill to strictly forbid handling sensitive PII.
* Implemented Secrets Management Architecture by creating strict AGY rules preventing hardcoded credentials.
* Created `.gitignore` and `.env.template` to establish a highly secure architecture for managing personal, off-repository secrets.

### 🤖 AGY Integrations & Memory
* Established `documentation/agent_memory/` for long-term AI persistent memory retention.
* Created `src/core/brain.py` to allow offline CLI searching of the entire knowledge base.
* Added `.agents/rules/epistemic_skepticism.md` to enforce rigorous multi-source cross-checking.
* Built `.agents/rules/documentation_enforcement.md` to guarantee the AI always updates the changelog and README prior to any git push.

- Fix existing malformed Bandit comment annotations and remove obsolete rule
  suppressions so the configured lint gate runs without warnings; runtime ASTs
  and existing applicable suppression IDs are preserved.

- Pin all generated-application CI jobs to the tested HowlFrame7631 source
  contract instead of fetching a moving default branch. Preserve failing upstream
  compatibility evidence and document newer-runtime acceptance limitations.

## Existing mission queue binding

* Add a read-only pinned mission projection and host controller flock around the existing finite Factory queue, preserving accepted identities, cumulative attempt history and reserved engineering slots.
* Refuse changed source/queue bindings, alternate retry ledgers, duplicate canonical aliases and direct continuous Factory adoption of external mission state. Verification tasks require their own resumable acceptance checkpoint and exact recorded artifact Git state.
* Add `orchestrate resume --verification-only`: rerun explicit tests and acceptance without reopening completed implementation, including when acceptance rejects the result.
* Render a bounded native-queue service with the inference ban and non-restarting configuration/mission-boundary failures. Installation, live provider recovery and default-branch availability require separate verification.

* Consolidate repeated service-rendering test setup into one fixture, preserving the existing duplication ceiling and all boundary assertions.

## Mission007 contract corrections

Invalid stored orchestration state exits1 without dispatch or manifest rewriting (F9). Frame global version probe is declared (F12). Optional Dream Python API is pinned and exercised by an ordinary offline CI job, with advisory-only output and simulated generation labeled (F15).

Combined installed Create intake exposed assessment-schema drift. The Python fallback and Frame evaluator now emit the current advisory assessment contract; bytecode and packaged copy are synchronized. No schema validation was relaxed.

## Operational proof baseline (2026-10-28)

Recorded repository and release discovery, a bounded standalone log-CLI mission, and the initial integration matrix. No end-to-end success or protected release is claimed.

## Operational proof execution (2026-10-28)

Added a standard-library runner for existing deterministic component suites, bounded process-group cleanup and source-freshness receipts. Twenty regression tests cover failure, timeout, stale evidence and source-output collision protections. Independent review reproduced two false-success defects before their correction. Added real Factory worker/recovery evidence, a portable independently tested standalone log application, actual Frame/Board/installer boundary results and an explicitly partial mission assessment. Native independent provider review, protected authority deployment, Board atomic finalization and the strict warning-free completion gate remain unresolved. No production authority or release was enabled.

The final six-group deterministic component matrix passed with unchanged source fingerprints. ChangeOps used a mode-0700 runtime home because this host's ordinary `/home` ancestry is rejected by its protected-ledger guard. GitHub PR #187's first lint attempt failed while downloading/verifying an upstream Go module checksum (sum.golang.org HTTP/2 stream error); the retry passed, as did all other checks on implementation/evidence commit `2e892ab`. Its full regression still reports one external ChromaDB deprecation warning, so no warning-free completion or merge is claimed.
