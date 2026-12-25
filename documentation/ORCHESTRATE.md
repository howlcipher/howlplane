# Session orchestration

`howlplane orchestrate "Goal"` starts a session in the current Git worktree. `howl orchestrate` forwards to the same command. With an interactive terminal and no goal, the command asks eight questions. With a goal, defaults are Auto orchestrator, installed agents on AUTO, BALANCED routing, AUTO models, AUTO REROUTE, and PLAN + EXECUTE + INDEPENDENT AUDIT.

These are alternative invocations; resume requires an unfinished session in the chosen repository.

```bash
howlplane orchestrate "Update the parser" --repo /path/to/repo --orchestrator codex --claude-code RESERVED --strategy BALANCED --verify "go test ./..."
howlplane orchestrate "Update the parser" --heartbeat 25
howlplane orchestrate inspect --repo /path/to/repo --json
howlplane orchestrate resume --repo /path/to/repo
howlplane orchestrate resume --repo /path/to/repo --execution-budget implementation=600
howlplane orchestrate discard --repo /path/to/repo
```

The installed CLI binaries determine agent readiness. Cursor uses the Cursor Agent CLI (`agent -p "<prompt>" --output-format text --workspace <repo>`). AUTO pins a listed model only for AGY (`agy models`) and Devin (`devin models list`). Codex, Claude, and Cursor run on their configured CLI default with model identity `UNKNOWN` unless a named model is supplied and advertised by the CLI or confirmed by a prior successful invocation. `howlplane agents doctor` reports every CLI's advertised models without pinning them (see [AGENT_DOCTOR.md](AGENT_DOCTOR.md)). A named override has the form `--models implementation:cursor:model-id`. Ordered alternatives use `--fallbacks implementation:cursor:model-id,implementation:agy:model-id`. When no orchestrator is chosen (AUTO) and the strategy is not ECONOMY, Codex is tried first for implementation and remediation, with the rest of the order as fallbacks; an explicitly chosen orchestrator still implements first. In dogfood sessions Claude-implemented work converged under falsifying review in 1 of 4 sessions, Codex-implemented work in 6 of 6 (DOG-023). A RESERVED agent is never selected. Model exhaustion and agent unavailability are separate states. The session resolves the workspace trust policy (`--workspace-trust`, then `[workspace_trust] policy`, default `prepare`) and records it; under `bypass`, Cursor and Devin run in a never-seen worktree through their audited flags. An agent whose CLI would still meet a workspace trust prompt in the session's repository is skipped for that repository only, and a trust refusal during the session (`WORKSPACE_TRUST_REQUIRED`) checkpoints, reroutes, and bars that agent from the same workspace without marking it interactive-only. In `local_only` mode no hosted agent is dispatched. See [WORKSPACE_TRUST.md](WORKSPACE_TRUST.md).

AUTO routing also uses session-scoped capability evidence. An `EXECUTION_PERMISSION_REQUIRED` result marks only that backend's unattended-execution capability as unavailable for the current session, leaves unrelated capabilities unchanged, and excludes the backend from later unattended AUTO assignments. A new session starts with fresh capability evidence. Explicit orchestrator selection may override this AUTO exclusion with a terminal warning; RESERVED still takes precedence. Readiness checks use local CLI metadata and observed invocations rather than speculative model prompts. A session starts from the cached `agents doctor` evidence, if any, and never probes for it. Fresh evidence seeds unattended capability. A fresh "not logged in" result or an unexpired agent-wide quota or session limit makes the agent UNAVAILABLE. An unexpired model-scoped limit marks only that model EXHAUSTED. UNKNOWN never removes an agent. Real session outcomes are written back to that cache at the scope they prove, so a later session knows about them. Each assignment prints and records its observable selection evidence, for example `SELECT AGY for implementation: unattended verified · live smoke passed 8m ago · capacity UNKNOWN`.

Hard failures are recorded per agent and role before a replacement is chosen. `SESSION_LIMIT` marks that agent's capacity for the role `EXHAUSTED`; deterministic failures such as `ENGINEERING_FAILURE`, `NO_REPOSITORY_CHANGE`, or `EXECUTION_PERMISSION_REQUIRED` mark it `FAILED`. Either excludes the agent from that role with every model, including configured fallbacks and an explicitly selected orchestrator, while leaving it eligible for other roles. A complete Claude five-hour limit line with an unambiguous clock and IANA timezone resolves to a UTC reset within five hours of the observed stop. The attempt, role capacity, readiness cache, and limit report carry the reset. If a fresh invocation repeats that reset clock during the displayed minute, its expiry is the next minute. At or after that time, explicit `resume --claude-code AUTO` refreshes readiness and releases the matching elapsed exclusion if its evidence still applies. It also recognizes a historical `ENGINEERING_FAILURE` from the latest same-role revoked, nonzero, unchanged-repository attempt carrying that exact control line and matching capacity evidence. Attempt history remains intact. Weekly, daily, and limits without a resolvable reset retain their session exclusions. All other readiness, authority, timeout, and failure evidence continues to govern selection. Quota and rate limits still exhaust only the model that hit them, and a transient transport failure still gets one bounded retry. Candidates are recomputed after every failure, so the `REROUTE` target always names the next `ASSIGN`. When no eligible worker remains, the session checkpoints as `HANDOFF REQUIRED` (or `AUDIT BLOCKED` for review) and lists each excluded agent with its reason instead of cycling.

### Execution budget is not provider capacity

Every assignment runs under HowlPlane's own execution budget. That is a per-role wall-clock deadline: 300 seconds by default for planning and acceptance, and 600 seconds by default for implementation and review (justified by dogfooding: multi-file implementation tasks, and whole-change reviews measured at 97 to over 300 seconds, which cut off half of Cursor's real reviews at 300), with a hard maximum of 1800. AGY's `--print-timeout` is derived from the same deadline minus 15 seconds of headroom. Set the budget with `--execution-budget ROLE=SECONDS` or `--execution-budget SECONDS` (all roles), on a new session or on `resume`. Values outside 1 to 1800 are refused, never clamped. Raising every budget is not the default fix: prefer decomposing a goal that does not fit.

An `EXECUTION_BUDGET_EXCEEDED` result means only that this assignment did not finish in time. It is not quota, session, rate, or model exhaustion:

| Evidence | Recorded as | Scope |
| --- | --- | --- |
| Assignment hit the execution budget (harness kill or AGY's budget-derived print timeout) | Attempt `TIMED_OUT`, with `timeout_source`, `budget_derived`, and `partial_changes` | That exact assignment only |
| `QUOTA_EXHAUSTED`, `RATE_LIMITED` | Model `EXHAUSTED` | The model that hit it; the agent's other models stay eligible |
| `SESSION_LIMIT` | Model `EXHAUSTED` and role capacity `EXHAUSTED` | That agent for that role until eligible explicit reset recovery or the end of the session. Codex's "You've hit your usage limit ... try again at ..." is a session limit, never an authentication failure (DOG-039) |
| Any limit with an `UNKNOWN` model | Agent `UNAVAILABLE` | The agent until eligible explicit reset recovery or the end of the session |
| `MISSING_EXECUTABLE`, `AUTHENTICATION_REQUIRED`, `PROVIDER_UNAVAILABLE` | Agent `UNAVAILABLE` | The agent this session |
| `EXECUTION_PERMISSION_REQUIRED` | Unattended execution unavailable (interactive-only) | The agent this session |

After a timeout, the repository is checkpointed. Partial changes are recorded, and the next worker is told to inspect and continue them. Another worker is preferred for the same role. The timed-out agent stays eligible for other roles and other models, just behind other workers for this role. The same goal, constraints, role, agent, model, and budget never run again unchanged, including after `resume`. A retry needs a meaningful change: a different agent or model, a changed goal or constraints, a changed budget (`resume --execution-budget implementation=600`), or an explicit operator retry (`resume --retry-timeouts`, which clears the timeout ledger once and records that it did). When a stage runs out of workers after timeouts, the handoff and report include timeout guidance instead of claiming anything was exhausted.

Review and acceptance attempts keep a redacted excerpt (last 4000 characters) of the reviewer's or orchestrator's verdict as `verdict_excerpt` in the session manifest. `report` and `orchestrate` final output print it for every `AUDIT_FINDINGS_OR_UNCONFIRMED` or `ACCEPTANCE_REJECTED_OR_UNCONFIRMED` attempt, so the reason a session stopped is readable without opening the manifest.

The acceptance prompt includes the recorded verdicts of every independent review attempt, including reviewers that were superseded after reporting findings, so the orchestrator weighs the actual audit instead of rejecting for missing evidence.

Acceptance also receives the latest HowlPlane-run verification result for each command on the current tree, including its exit code and output tail. If no verification command ran, the prompt says so explicitly; a `git diff --check` result is identified as a diff check, not a test command (DOG-044).

A reviewer that exits successfully with no text is recorded as `AUDIT_NO_VERDICT`, a provider fault distinct from `AUDIT_FINDINGS_OR_UNCONFIRMED`. It is excluded from the review role like any failed reviewer, and acceptance is told it is not an unresolved audit finding.

An `EXECUTION_PERMISSION_REQUIRED` denial marks an agent interactive-only (for the session and in the readiness cache) only when it happens in a mutating role (`implementation`, `remediation`). A read-only role never holds a shell, so a denial there proves nothing about unattended editing. It excludes the agent from that role and reroutes. Nor does a denial in a mutating role whose only refused tool was a named Bash command HowlPlane never granted (for example a test command in a new repository that the plan did not name with `VERIFY_COMMAND:`, or re-running a test suite to validate existing work; the planned or `--verify` command is granted): that shows a missing grant, not an inability to edit unattended, so the agent is excluded from that role for this session only, a `PERMISSION` progress line names the refused commands, and the readiness cache is untouched (DOG-018). This holds whether or not the worker changed files: validating existing work correctly changes nothing, and requiring an edit first marked a proven Claude interactive-only in every repository (DOG-040). A refused edit tool, or any denial that names no command, still marks the agent interactive-only. The exclusion lasts only for the session, so an agent that repeatedly refuses unattended work can cost one attempt in each new session. To grant such commands, set `extra_allowed_bash` (see [AI_RESOURCE_POOL.md](AI_RESOURCE_POOL.md)). Claude's read-only roles are told to use only the Read, Grep, and Glob tools. An explicitly selected orchestrator that readiness evidence rules out fails with `ORCHESTRATOR_UNAVAILABLE` and the command that re-verifies it. A session verdict outranks a plain smoke, so `agents doctor --refresh` does not clear interactive-only; a live smoke in your repository does: `howlplane agents doctor --live --repo <path>`.

Cursor runs planning with `--mode plan` and review and acceptance with `--mode ask`. Both are read-only, but in print mode `plan` produced no text for a review, which showed up as repeated `AUDIT_NO_VERDICT` results.

**Read-only roles go only to CLIs that enforce them.** Planning, review, and acceptance must not change the repository. Codex runs them in its read-only sandbox, Claude gets only Read, Grep, and Glob, Cursor uses `plan`/`ask`, and Devin's `auto` mode auto-approves read-only tools only. AGY's `--mode plan` makes no such guarantee: as a reviewer it ran the project's CLI, used the network, and rewrote tracked files, so the session ended `BLOCKED` and lost a verified implementation (DOG-037). AUTO routing therefore skips AGY for those roles (`ROUTE AGY skipped: its CLI does not enforce read-only operation`); it still implements and remediates. An explicitly chosen AGY orchestrator still plans and accepts (explicit override) but never reviews. HowlPlane still checks every read-only attempt and blocks the session if one changed the repository. `howlplane work` applies the same rule to its named reviewer roles (`correctness-reviewer`, `test-falsifier` and the rest): each CLI runs them in its read-only mode, the pool excludes AGY and Gemini CLI from them (`READ_ONLY_NOT_ENFORCED`; HowlPlane launches Gemini with no read-only mode, issues.md #38), and a review attempt that changes the repository is discarded (issues.md #27).

**Network for workers is opt-in.** `--worker-network` (on a new session or `resume`) requests network access for implementation and remediation. For Codex, it adds `-c sandbox_workspace_write.network_access=true` to the `workspace-write` sandbox; without the flag, HowlPlane leaves Codex's default sandbox network policy in place (DOG-038). Read-only roles never receive the setting. The other CLIs apply their own network policies; HowlPlane does not change their network configuration.

A rejection judges one repository state. When the repository changes before `resume` (for example you fixed what the verdict named), review and acceptance exclusions that came from verdicts expire, the stale `audit` result is cleared, and the session is judged again after verification (pass `--verify`). If nothing changed, `resume` stops again with the same guidance. `orchestrate discard` starts over.

Only the session orchestrator accepts, with one exception: if the orchestrator is disqualified for a reason unrelated to the work (capability, availability, capacity, as when its own implementation attempt was denied permission), the next eligible agent takes over, with a `TAKEOVER` event, so the session cannot deadlock. A verdict from any agent is final until the repository changes: a rejection is never shopped to another agent (see DOG-007 recovery above).

**Review findings are reworked, not shopped.** When a reviewer returns real findings (non-empty text that is not `AUDIT_STATUS: CLEAN`), the findings go back to implementation, the work is re-verified, and review runs again. At most 2 rework rounds run (`Rework rounds: n of 2` in the report); if findings remain, the session ends `BLOCKED` with `AUDIT BLOCKED: review findings remain after 2 rework round(s)` and the verdict printed. The reviewer that reported findings stays eligible to re-review. A reviewer that returns nothing (`AUDIT_NO_VERDICT`) or times out is still replaced by another reviewer, since that is a provider fault rather than a finding. Acceptance sees findings from earlier rounds labelled as such, and so does the report: a verdict from an earlier round is printed as `Verdict from <agent> (review, AUDIT_FINDINGS_OR_UNCONFIRMED, rework round N: sent back to implementation and re-judged)`, so a COMPLETE session does not appear to have open findings (DOG-022). The implementer is asked to treat each finding as an example of a defect class: fix its root cause, check the other inputs and error paths the same code or documented claim covers, and add tests; patching only the cited instance let each review find the next instance of the same false promise until rework ran out (DOG-021). An implementer that judges every finding invalid may report `IMPLEMENTATION_STATUS: NO_CHANGE_REQUIRED` with reasons. An implementer that cannot finish reports `IMPLEMENTATION_STATUS: INCOMPLETE` with the reason: the attempt is recorded `IMPLEMENTATION_INCOMPLETE` (not success), its partial changes are kept, and the next implementer continues them; if none can, the session hands off and the report prints the stated reason (DOG-042). A reasoned acceptance rejection is handled the same way and shares the same 2-round budget: the reasons go to the implementer, the work is re-verified and re-reviewed, and the same orchestrator judges the changed repository with its earlier reasons in view. A rejection is never passed to another acceptor; once the rounds are spent, the session ends `HANDOFF REQUIRED` with the recovery steps above (DOG-016).

**What counts as a finding.** Reviewers classify each finding as BLOCKING (incorrect behavior, an unmet goal requirement, required behavior without working tests, a failing test, or false documentation or evidence) or NON-BLOCKING (hardening ideas, style, unlikely edge cases, residual risks). Only a BLOCKING finding produces `AUDIT_STATUS: FINDINGS` and a rework round; non-blocking notes stay in the review text, which acceptance reads. Without this split a falsifying reviewer always finds something new and rework never converges (DOG-013). The review prompt also carries the checks HowlPlane itself ran on the current tree (`git diff --check` and the verification command, with exit codes and output tails), so a reviewer without a shell does not report the test gate as unproven (DOG-014). The report prints a CLEAN review's text under `Review notes from <agent> (review, CLEAN):`, so its non-blocking notes stay visible after a finished session's manifest is removed (DOG-015).

**Workers know they are inside the workflow.** Every role is told it runs inside a HowlPlane session that itself performs planning, routing, review, and acceptance, and not to run `howl`/`howlplane` or read or copy HowlPlane state. The successful plan is kept (last 6000 characters, redacted) and given to implementation as the plan to follow and to review and acceptance as the workflow's decision record. Without this, an implementer re-ran `howlplane route` and copied the session manifest, lease token included, into the user's repository, and reviewers kept asking for workflow evidence (DOG-025).

**Verification command.** Without `--verify`, HowlPlane uses the repository's own test command as project discovery finds it (for example `bash scripts/test.sh`), runs it after each implementation, and reports `Verification command: ... (derived from the project's discovered test command)`. If discovery finds nothing, HowlPlane uses the test command the plan named on its `VERIFY_COMMAND:` line (for example `python3 -m unittest discover -s tests` in a new repository) and reports `(named by the plan (VERIFY_COMMAND))`, so reviewers still receive test evidence (DOG-019). When an explicit `--verify` replaces the plan's command, review and acceptance are told which command verifies the session and that the planned one was not run (DOG-041). If neither exists, a session that needs validation still stops and asks for an explicit `--verify`.

Quote a CLI verification command that has its own options:
`--verify "python3 -m pytest -q"` or `--verify="python3 -m pytest -q"`.
For new sessions and `resume`, a single value is split using POSIX shell
quoting rules, then executed as argv without a shell. There is no variable
expansion, wildcard expansion, piping, or redirection. Empty commands and
unbalanced quotes produce an `INVALID_VERIFICATION_COMMAND` error.
A dash-free command can stay unquoted (`--verify go test ./...`); multiple
values remain literal argv. Unquoted flags can be consumed as orchestrate
options; unknown flags such as `-m` exit 2 with a quoting hint (DOG-035).

An existing executable supplied as a single value is preserved literally,
including spaces in its path. Relative paths with a directory component are
checked against `--repo`; bare executable names are checked on `PATH`.
For a path that does not exist yet, or for a path followed by arguments,
preserve inner quotes: `--verify "'/opt/my tests/run.sh'"` or
`--verify "'/opt/my tests/run.sh' --fast"`. This also avoids ambiguity when a
single value could name an existing executable or describe a command.
Factory queue JSON uses literal argv arrays throughout, including retries:
`"verify": ["python3", "-m", "pytest", "-q"]` or
`"verify": ["/opt/my tests/run.sh"]`. Queue arrays are never shell-split.

Repeat `--verify` on start or `resume` to verify several CI layers in one
session, for example `--verify "python3 -m pytest -q" --verify "slopslint check --classify --enforce"`.
Each occurrence is normalized like a single `--verify` (including quoting rules,
existing executable paths, and `INVALID_VERIFICATION_COMMAND` errors on empty
values or unbalanced quotes). The commands run in the order given, all must
pass, and each command gets the full `--verify-timeout` limit. HowlPlane stops
at the first failure, records every command that ran, and sends a runnable
failure to rework within the rework budget (a command that cannot start hands
off directly, naming that command). A single quoted shell command such as
`--verify "bash -c 'a && b'"` also works. Factory queue `"verify"` stays a
single literal argv array.

Before running configured verification (including `--verification-only`
resume), HowlPlane compares the check commands in `.github/workflows/*.yml` and
`*.yaml` against the session's verification commands and records any checks
that look uncovered in `ci_coverage_gaps`, printing one `VERIFY` progress line
and a `CI checks not covered by verification:` line in the report when gaps
exist. Checks are known tools (for example `pytest`, `go test`, `make <target>`,
`slopslint`, `ruff`, `npm test`) and scripts whose file name contains `test`,
`check`, `lint` or `verify` (and not `install`), whether run through `bash`/`sh`, run directly
(`./scripts/test.sh`) or run by Python (`python3 tests/browser_test.py`).
A check counts as covered only when a verify command runs the same words in
the same order (`make test-fast` does not cover `make test`); a quoted
`bash -c "a && b"` script is read as the commands it runs, and a script path
matches with or without a leading `./`. Resuming with new `--verify` flags
recomputes the gaps. The matching is
heuristic and advisory only: it never blocks, changes
session status, or triggers rework. To cover a reported gap, add another
`--verify` on start; on `resume`, explicit `--verify` flags replace the
previous list, so repeat any existing commands you want to keep alongside the
new ones.
Changed commands at a review or acceptance checkpoint run before dispatch.
If the commands modify the repository, the session hands off at implementation
with previous review and acceptance evidence invalidated. An explicit resume
validates the changed tree and obtains a fresh review before acceptance.

Verification renews the persisted coordinator lease before starting any command
and periodically during long commands. If the initial renewal cannot establish
lease ownership, no verification command runs.

The verification command gets 300 seconds by default. A longer required gate,
such as a full regression suite, needs `--verify-timeout SECONDS` (1 to 3600,
refused rather than clamped outside that range), on a new session or on
`resume`. A command that overruns is stopped, recorded as exit 124, and treated
as a failed verification (DOG-036). This limit is separate from the per-role
`--execution-budget`.

### Session lifecycle and resumability

Orchestration sessions classify states into distinct lifecycle categories:

- **Successfully terminal:** `COMPLETE`, `COMPLETE WITH WARNINGS`. These represent finished sessions and cannot resume.
- **Paused / resumable:** `HANDOFF REQUIRED`, `INTERRUPTED`, and recoverable `BLOCKED` states (such as exhausted independent reviewers, worker timeouts, rate limits, or pending workspace trust repair). `HANDOFF REQUIRED` signifies that autonomous progress stopped safely because external intervention, repository repairs, or changed execution parameters are required. It does NOT mean the session record is dead.
- **Superseded:** `SUPERSEDED`. `orchestration.supersede` retires one resumable session in favor of replacement work, for example when a Factory queue task is edited into a new revision (see `FACTORY_QUEUE.md`). Unlike `discard`, it keeps the manifest and records the reason, the replacement, and the previous status. The session is no longer resumable and no longer owns its worktree. A session with a live coordinator lease is refused.
- **Truly terminal failures:** `SESSION_STATE_INVALID`, operator discard, or unrecoverable `BLOCKED` states (such as a read-only planning, review, or acceptance role mutating the repository). These fail closed and cannot resume.

Resuming a paused or handoff session re-acquires a coordinator lease, reconciles repository state against checkpoint evidence, applies updated execution parameters, and continues without restarting planning unless reconciliation demonstrates planning is invalidated:

```bash
howlplane orchestrate resume --repo /path/to/repo
howlplane orchestrate resume --repo /path/to/repo --execution-budget implementation=600
```

#### External repair and reconciliation

When a previous session paused at `HANDOFF REQUIRED` due to verification failures, a developer or external process may fix the repository directly. On resume:

1. HowlPlane detects the external changes since the checkpoint.
2. If the repository now passes configured deterministic verification, the session does not force an unneeded implementation worker to produce a fake change.
3. The session advances directly to independent audit, orchestrator acceptance, and completion.

#### Existing-WIP mode and NO_CHANGE_REQUIRED

When an orchestration goal explicitly targets existing uncommitted changes (such as `"Finalize and validate existing uncommitted work"`), an implementation worker that inspects the repository and verifies the existing code is correct may report `IMPLEMENTATION_STATUS: NO_CHANGE_REQUIRED`.

When backed by objective evidence (uncommitted repository changes exist and deterministic validation passes), HowlPlane records the outcome as `NO_CHANGE_REQUIRED` and advances to independent audit rather than cycling through other providers with `NO_REPOSITORY_CHANGE` failures. Ordinary requests on clean repositories fail closed.

#### Inspection and guidance

Both `howlplane orchestrate report` and `howlplane orchestrate inspect` explicitly report `Resumable: yes` or `Resumable: no`. Machine-readable `inspect --json` provides `"resumable": true` or `false` on each session object. CLI progress output never displays `RESUME howlplane orchestrate resume ...` unless the session is in a verified resumable state.

Session manifests live in `$XDG_STATE_HOME/howlplane/orchestrate` (or `~/.local/state/howlplane/orchestrate`). Files are mode 0600 in a mode 0700 directory and use atomic replacement. The manifest records a lease fence, assignments, failures, model states, capability and capacity evidence, Git evidence hashes, and validation results. It carries a `schema_version`. On resume, the manifest is normalized before use: a version 1 manifest (created before capability evidence existed) gains UNKNOWN capabilities and replays its recorded hard failures, never positive availability, and an agent it never recorded is UNAVAILABLE. A version 2 manifest recorded execution-budget stops as role capacity `EXHAUSTED`. Version 3 converts those into timed-out assignments at the 300-second budget every earlier session used. It then restores an agent that nothing else had degraded, and keeps all other capacity and capability evidence. A manifest that cannot be normalized without guessing is left untouched and reported as `SESSION_STATE_INVALID`. On resume, Git evidence is read again and overrides stale manifest claims. The same worktree cannot have overlapping active sessions; use a distinct Git worktree for another session. `inspect --json` includes retained terminal sessions.

The coordinator uses the existing HowlPlane execution backends and failure classifier. It asks independent reviewers to inspect without editing, checks `git diff --check`, and runs an explicit `--verify` command when supplied. The report records the verification actually run. If every worker fails, it returns `HANDOFF REQUIRED`; if independent review cannot finish, it returns `BLOCKED` with `AUDIT BLOCKED` evidence. Complete sessions remove runtime state unless `--retain-report` is requested.

During orchestration, HowlPlane prints a session summary, task-level phase and worker events, validation boundaries, failover decisions, and completion state to stderr. During otherwise silent work, the local supervisor prints a deterministic heartbeat every 30 seconds using known session state. Heartbeats never invoke an agent or model and consume no model quota. After five minutes without a worker state change, the output warns that the active session may be stalled without killing it.

Use `--heartbeat SECONDS` to change the quiet interval. Use `--no-progress` to suppress the session progress stream, or `--quiet` to print only the final report and errors. `inspect --json` remains machine-readable on stdout and does not include human progress chatter. Progress is line-based and has the same information in TTYs, redirected output, and ANSI-disabled terminals; color is not required. On Ctrl-C, the coordinator acknowledges the interruption, checkpoints state, and prints the supported resume command before returning status 130.
Recovered or partially changed work requires an explicit `--verify` command before the session can complete. A successful implementation also needs a clean independent audit and acceptance from the session orchestrator under the default policy.

## Agent invocation instructions

The same command can be invoked from Claude Code, Codex, or Cursor. In each agent, ask it to run `howlplane orchestrate "<goal>"` from the target Git repository, or use `howl orchestrate "<goal>"` when Howl is installed. Codex supports explicit `$skill-name` invocation and Cursor supports `/skill-name` for installed skills; these are agent interface conveniences, not separate orchestration cores. AGY and Devin can run the command through their supported CLI execution facilities. No slash command is required for them.
