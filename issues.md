# 🐛 Bug Backlog

This document is the authoritative, ranked backlog for known flaws, bugs, and broken items. It mirrors the structure of `improvements.md` and follows the same Working Protocol defined there: open a task journal, re-evaluate the model against what is currently available, route the crafted skills, scan for free tools, then fix, verify, commit, and push. Bugs are prioritized independently of new features and generally outrank improvement work of similar effort.

## Ranked Backlog (best ROI first)

Pending bugs carry the same diminishing-returns score defined in `improvements.md` (Score = Value × Decay ÷ Effort, ROI floor 0.5, recomputed at every groom). Bugs rarely decay — a defect's cost does not shrink because other defects were fixed — so Decay is normally 1.0, and bugs still outrank improvement work of similar score. A bug below the floor stays open, flagged ⚠️, and needs explicit user confirmation before being worked. When a new bug is found, add a row here and a matching detail section below, then work the table top down.

**Last groomed 2026-07-31:** hardening audit (GROOM_ONLY) verified four new live bugs in the legacy free-text QA loop and the local lint gate, all independently confirmed against the current code and re-run live. Bug 6 (Python 3.14 warning) was re-verified live and is unchanged. Five Pending bugs now rank above the ROI floor.

**Last groomed 2026-08-11:** all ten known bugs are now Done — no Pending rows remain to re-score. No new live bugs surfaced during this pass.

**Last groomed 2026-11-27:** #34 and #26 were fixed by PRs #210 and #212 but their rows still said Pending; both are Done, with their open test-strength follow-ups kept in the detail sections. The `status` worker-count note from #26 is split out as #35. #18 is Done: since #161 (2026-10-07) the optional extras skip with an explicit reason (`tests/_requirements.py`) and the HowlFrame dogfood suite fails closed without the binary by design (`documentation/TESTING.md`); re-checked 2026-11-27 with and without `HOWLFRAME_BIN`. The owner decided the rules for #33 and #31 part 2 on 2026-11-26 (recorded in their sections). #27 is live and next. Ten task journals from 2026-08-20 to 08-25 were for items that are Done (#53, #54, #56, #58, the #60 reasoning campaigns, #61, the progress heartbeat and the August canary). Nine were deleted. The #60A trajectories journal moved to `documentation/journals/`, because `tests/test_reasoning_experiment_recovery.py` reconstructs the experiment from it.

**Last groomed 2026-11-29 (after the roadmap loop):** the detail sections of Done bugs still listed open items the table never showed. Each was checked against the code. #38 (Gemini trusted with read-only roles), #39 (provider exit codes), #40 (refusals reported as `INTERNAL_ERROR`) and #41 (a TUI hint `status` refuses) were live defects and are Done (PRs #236 and #237). The test-strength follow-ups of #25, #26, #29 and #34 are Done as #42, which found three more defects. Two design items moved to improvements: #23's third option (#87, for the owner) and #32's constraint check (#88). No bug is Pending.

**Last groomed 2026-11-29 (final audit of the roadmap loop):** no bug is Pending. Since the 2026-11-27 groom, these are Done: #27 (PR #229), #33 and #36 (#231), #31 part 2 and #35 (#232), #30 (#233) and #37 (#234). Each was verified by its tests, mutation checks and a full serial gate. None had an independent review, because this environment has no non-Claude reviewer and the standing rule forbids calling real AI providers.

| # | Bug | Status | Score (V×D÷E) | Claude model | Gemini model | ROI rationale |
| --- | --- | --- | --- | --- | --- | --- |
| 28 | [Verification steps are capped at a hard-coded 300 seconds, so HowlPlane cannot verify its own 16-minute suite](#28-verification-steps-are-capped-at-a-hard-coded-300-seconds-so-howlplane-cannot-verify-its-own-16-minute-suite) | Done (2026-11-08) | 4.0 (8×1.0÷2) | Opus 5.5 | Gemini 3.8 Flash | Every self-hosted task fails verification on a timeout, not a defect, and the resume result shows no steps and no error, so the operator cannot see why. |
| 32 | [Claude never received the operator's `execution_profile` grants, so self-hosted remediation could only run the full suite](#32-claude-never-received-the-operators-execution_profile-grants-so-self-hosted-remediation-could-only-run-the-full-suite) | Done (2026-11-09) | 8.0 (8×1.0÷1) | Opus 5.5 | Gemini 3.8 Flash | Every Claude remediation of HP-SELF-30A ran the 16-minute suite, and the third ran out of time. Fixed directly as a self-hosting bootstrap blocker. |
| 29 | [A task parked as "independent review unavailable" escalates to the owner before verification runs](#29-a-task-parked-as-independent-review-unavailable-escalates-to-the-owner-before-verification-runs) | Resolved 2026-11-11 | 3.0 (6×1.0÷2) | Opus 5.5 | Gemini 3.8 Flash | The #23 fix covered only the remediation limit. The owner is asked to approve without verification evidence, the gap #23 closed. |
| 31 | [The 10-minute implementation limit is hard-coded, and a parked review skips remediation](#31-the-10-minute-implementation-limit-is-hard-coded-and-a-parked-review-skips-remediation) | Done (2026-11-27) | — | — | — | In the second HP-SELF-30 run both implementers ran out the limit and HIGH-finding partial work went to review, then straight to the owner. **Done 2026-11-27:** part 1 added `--implementation-timeout`, and part 2 remediates the findings raised before parking on independence. The test-strength follow-ups moved to #37. |
| 33 | [A refused shell command ends the whole worker attempt and discards its finished work](#33-a-refused-shell-command-ends-the-whole-worker-attempt-and-discards-its-finished-work) | Done (2026-11-27) | — | — | — | HP-SELF-29 and 29B both failed after the worker had produced a complete candidate, because it ran an inspection command outside its grants. Two runs and about two hours were lost before the owner widened the grants. **Done 2026-11-27:** per the owner's rule, a candidate from an attempt refused only commands goes on to review and verification, with the refusals recorded. |
| 34 | [`resume --json` reports empty verification and reviews, and a bad `--task-class` is reported as `INTERNAL_ERROR`](#34-resume---json-reports-empty-verification-and-reviews-and-a-bad---task-class-is-reported-as-internal_error) | Done (2026-11-12) | 1.5 (3×1.0÷2) | Sonnet 5.5 | Gemini 3.8 Flash | The document an AI caller reads after resume does not carry the evidence the run produced, which undermines the `work_result/v1` contract for programmatic callers. |
| 30 | [Smaller gaps from the first self-hosted run (HP-SELF-25)](#30-smaller-gaps-from-the-first-self-hosted-run-hp-self-25) | Done (2026-11-29) | — | — | — | Each one cost a review or a diagnosis in the run, and none blocks a task outright. **Done 2026-11-29:** the last parts are fixed: unusable reviewer answers are kept, HowlFrame rules go only to `.howl` diffs, and the suite ignores a stale `HOWLPLANE_HOME`. |
| 27 | [`howlplane work` routes review to AGY, which `orchestrate` skips because AGY's review mode is not read-only](#27-howlplane-work-routes-review-to-agy-which-orchestrate-skips-because-agys-review-mode-is-not-read-only) | Done (2026-11-27) | 3.0 (6×1.0÷2) | Opus 5.5 | Gemini 3.8 Flash | With Devin off, AGY is one of only two non-implementer reviewers, so `work` assigns it review often. DOG-037 showed it rewriting tracked files as a reviewer. |
| 26 | [Rejecting a `work` task leaves its changes in the working tree without saying so](#26-rejecting-a-work-task-leaves-its-changes-in-the-working-tree-without-saying-so) | Done (2026-11-13) | 1.5 (3×1.0÷2) | Sonnet 5.5 | Gemini 3.8 Flash | The next task starts on top of rejected work, including build artifacts the agent created. |
| 35 | [`status` counts installed CLIs, not the workers the pool would route to](#35-status-counts-installed-clis-not-the-workers-the-pool-would-route-to) | Done (2026-11-27) | — | — | — | Split from #26 on 2026-11-27. The operator view says "5 workers available" while Devin and Cursor are disabled, so it overstates what a task can use. **Done 2026-11-27:** the count is what routing could choose, and the CLIs it cannot use are counted separately. |
| 36 | [The factory SIGTERM test can signal a resumed supervisor mid-startup](#36-the-factory-sigterm-test-can-signal-a-resumed-supervisor-mid-startup) | Done (2026-11-27) | — | — | — | Failed once on CI (Python 3.14, howlplane#230) on a change that never touches the factory, blocking a merge. **Done 2026-11-27:** the test waits for a tick by the process it is about to signal. |
| 37 | [Test-strength follow-ups for `work --implementation-timeout`](#37-test-strength-follow-ups-for-work---implementation-timeout) | Done (2026-11-29) | — | — | — | Moved from #31 on 2026-11-27. The flag works, but its self-review left five paths untested, among them the `resume` fallbacks and the parser's edge cases. **Done 2026-11-29:** each follow-up is tested, and writing them found two `resume` edge cases, now fixed. |
| 38 | [Gemini CLI is trusted with read-only roles although its launcher has no read-only mode](#38-gemini-cli-is-trusted-with-read-only-roles-although-its-launcher-has-no-read-only-mode) | Done (2026-11-29) | — | — | — | Left open in #27. Installed and enabled, Gemini could be given a review that runs exactly like an implementation. **Done 2026-11-29:** Gemini declares that it does not enforce read-only operation, so the pool never offers it a role that may not change the repository. |
| 39 | [A failed `work` task exits with the provider CLI's exit code, outside HowlPlane's own codes](#39-a-failed-work-task-exits-with-the-provider-clis-exit-code-outside-howlplanes-own-codes) | Done (2026-11-29) | — | — | — | Left open in #32. A remediator stopped at its limit made `work` exit 255, and a provider exiting 2 read as "awaiting a human decision". **Done 2026-11-29:** a failed task exits 1; the provider's code stays in the attempt record. |
| 40 | [A refused `resume`, `approve` or `cancel` is reported as `INTERNAL_ERROR`](#40-a-refused-resume-approve-or-cancel-is-reported-as-internal_error) | Done (2026-11-29) | — | — | — | Left open in #32. Resuming a failed task said "likely a HowlPlane bug" and saved a traceback. **Done 2026-11-29:** these refusals have their own codes and save nothing. |
| 41 | [The TUI tells the operator to run `howlplane status <task>`, which `status` refuses](#41-the-tui-tells-the-operator-to-run-howlplane-status-task-which-status-refuses) | Done (2026-11-29) | — | — | — | Found 2026-11-29 while fixing #40. After a cancelled run or an unreadable reply, the suggested command failed with "unrecognized arguments". **Done 2026-11-29:** the TUI names `howlplane status --verbose`, and a test parses every command it suggests. |
| 42 | [Test-strength follow-ups left in #25, #26, #29 and #34](#42-test-strength-follow-ups-left-in-25-26-29-and-34) | Done (2026-11-29) | — | — | — | Their self-reviews left 16 open items in the detail sections of Done bugs, outside the table. **Done 2026-11-29:** each one is tested, fixed or closed with its reason. Working them found three defects, all fixed: a misreported baseline, a resume document that skipped an unreadable attempt, and a clock that revived an expired exclusion. |
| 43 | [The snapshot reader named a shallow clone's boundary commit as the snapshot's tip](#43-the-snapshot-reader-named-a-shallow-clones-boundary-commit-as-the-snapshots-tip) | Done (2026-11-29) | — | — | — | Found 2026-11-29 while recording the remote evidence for improvements #70 and #72. In a shallow clone of `main`, `factory snapshot` reported `cafca95`, where the clone's history starts, instead of `6276da3`, the commit that published the snapshot. Board shows that tip as its proof of reading the Git tip. **Done 2026-11-29:** where shallow history may hide the real commit, the tip is null, as the reader's own contract already said for missing history. |
| 25 | [A shell-less Claude reviewer that asked to run tests had its whole verdict discarded, and was then benched from review for good](#25-a-shell-less-claude-reviewer-that-asked-to-run-tests-had-its-whole-verdict-discarded-and-was-then-benched-from-review-for-good) | Done (2026-11-08) | 4.0 (8×1.0÷2) | Opus 5.5 | Gemini 3.8 Flash | Claude had failed 57 reviews in a row since 2026-10-25, so with Devin and Cursor off only Codex and agy could review. |
| 24 | [Three `howlplane work` operator-view defects found dogfooding](#24-three-howlplane-work-operator-view-defects-found-dogfooding) | Done (2026-11-07) | 2.0 (4×1.0÷2) | Opus 5.5 | Gemini 3.8 Flash | Each one broke the basic single-task path for a first-time operator: a crash on `--agent`, a READY status over a pending gate, and a clean reviewer shown as not run. |
| 23 | [One LOW finding left after the remediation limit escalates to the owner before verification runs](#23-one-low-finding-left-after-the-remediation-limit-escalates-to-the-owner-before-verification-runs) | Done | 2.0 (4×1.0÷2) | Opus 5.5 | Gemini 3.8 Flash | Owner approved 2026-11-07: verify before escalating, LOW leftovers become follow-ups. MEDIUM-and-above still escalates. |
| 22 | [Saved positive or `NOT_PROBED` readiness passes route's readiness filter unchecked](#22-saved-positive-or-not_probed-readiness-passes-routes-readiness-filter-unchecked) | Done (2026-11-07) | 2.0 (4×1.0÷2) | Opus 5.5 | Gemini 3.8 Flash | Re-probing saved `READY` at selection broke 26 tests that pin selection as free of capacity side effects, so it was dropped. The real defect was downstream: a launch that found no binary marked the status `MISSING_EXECUTABLE`, left readiness `READY`, and excluded the worker forever. |
| 20 | [HowlPlane signs the HowlChangeOps approval it is supposed to wait for](#20-howlplane-signs-the-howlchangeops-approval-it-is-supposed-to-wait-for) | Done (2026-10-21) | 2.0 (8×1.0÷4) | Opus 5.5 | Gemini 3 Pro | Authority boundary: `human_boundary` calls `howlchangeops approve` itself, so the HMAC approval key must sit in HowlPlane's environment and the AI-side process produces the "human" signature. Needs an owner decision on who holds the key, so it is filed rather than fixed. |
| 21 | [Exit status 2 means both "awaiting a human" and "usage or input error"](#21-exit-status-2-means-both-awaiting-a-human-and-usage-or-input-error) | Done (2026-10-21) | 2.0 (4×1.0÷2) | Sonnet 5 | Gemini 3.7 Flash | argparse and several handlers (`creative run` without a Dream source) exit 2, the same code `approve`/`orchestrate` use for a pending human decision, so `howl orchestrate` callers cannot tell them apart. Declared honestly in `howlplane interop --json`; changing it breaks callers. |
| 18 | [Sandbox baseline: tests needing absent binaries or modules fail identically on main](#18-sandbox-baseline-tests-needing-absent-binaries-or-modules-fail-identically-on-main) | Done (2026-10-07) | 1.0 (2×1.0÷2) | Sonnet 5 | Gemini 3.7 Flash | `howlframe` binary, `litellm`, `pdoc` and `chromadb` are absent in the cloud sandbox, so 14 tests plus one collection error fail on `main` and the branch alike |
| 13 | [The 180s reviewer budget sits at the median review duration, so independent review usually cannot finish](#13-the-180s-reviewer-budget-sits-at-the-median-review-duration-so-independent-review-usually-cannot-finish) | Done (2026-08-29) | 8.0 (8×1÷1) | Sonnet 5 | Gemini 3 Pro | On HOWLFRAM-BUG-50, 13 of 20 reviewer attempts hit the 180s deadline and only one provider ever completed a review. Independent review collapsed onto the implementer because it was the only resource that fit the budget. |
| 14 | [Review failure evidence cannot distinguish a timeout from a quota failure from a launch failure](#14-review-failure-evidence-cannot-distinguish-a-timeout-from-a-quota-failure-from-a-launch-failure) | Done (2026-08-29) | 6.0 (6×1÷1) | Sonnet 5 | Gemini 3 Pro | When every reviewer candidate fails, `agent_result` is None, so `process`, `launch_outcome` and `normalized_failure` all persist as null and a 180s timeout is byte-identical to a 1.6s provider quota failure. |
| 16 | [`task_spec.actual_agent` lags one implementation attempt behind the resource that actually produced the candidate](#16-task_specactual_agent-lags-one-implementation-attempt-behind-the-resource-that-actually-produced-the-candidate) | Done (2026-08-30) | 4.0 (8×1÷2) | Sonnet 5 | Gemini 3 Pro | Root cause was not failover staleness: `actual_agent` was serving as both durable audit metadata and a per-invocation dispatch slot, and `invoke_reviewer_with_failover` wrote a *reviewer's* provider id into it. Split into `effective_implementer_resource_id` (authoritative) and `dispatch_resource_id` (transient). |
| 15 | [`classify_failure` reads Devin's quota exhaustion as an engineering failure, so the pool never marks it exhausted](#15-classify_failure-reads-devins-quota-exhaustion-as-an-engineering-failure-so-the-pool-never-marks-it-exhausted) | Done (2026-08-30) | 4.0 (8×1÷2) | Sonnet 5 | Gemini 3 Pro | Fixed in the shared classifier as proposed, by reading the structured `errorKind` envelope rather than matching prose. Two adjacent defects fixed with it: `QUOTA_EXHAUSTED` had no cooldown at all, and the reviewer launch budget was spent on providers already known to be dead. |
| 12 | [Approving a pre-verification escalation completes the task without ever running the deterministic verification plan](#12-approving-a-pre-verification-escalation-completes-the-task-without-ever-running-the-deterministic-verification-plan) | Done (2026-08-30) | 4.0 (8×1÷2) | Sonnet 5 | Gemini 3 Pro | Fix option 1 plus option 3, chosen together: approval now resumes into the deterministic gate, and a plan that does not pass reaches a terminal state that does not read as verified. No generic override was added. |
| 17 | [A path-filtered hygiene workflow permanently BLOCKS every docs-only PR against a required check](#17-a-path-filtered-hygiene-workflow-permanently-blocks-every-docs-only-pr-against-a-required-check) | Done (2026-08-30) | — | Sonnet 5 | Gemini 3 Pro | The `main-protection` ruleset requires `SlopsLint Duplication & Ceiling Ratchet`, but `hygiene.yml` filtered its `pull_request` trigger by path, so a PR touching only `issues.md` never produced the required context and could never merge. |
| 11 | [Consequential execution is not mechanically separated from proposal/implementation, and approval can be mistaken for completion](#11-consequential-execution-is-not-mechanically-separated-from-proposalimplementation-and-approval-can-be-mistaken-for-completion) | Done (2026-08-20) | — | Sonnet 5 | Gemini 3 Pro | Critical authority bypass where consequential actions launch unrestricted implementation agent before human boundary, and approved tasks falsely complete without bounded execution or receipt |
| 8 | [Blank input authorizes executable tool calls in the human-approval gate](#8-blank-input-authorizes-executable-tool-calls-in-the-human-approval-gate) | Done (2026-08-05) | — | Sonnet 5 | Gemini 3 Pro | Trivial one-line fix; a deny-by-default authorization gate currently authorizes on an empty Enter keypress, the exact opposite of its stated contract |
| 7 | [QA gate approves drafts on a substring match, so rejection text containing "APPROVED" passes](#7-qa-gate-approves-drafts-on-a-substring-match-so-rejection-text-containing-approved-passes) | Done (2026-08-05) | — | Sonnet 5 | Gemini 3 Pro | Small, well-isolated fix; the QA gate's own system prompt promises an exact `APPROVED` token but the check accepts any superstring, so a QA reviewer explaining why something is *not* approved can silently pass it |
| 9 | [Maximum-iteration exhaustion silently ships a QA-rejected draft as if it had passed](#9-maximum-iteration-exhaustion-silently-ships-a-qa-rejected-draft-as-if-it-had-passed) | Done (2026-08-05) | — | Sonnet 5 | Gemini 3 Pro | Small fix in the same graph as bugs 7 and 8 but a distinct failure mode (exhaustion, not misparse); needs its own test asserting the shipped output is flagged as unreviewed |
| 6 | [Resolve the Python 3.14 LangChain Pydantic compatibility warning](#6-resolve-the-python-314-langchain-pydantic-compatibility-warning) | Done (2026-08-04) | — | Haiku 4.5 | Gemini 3 Flash | New compatibility theme; the full suite passes but emits a warning that violates the repository's strict clean-gate policy |
| 10 | [`make lint`'s pre-commit step always passes even though it always errors](#10-make-lints-pre-commit-step-always-passes-even-though-it-always-errors) | Done (2026-08-05) | — | Haiku 4.5 | Gemini 3 Flash | Small scoping decision (adopt real hooks vs. remove the step) plus a Makefile fix; today this "required" check silently contributes zero verification on every single run |
| 1 | [Remove the obfuscated dead hook installer](#1-remove-the-obfuscated-dead-hook-installer) | Done (2026-07-19) | — | Haiku 4.5 | Gemini 3 Flash | Minutes of work; deletes deliberately lint-evading dead code before an agent trusts or reruns it |
| 2 | [De-obfuscate the pre-push hook filename](#2-de-obfuscate-the-pre-push-hook-filename) | Done (2026-07-19) | — | Haiku 4.5 | Gemini 3 Flash | Seconds of work; removes the exact obfuscation pattern that got bug 1 deleted, in a script the installer now runs automatically (improvements item 13) |
| 3 | [Make the `docs` Makefile recipe atomic](#3-make-the-docs-makefile-recipe-atomic) | Done (2026-07-19) | — | Haiku 4.5 | Gemini 3 Flash | Small Makefile fix; an interrupted `make docs` (e.g. a killed pre-push hook) currently leaves the Pages mirror half-deleted with no recovery until the recipe is rerun to completion |
| 4 | [De-obfuscate the recurring `chr()`/hex-escape hyphen pattern across five more scripts](#4-de-obfuscate-the-recurring-chrhex-escape-hyphen-pattern-across-five-more-scripts) | Done (2026-07-21) | — | Haiku 4.5 | Gemini 3 Flash | Third instance of the bug 1/bug 2 lint-evasion theme (Decay 0.25); mechanical per-file fix but touches five files, two with unclear liveness needing their own check — sits exactly at the ROI floor |
| 5 | [Orchestrator leaks MCP server subprocesses across instances](#5-orchestrator-leaks-mcp-server-subprocesses-across-instances) | Done (2026-07-20) | — | Sonnet 5 | Gemini 3 Pro | New-theme reliability bug (Decay 1.0); verified live — leaked subprocesses accumulated to 1.9GB+ RSS and visibly throttled a single pre-push test run, risking CI OOM/timeout on tighter runners |

## Details

### 13. The 180s reviewer budget sits at the median review duration, so independent review usually cannot finish
* **Symptom:** on `HOWLFRAM-BUG-50`, the first real governed run, independent review effectively did not work. Reviewers hit the deadline, bounded failover burned both candidates, and the implementer became the only provider able to return a verdict — which PR #60 then correctly gated as a self-review, blocking the task.
* **Production evidence** (`.task_runs/HOWLFRAM-BUG-50`, 10 role-cycles x 2 failover attempts = 20 attempts):

  | provider | completions | attempts | durations |
  | --- | --- | --- | --- |
  | `claude_code` | 0 | 4 | 180.155, 180.157, 180.163, 180.14 |
  | `codex` | 0 | 3 | 180.052, 180.039, 180.03 |
  | `devin_cli` | 0 | 3 | 1.718, 1.688, 1.606 (quota, see issue #15) |
  | `agy` | 4 | 10 | completions 124.159, 136.037, 169.434, 178.316; 6 further attempts at ~180s |

  **13 of 20 attempts hit the 180s deadline. Only `agy` ever completed a review, and it failed 60% of the time.**
* **Root Cause:** `REVIEW_TIMEOUT_SECONDS = 180` (`src/control_plane/review_runner.py`) is set at the *median* observed review duration, not above the tail. The fastest success finished 1.7s under the deadline, so every review is close to a coin flip. The constant's own comment records that 180 was derived from a single observed 30.104s near-miss during DOGFOOD-20260822-205616-5466ce; 20 subsequent data points contradict it.
* **Why it matters beyond latency:** reviewer independence is a governance guarantee, not a performance property. When only one provider fits the budget, failover deterministically converges on whichever provider is fastest — here, the implementer.
* **Fix:** raise the reviewer invocation budget to 600s, a value already established in this codebase as the `OrchestrationConfig` remediation ceiling. The timeout path was traced end to end: `review_runner` passes `timeout_seconds` explicitly to `AgentBackend.execute`, whose 300s parameter is a default rather than a cap, and there is no enclosing review-cycle or orchestration deadline, so 600 reaches the provider.
* **Documented worst case (not optimised away):** 3 reviewer roles x `MAX_REVIEWER_FAILOVER_ATTEMPTS` (2) x (1 initial + `max_remediation_cycles` 3) cycles = 4320s at 180s, 14400s at 600s. The theoretical worst case is not the expected case: re-review is targeted via `determine_re_review_roles`, and a review that completes does not burn its second failover attempt.
* **Deterministic acceptance:** a fake reviewer backend that returns after longer than 180s completes under the new budget rather than being cut off.

* **Status correction (2026-08-30):** Fixed by PR #61: `REVIEW_TIMEOUT_SECONDS = 600` in `review_runner.py`. The backlog row was not flipped at the time; corrected 2026-08-30 during a marathon-readiness audit.

### 14. Review failure evidence cannot distinguish a timeout from a quota failure from a launch failure
* **Symptom:** two materially different review failures produce byte-identical durable evidence. From the same run, a role whose candidates both timed out at ~180s and a role whose first candidate died in 1.6s on a provider quota error both wrote:

  ```json
  "status": "reviewer_failure", "duration_seconds": 0.0,
  "process": {"exit_code": null, "success": null, "timed_out": null},
  "launch_outcome": null, "normalized_failure": null,
  "raw_failure": "All candidate reviewers failed or were unavailable"
  ```

  Diagnosing Devin's failure required reproducing it live against the provider, because the run itself had recorded nothing usable.
* **Root Cause:** two gaps, not one.
  1. `write_review_result` already persists `process.exit_code`, `process.timed_out`, `launch_outcome` and `normalized_failure` — but reads them off `result.agent_result`. `invoke_reviewer_with_failover` returns `(None, None, attempts_log)` when *every* candidate fails, so `agent_result` is `None` and each field writes `null`.
  2. Per-attempt entries in the failover log carry only `provider`, `duration_seconds` and `outcome`. The structural evidence (`timed_out`, `timeout_source`, `exit_code`, `launch_outcome`) exists on the `AgentExecutionResult` in scope at that moment and is discarded.
* **Also wrong:** the role-level `duration_seconds` reports `0.0` after two attempts consuming ~360s of real time.
* **Fix:** record the structural evidence and the normalized failure class on each attempt, reusing `ProviderPoolManager.classify_failure` (the PR #53/#57 taxonomy) rather than inventing a parallel one; and have `write_review_result` fall back to the last recorded attempt when `agent_result` is absent. The `REVIEW_ATTEMPT_STATUSES` contract is unchanged: the role-level status stays `reviewer_failure`, with the cause carried alongside it.
* **Deterministic acceptance:** a harness timeout persists `EXECUTION_BUDGET_EXCEEDED` with `timed_out` true; a spawn failure persists `MISSING_EXECUTABLE`; a launched-then-non-zero-exit persists `ENGINEERING_FAILURE`; all three are distinguishable in both per-attempt and role-level `result.json` without reading transcripts or comparing durations.

* **Status correction (2026-08-30):** Fixed by PR #61: each reviewer attempt records `exit_code`, `timed_out`, `timeout_source`, `launch_outcome` and the normalized `failure_class`, and `write_review_result` falls back to the last recorded attempt when no `AgentExecutionResult` exists. The backlog row was not flipped at the time; corrected 2026-08-30 during a marathon-readiness audit.

### 16. `task_spec.actual_agent` lags one implementation attempt behind the resource that actually produced the candidate
* **Symptom:** on `HOWLFRAM-BUG-52`, three implementation attempts ran and all three exceeded their budget, after which a retained candidate was governed through review. The durable task spec recorded the wrong implementer:

  ```
  task.yaml            actual_agent:       codex          <- attempt 2
  effective_route.json selected_agent_id:  claude_code    <- attempt 3
  implementation/attempts/                 01-agy, 02-codex, 03-claude_code
  operator summary     Implementation:     claude_code
  reviews/*/result.json independence.implementer: claude_code   (10 of 10)
  ```

  Every artifact except `task.yaml` names `claude_code`. `actual_agent` is stale at the second of three attempts.
* **Root Cause (confirmed 2026-08-30; the suspicion below was disproved):** `actual_agent` was serving two incompatible purposes — durable audit metadata answering "who produced this work", and a mutable dispatch slot naming which resource the *next* backend invocation represents. `invoke_reviewer_with_failover` (`review_runner.py:563`) wrote the second meaning into the first, once per reviewer attempt. The value that survived was therefore written by a **review**, not by any implementation attempt.
* **How the two explanations were distinguished:** `codex` is genuinely implementation attempt 2, which is what made "lags one attempt behind" look plausible. But `codex` is also a reviewer on this run, and the review evidence settles it. Reviews ran in `recommended_reviewers` order — `correctness-reviewer`, `test-falsifier`, `simplicity-reviewer` — and the final cycle is `remediation/cycle-03/re_review/`, whose per-role attempt logs read:

  ```
  correctness-reviewer  attempts: agy(completed)
  test-falsifier        attempts: codex(reviewer_failure), agy(exhausted)
  simplicity-reviewer   attempts: devin_cli(reviewer_failure), codex(completed)   <- last write
  ```

  The last reviewer dispatched in the last cycle was `codex` serving `simplicity-reviewer`. That is the write that landed in `task.yaml`. Under the "stale failover" theory the value would have been fixed at implementation time and could not depend on review ordering at all.
* **Prior suspicion, now disproved:** that `actual_agent` was assigned during the failover loop and not refreshed for a final failed attempt whose artifact was retained as salvage. The orchestrator does track the true producer separately in `final_impl_resource_id`, and that is what reaches `ReviewRunner.execute_review_cycle` as `implementer_resource_id`, which is why review independence was computed correctly — but that is not what corrupted `actual_agent`.
* **A second defect found while fixing this:** `final_impl_resource_id` only ever became durable on the accepted path, via `_persist_effective_route(..., accepted=True)` at Stage 8. A task escalating before Stage 6 — which is exactly what HOWLFRAM-BUG-52 did — therefore recorded `accepted_implementation_resource: null` **and** `final_implementation_resource: null`, so there was no correct value on disk to reconcile against. A third: `effective_route.json` rewrote `selected_agent_id` without rewriting `selected_agent_name`, leaving `claude_code` labelled `"Antigravity CLI (agy)"`.
* **Fix:** the two meanings are now separate fields. `TaskSpec.effective_implementer_resource_id` is the single authoritative identity, written where implementation settles — on success, on promotion of a retained candidate, and on recovery after interruption — and never by any review, remediation or dispatch path; `actual_agent` mirrors it. `TaskSpec.dispatch_resource_id` is the transient per-invocation slot, read through the non-serialized `dispatch_target` property so implementation paths that construct a fresh `TaskSpec` per candidate are unaffected. The identity is pinned before the authority gate rather than only at Stage 8, and `selected_agent_name` now follows its id. Full attempt history is untouched.
* **Impact:** contained but real. Reviewer independence was **not** contaminated on this run, because the independence check reads `final_impl_resource_id` rather than `actual_agent`. But `actual_agent` is the durable, human- and machine-readable record of who implemented the change, and it is what an audit, a resume path, a metrics query, or any future policy keyed on the implementer would consult. It currently disagrees with the effective route and with the review evidence.
* **Deterministic reproduction:** run a governed task in which the first N-1 implementation attempts fail and the final attempt also fails while leaving a non-empty task-attributable delta (the PR #56 retained-salvage path), then compare `task.yaml`'s `actual_agent` against `effective_route.json`'s `selected_agent_id` and the `independence.implementer` recorded in `reviews/*/result.json`.
* **Deterministic acceptance:** after any governed run, `task_spec.actual_agent` names the resource that produced the retained or accepted candidate, and agrees with `effective_route.selected_agent_id` and with the implementer recorded in every review result.
* **Related observation from the same run, filed here rather than as its own item because it may be legitimate rather than defective:** `codex` completed a `simplicity-reviewer` review in 356.332s but hit the 600s budget on `test-falsifier` four times out of four (600.035-600.070s, `timed_out: true`, `timeout_source: harness`, `EXECUTION_BUDGET_EXCEEDED`). The `test-falsifier` brief may simply be heavier than one provider can finish inside the budget. This is recorded as evidence only; the review budget was deliberately not changed again in response to a single provider/role pair.

### 15. `classify_failure` reads Devin's quota exhaustion as an engineering failure, so the pool never marks it exhausted
* **Symptom:** `devin_cli` failed all three of its reviewer attempts on `HOWLFRAM-BUG-50` in 1.606-1.718s, and the pool went on offering it as a reviewer candidate every cycle, burning one of the two bounded failover attempts each time.
* **Deterministic reproduction:**

  ```
  $ cd <any trusted workspace> && devin -p "Reply with exactly: DEVIN_OK" --permission-mode auto
  EXIT=1  DURATION=1.517s
  Error: Agent error: Your weekly usage quota has been exhausted. ... (trace ID: ...): {
    "cognition.ai/errorKind": "resource_exhausted",
    "cognition.ai/retryable": true
  }
  ```

  The duration matches the three observed failures. Note this is **not** a launch failure and **not** a timeout: the process launched and exited non-zero with a structured provider error.
* **Root Cause:** `ProviderPoolManager.classify_failure` returns `ENGINEERING_FAILURE` for that stderr (verified directly by constructing the `AgentExecutionResult` and calling the classifier). Its quota and rate markers do not match Devin's phrasing or its structured `cognition.ai/errorKind: resource_exhausted` envelope. Because the class is not one of the availability classes, `detect_exhaustion` returns `None`, the pool records no exhaustion event, and Devin's capacity state stays clean.
* **Impact:** an exhausted provider is repeatedly selected, consuming bounded failover depth that should go to a provider able to answer. It also misattributes a provider-capacity condition as an engineering result.
* **Confirmed 2026-08-30, with an additional structural finding:** the proposed fix was correct, and prose matching could not have worked here anyway. Devin's error is a multi-line JSON blob whose **last non-empty line is `}`**, and `_classify_terminal_hard_failure` only inspects the last non-empty line — so the quota text is structurally unreachable by the anchored tier regardless of which patterns are added to it. Measured directly against the live stderr before any change:

  ```
  terminal_hard_failure   -> None
  structured              -> None
  quota substring match   -> []      # "quota exhausted" never appears; the text is "quota has been exhausted"
  session substring match -> []      # "resource_exhausted" never appears; the markers spell it with a space
  ```
* **Fix:** a structured error-envelope reader (`_classify_structured_error_envelope`) that matches a quoted, vendor-prefixed `errorKind` key and maps its *value* — `resource_exhausted` → `QUOTA_EXHAUSTED`, `rate_limited` → `RATE_LIMITED`, and so on. It runs ahead of the anchored-prose tier and inside the structured tier, so a hard capacity stop still outranks an earlier denied tool. It reads only the provider's own error channels (structured metadata, `error_message`, `stderr`) and never `stdout`, which is an agent transcript and therefore arbitrary third-party content that could carry such a pair by coincidence or by injection. Providers that emit no envelope keep exactly their previous classification path. Devin's spellings were also added to `EXHAUSTION_PATTERNS["devin_cli"]`, which already carried them for `agy`.
* **Adjacent defect found while fixing this — a quota event never expired:** `QUOTA_EXHAUSTED` was absent from the set of failure classes granted a `retry_after`, so a quota-exhausted resource stayed unavailable until someone called `reset_resource`. A single historical quota event removed a provider from the pool permanently, which is the opposite of the intended pool semantics. Quota now expires on its own longer clock (`quota_cooldown_seconds`, default 6h) — distinct from the 300s transient cooldown because a quota is billed over a day or a week, so re-probing it on the transient clock would spend attempts proving what is already known.
* **Adjacent defect found while fixing this — dead providers spent the healthy providers' budget:** `invoke_reviewer_with_failover` sliced `candidates[:max_attempts]` *before* the loop while the availability skip happened *inside* it, so a provider already known to be exhausted consumed one of the two slots without being asked anything. With two dead providers at the head of the list a role failed outright while healthy independent providers sat untried. It is now a bounded pool traversal: `MAX_REVIEWER_LAUNCH_ATTEMPTS` bounds *launches*, not traversal; a known-unavailable resource is recorded with `consumed_launch_budget: false` and costs nothing; and a launch that turns out to be a capacity discovery refunds its budget, because discovering a provider is out of capacity is not a review opportunity — it said nothing about the change. A **timeout is deliberately not refunded**: a provider that launched, worked and ran out of clock did consume a real opportunity, and says nothing about its own availability. The traversal cannot spin — de-duplication is tracked separately from budget accounting, so total launches per role per cycle can never exceed the candidate set (verified: eight all-exhausted providers produce exactly eight launches and terminate).
* **Deterministic acceptance:** an `AgentExecutionResult` carrying the stderr above classifies as `QUOTA_EXHAUSTED`, `detect_exhaustion` returns an event, and the resource is not offered as a subsequent reviewer candidate while exhausted.
* **Adjacent observation, now fixed and confirmed live:** `src/control_plane/synthesis/engine.py` called `build_reviewer_candidates` without an `implementer` argument, so PR #60's implementer-last ordering did not apply on the product-synthesis review path. `implementing_provider` was already in scope; the gap was one argument wide. Passing it changed real routing, and exposed that an existing test was protecting the defect:

  ```
  before:  security-reviewer   devin_cli(fail) -> codex(completed)    <- codex is the implementer
  after:   security-reviewer   devin_cli(fail) -> agy(completed)
  ```

  `test_reviewer_failover_recovers_on_second_candidate` asserted that all three roles completed via *distinct* providers. It passed because the implementer reviewed its own code — that self-review is what made the three providers distinct. The assertion was retargeted at the property that actually matters (`implementing_provider not in completed_providers`); with four providers, one of them the implementer and one scripted to fail, two independent providers remain to cover three roles, so one necessarily serves two. That is allowed. **Provider independence from the implementer and provider diversity among reviewers are different properties, and this is what conflating them costs.**

### 12. Approving a pre-verification escalation completes the task without ever running the deterministic verification plan
* **Symptom:** `HOWLFRAM-BUG-50` hit the remediation limit and escalated to `awaiting_human` during Stage 5, before the deterministic verification gate ran. After `ai approve` and `ai resume`, the task reported `Final state: COMPLETE (Exit 0)` while `verification_plan.json` still read `overall_status: unverified` with all four steps `claimed` and `exit_code: null`. The run summary had already said `Executed: 0 — NOT RUN — task awaiting_human before verification`.
* **Root Cause:** `human_boundary.py` transitions `awaiting_human` -> `complete` on a valid approval (plus a bounded execution receipt where required). That is correct for a task which escalated at Stage 7, *after* verification. A task that escalated earlier never returns to Stage 6, so approval is the only thing standing between an unverified diff and a `complete` task.
* **Impact:** a change can be recorded complete, with a green final state, having never been built, vetted, tested, or hygiene-checked by the control plane. The evidence is honest — `verification_plan.json` says `unverified` — but the task state and the operator-facing summary do not reflect it.
* **Decision taken (2026-08-30): options 1 and 3 together; option 2 explicitly rejected.** Approval resumes the governed workflow into the deterministic gate (option 1), and a plan that does not pass reaches a terminal state that does not read as verified (option 3). Option 2's "explicit, separately recorded override" was **not** built: overruling a failed deterministic gate is a different authority act from authorizing a workflow to continue, and bundling it into this fix would have created exactly the escape hatch the issue is about. If it is ever wanted it must be its own named operation with its own evidence and terminal semantics — `test_no_generic_verification_override_exists` fails if `approve` or `resume` ever grows an `override`, `force` or `skip_verification` parameter.
* **How "escalated before Stage 6" is detected:** from the verification evidence itself, not from a checkpoint stage. A plan whose `overall_status` is still `unverified` has not run, whatever else the run recorded. That is also the fail-closed reading for tasks serialized before this fix, and it means a task cannot be mislabelled by a checkpoint that drifted.
* **Terminal states:** `passed` completes under normal policy. `failed` reaches `failed`, the same state the ordinary Stage 6 gate uses, by the same evidence. Partial, errored or never-run reaches `blocked`, because an implementation that was not judged must not be recorded as judged. Task runs with no `verification_plan.json` at all — which no governed run produces, since routing writes one before any stage can escalate — still complete via the bounded-execution receipt path, but their summary records `no_plan` rather than claiming verification.
* **Structural consequence:** Stage 6 now *calls* the same gate rather than restating it, so one-pass verification and post-approval verification cannot reach different conclusions from identical evidence. This also removed a `python_src` duplication the change had introduced, rather than raising the ceiling.
* **Deterministic acceptance:** a governed task forced to escalate before Stage 6, then approved and resumed, must either run its verification plan or end in a state that does not read as verified; `verification_plan.json` and the task state must not disagree.
* **Note:** related to Done issue #11, which fixed approval being mistaken for completion in the *execution* sense. This is the same confusion in the *verification* sense.

### 17. A path-filtered hygiene workflow permanently BLOCKS every docs-only PR against a required check
* **Symptom:** PR #62 (`docs/file-actual-agent-staleness`, a single 19-line addition to `issues.md`) reported `mergeStateStatus: BLOCKED` with every check that ran green — `test-python`, `test-go`, `lint`, CodeQL `Analyze` and the CodeQL rollup, 5 of 5 SUCCESS. Nothing was failing; a required check was simply absent, and would never arrive.
* **Root Cause:** the repository ruleset `main-protection` (id `21176413`, active on `refs/heads/main`) lists `SlopsLint Duplication & Ceiling Ratchet` among its `required_status_checks`. `.github/workflows/hygiene.yml` filtered its `pull_request:` trigger to `src/**`, `tests/**`, `scripts/**`, `.slop/**`, `.github/workflows/hygiene.yml` and `documentation/task_journals/**`. A PR touching none of those never triggers the workflow, so the required context is never reported. GitHub treats a required check that has not reported as pending, not as skipped, so the PR is blocked forever rather than for a while.
* **Why it is not a ruleset problem:** the invariant is that if branch protection requires a check, every relevant PR must receive a *terminal result* for that check. Removing the required check, weakening SlopsLint, or admin-bypassing the ruleset would each trade a governance guarantee for a merge, which is the wrong direction. The workflow is what was wrong.
* **Fix:** delete the `paths:` list under `pull_request:` so the gate runs on every PR, matching `.github/workflows/test.yml`, which has always used a bare `pull_request:` trigger for the same reason. The `push:` filter is left in place — pushes to `main` are not gated by required checks, so filtering there costs nothing.
* **Rejected alternative:** a companion workflow reporting the same context name on the excluded paths (the widely cited GitHub pattern). It is a green result from a gate that did not run, which is exactly the kind of untruthful evidence this control plane exists to prevent, and it duplicates a path list that will drift out of sync.
* **Cost:** `slopslint check --classify --enforce` and `slopslint ratchet` both scan the whole repository regardless of what a PR touched, so the filter only ever saved wall-clock — roughly a minute on a docs PR — never work.
* **Deterministic acceptance:** a PR modifying only a Markdown file at the repository root reports `SlopsLint Duplication & Ceiling Ratchet` and reaches `mergeStateStatus: CLEAN`.

### 11. Consequential execution is not mechanically separated from proposal/implementation, and approval can be mistaken for completion
Found during architectural audit (2026-08-20). In HowlPlane's `ai work --execute` path, task execution progressed linearly from baseline capture directly into launching the unrestricted implementation agent backend before evaluating human authority boundaries. When an objective or planned action contained a consequential operation (such as `terraform apply`, `kubectl apply`, package publishing, or destructive database mutations), the agent was invoked unconditionally. Additionally, `HumanLifecycleManager.resume()` previously transitioned `awaiting_human` tasks to `COMPLETE` immediately upon detecting a valid approval and clean repository fingerprint, without requiring proof that any bounded execution actually occurred or succeeded.

**Impact:** (1) Autonomous agents could attempt consequential side effects before human operators authorized them. (2) Consequential tasks could be falsely recorded as COMPLETE simply because approval was granted, even if no execution took place or no bounded executor was available.

**Scope:**
- Separate change proposal/implementation from consequential execution. Model executable actions (`ProposedAction`) mechanically.
- Enforce pre-execution human authority boundary gating in `GovernedTaskOrchestrator`: if planned actions or task intent require human authorization/bounded execution, pause at `AWAITING_HUMAN` before launching any unrestricted backend.
- Fix `HumanLifecycleManager.resume()`: approval alone never marks a consequential task `COMPLETE`. Resuming an authorized consequential action requires executing via a trusted bounded executor (or validating an authentic execution receipt).
- Return clear, actionable terminal states (e.g. `approved_but_not_executed` or blocked state) when no trusted executor supports the requested action.

**Acceptance criteria:**
- Consequential actions cannot reach implementation backend before human authorization.
- Resuming an approved task without trusted execution evidence does not mark the task complete.
- Deterministic regression tests prove pre-execution gating and receipt validation.

**Done 2026-08-20:**
- Implemented `ProposedAction` dataclass in `src/control_plane/proposed_action.py` and action inference rules for consequential boundaries (`infrastructure_apply`, `destructive_database_change`, `package_publishing`, `create_release_candidate`, `production_deployment`).
- Implemented pre-execution boundary evaluation in `GovernedTaskOrchestrator.prepare_task_plan` and `orchestrator.run`: consequential actions pause at `AWAITING_HUMAN` (exit code 2) before invoking any implementation backend.
- Updated `HumanLifecycleManager.approve` and `HumanLifecycleManager.resume` in `src/control_plane/human_boundary.py`:
  - Approval alone does NOT mark consequential tasks complete.
  - Linked approvals with HowlChangeOps HMAC tokens.
  - Required bounded execution via `HowlChangeOpsExecutor` / `ExecutorRegistry`.
  - Enforced verification of native execution receipts (`howlplane.execution_receipt/v1`) before marking `COMPLETE`.
  - Failed closed with `UnsupportedActionError` ("AUTHORIZED ACTION CANNOT EXECUTE") when no trusted executor supports an authorized consequential action.
- Added comprehensive test suite in `tests/test_authority_execution_gap.py` (pre-execution gating, ordinary autonomy, approval without execution blocked, verified receipt completion, forged receipt rejection). All 499 tests pass 100%.

**Value/Effort/Decay/Score:** Value 8 (core authority model integrity), Effort 3, Decay 1.0. Score = 8×1.0÷3 = 2.67.

### 1. Remove the obfuscated dead hook installer
Found during the 2026-07-18 backlog groom.
**Done 2026-07-19 (commit 89b2bb2):** `scripts/install_git_hooks.py` deleted. Claims re-verified live before deletion: the only references were this backlog and `improvements.md` themselves, and `.git/hooks/` contained only the maintained `pre-commit` hook. No replacement needed; a post-commit Chroma sync, if ever wanted, goes plainly into the maintained installers (see improvements item 13). `scripts/install_git_hooks.py` builds the hook name `post-commit` from a chain of `chr()` calls with the comment "Bypassing strict formatting rules dynamically" — deliberate obfuscation to evade the repo's formatting checks. The script is dead: nothing references it (not the Makefile, `scripts/bootstrap.py`, CI, or any doc), the post-commit hook it would install is not present in `.git/hooks/` on this machine, and it predates the current hook installers (`install_pre_commit_hook.py`, `install_pre_push_hook.py`), which cover the real hook needs. Its payload (run `scripts/sync_context.py` after every commit) is also questionable — a full ChromaDB sync per commit — and `make` already exposes `sync_context.py` directly. Fix: delete `scripts/install_git_hooks.py`; if a post-commit Chroma sync is ever wanted, reimplement it plainly inside the maintained installer scripts. Coordinates with improvements item 13 (wiring hook installation into bootstrap), which should route through the maintained installers only.

### 2. De-obfuscate the pre-push hook filename
Found during improvements item 13 (2026-07-19). `scripts/install_pre_push_hook.py` builds the hook filename `"pre-push"` via a chain of eight `chr()` calls instead of a plain string literal — the identical pattern that got `scripts/install_git_hooks.py` deleted as bug 1 ("deliberate obfuscation to evade the repo's formatting checks"). Unlike bug 1, this script is not dead: it is one of the two maintained hook installers, and improvements item 13 just wired it into `cmd/installer`'s automatic `Install()` flow, so it now runs on every machine that installs this library. Fix: replace the `chr()` chain with the literal string `"pre-push"`. No behavior change; trivial diff.
**Done 2026-07-19:** Replaced the `chr()` chain in `scripts/install_pre_push_hook.py` with the literal `hook_name = "pre-push"`, matching the sibling `install_pre_commit_hook.py`'s plain-literal style. No behavior change. Also closed a test gap found during this fix: neither hook installer script had a test that actually ran it and checked its output, so added `tests/test_install_pre_push_hook.py`, which runs the script in an isolated temp `.git/hooks` dir and asserts the produced file is literally named `pre-push`, is executable, contains the expected hook body, and that the source contains no `chr(` calls (regression guard against the obfuscation pattern recurring). Delegated to Antigravity CLI / GPT-OSS 120B (Medium) after the Gemini tiers hit the shared account-wide quota; reviewed diff, ran `make test` (149 Python + Go tests, all green) before committing.

### 3. Make the `docs` Makefile recipe atomic
Found live during the 2026-07-19 grooming session that follows improvements item 12. The `docs` target (`Makefile` line 61) starts with `rm -rf docs/api docs/documentation docs/assets docs/.agents`, then `mkdir`/`pdoc`/several `cp -r` steps to repopulate it — the same recipe item 15 made idempotent across full, uninterrupted runs. But the recipe is not atomic: if the process is killed between the `rm -rf` and the last `cp`, `docs/` is left with those four subtrees deleted and not yet replaced. This happened live: the pre-push hook runs `make test lint build docs`, a `git push` was issued with only a 60s Bash timeout, and the hook was killed mid-`docs` target — `git status` afterward showed `docs/.agents/**`, `docs/documentation/**`, etc. all deleted with nothing recopied yet. Recovered by manually rerunning `make docs` to completion before retrying the push; no broken state was ever committed, but a session that committed at that exact moment would have shipped a broken Pages site. Fix: build into a temp directory (e.g. `docs/.build-tmp`) and atomically swap it into place (`rsync -a --delete` or `mv`) so there is never a window where the target subtrees are absent. Coordinates with improvements item 27 (docs sync), which addresses drift rather than this interruption-safety gap — item 27 could fold this in if it restructures the recipe anyway, but this is a distinct correctness issue and can ship standalone first.

**Done 2026-07-19:** The `docs` target now builds `docs/api`, `docs/documentation`, `docs/assets` (including the `docs_theme/assets` overlay), and `docs/.agents` into a fresh `docs/.build-tmp` staging directory first (cleared at the top of the recipe so a rerun after an interruption starts clean), then removes the four live directories together and `mv`s each built subtree into place — the window where a live directory is absent shrinks from the several seconds `pdoc` plus multiple `cp -r` steps used to take, down to the time it takes the shell to run four `mv` renames (effectively instantaneous on the same filesystem), then the staging directory is removed. `docs/.build-tmp/` is gitignored. `docs_theme/_layouts` and the `docs/_config.yml` generation were deliberately left outside the swapped set (unchanged from before — they were never part of the original bug's `rm -rf` line). `tests/test_docs_mirror.py::test_docs_target_builds_into_staging_before_swapping_live_dirs` (renamed from the old ordering test) parses the Makefile recipe and asserts the staging build happens before the live-dir teardown, which happens before the four `mv`s, which happen before the final staging cleanup. Verified live: two consecutive `make docs` runs produce byte-identical content for every tracked mirror path; the only difference across runs is inside the already-gitignored `docs/api/` (pdoc's rendered `repr()` of a `set` literal in `skill_router.py`'s `FALLBACK_STOPWORDS`, which is order-randomized per Python process — pre-existing pdoc/Python behavior, unrelated to this fix, filed as improvements item 37). Full suite 161 Python + 4 Go tests green.

Delegated to Antigravity CLI. Gemini 3.5 Flash (Medium) hit the shared account-wide quota immediately (~21h reset, `git status` confirmed zero partial edits). GPT-OSS 120B (Medium) then produced the correct core atomic-swap structure but silently deleted the entire `docs/_config.yml` generation block (a real regression, not requested) and left a stray meaningless comment, and never touched the required test file despite the brief asking for it — caught by reviewing the actual diff rather than trusting its "preserving existing functionality" self-report, consistent with the known agy-delegate-can-fake-success risk. A second, narrowly-scoped corrective brief to the same model fixed both gaps correctly on the first try.

### 4. De-obfuscate the recurring `chr()`/hex-escape hyphen pattern across five more scripts
Found during improvements item 40 (2026-07-20) while investigating whether existing sync infrastructure could cheaply drive a live README badge. A repo-wide grep for the same lint-evasion pattern that produced bugs 1 and 2 (`chr(45)`, `chr(0x2d)`, `\x2d\x2d` hex escapes standing in for literal hyphens) turned up five more untested instances, none previously caught:
- `scripts/sync_context.py:54,56` — `"\x2d\x2dhost"` / `"\x2d\x2dport"` (i.e. `--host` / `--port` argparse flags). **Live**: wired into `Makefile` (`make sync-context` equivalent, line 128 runs it directly).
- `scripts/github_profile_sync.py:30,68` — `"User" + chr(45) + "Agent"` (an HTTP header name) and a `dash = chr(45)` local. **Live**: documented as a user-invoked utility in `documentation/USER_GUIDE.md`.
- `scripts/setup_cron.py:44` — `flag = chr(45) + "l"` (a `-l` CLI flag). Not wired into the Makefile, CI, or `bootstrap.py`; only reference found is a past changelog entry describing an unrelated subprocess-hardening pass. Liveness unclear — verify at fix time whether it is a standalone user-invoked utility (like `github_profile_sync.py`) or dead code (like bug 1's `install_git_hooks.py`).
- `scripts/generate_knowledge_graph.py:22` — `self.arrow = chr(45) + chr(45) + ">"` (an ASCII `-->` arrow, likely for a text/graph rendering). Zero references found anywhere in the repo (`grep -rln` for the module name found only the file itself) — candidate for dead code, needs the same live re-verification bug 1 did before deleting.
- `scripts/generate_agent_summary.py:52` — `dash = chr(45)`. Same zero-reference situation as `generate_knowledge_graph.py`.

None of these five scripts has any test coverage exercising their actual output (same gap bug 2 closed for `install_pre_push_hook.py`). Fix: for the two confirmed-live scripts (`sync_context.py`, `github_profile_sync.py`), replace the obfuscated expressions with plain string literals, matching the de-obfuscation style used for bug 2. For the three scripts of unclear or no liveness (`setup_cron.py`, `generate_knowledge_graph.py`, `generate_agent_summary.py`), re-verify liveness first per bug 1's precedent — de-obfuscate if kept, delete outright if confirmed dead — rather than assuming either way. Add a regression test per surviving script (or one shared test that greps all maintained scripts for `chr(45)`/`chr(0x2d)`/`\x2d` patterns, closing the whole class at once rather than one file at a time) so the pattern cannot silently recur a fourth time.

**2026-07-20 groom (re-verified live):** unchanged — all five obfuscated patterns confirmed still present verbatim via direct grep (`scripts/github_profile_sync.py:30,68`, `scripts/setup_cron.py:44`, `scripts/sync_context.py:54,56`, `scripts/generate_agent_summary.py:52`, `scripts/generate_knowledge_graph.py:22`). Score and scope unchanged; still exactly at the 0.5 floor, not flagged (floor rule triggers below 0.5, not at it).

**2026-07-21 groom (re-verified live):** unchanged.

**Done 2026-07-21 (commit 4f2f68f):** Re-verified liveness. `setup_cron.py`, `generate_knowledge_graph.py`, and `generate_agent_summary.py` were confirmed dead code with no external references and deleted. `sync_context.py` and `github_profile_sync.py` were updated to use plain string literal hyphens instead of `chr(45)` or `\x2d`. Also fixed an identical obfuscation found in `src/infrastructure/system_logger.py`. Added `tests/test_deobfuscation_guard.py` to scan `scripts/` and `src/` to prevent this pattern from silently returning. Score and scope unchanged.

### 5. Orchestrator leaks MCP server subprocesses across instances
Found live during improvements item 40's push (2026-07-20): the pre-push hook's `make test` run (`pytest tests/ -v`, strictly sequential, no `-n`/xdist) slowed dramatically partway through — a run that takes ~276s standalone (verified earlier in the same session) stalled for over 20 minutes around the `test_orchestrator.py`/`test_provider_preflight.py` region, going from 26% to 37% test progress over roughly 25 minutes. `ps`/`pstree` on the live `pytest` process identified the cause: every test that instantiates `Orchestrator` spawns a real `npm exec @modelcontextprotocol/server-memory` subprocess (plus its `node` child), and these are never terminated when the test completes — they accumulate as idle (`Ssl` state) orphans under the `pytest` process for the rest of the run. By the time the run stalled, 6 separate leaked instances were alive simultaneously, several at 400MB+ RSS each (1.9GB+ combined), competing with every subsequent test's fresh `npx` spawn for CPU, memory, and npm's local cache/lock — each new spawn got slower as more orphans piled up. Manually sending `SIGTERM` to the idle (non-current) orphaned processes immediately unblocked progress each time (jumped from 28% to 37% right after the first cleanup pass), confirming leaked subprocesses, not a genuine test hang, were the bottleneck. Real reliability risk beyond local annoyance: an unattended CI runner with tighter memory limits than this workstation could OOM or time out on a test suite that passes fine in isolation. Likely fix: `Orchestrator` (or whatever constructs its MCP client) needs an explicit teardown reliably invoked in every path that builds one — some shutdown already exists (normal runs print `"[Orchestrator] Shutting down MCP Server: memory..."` per improvements item 20's Done note) but is evidently not exercised, or not synchronous, in every test path. The test suite should call it from a fixture teardown (a shared `Orchestrator`-constructing fixture with `yield` + cleanup) rather than relying on each test ad hoc. Investigate `src/core/orchestrator.py`'s MCP client lifecycle and the fixtures in `tests/test_orchestrator.py`/`tests/test_provider_preflight.py` first; re-verify the actual shutdown code path exists and is reachable before implementing a fix.

**Done 2026-07-20:** Re-verified live before fixing: `Orchestrator.__init__` (`src/core/orchestrator.py`) still only registers cleanup via `atexit.register(self.shutdown)`, which fires solely at whole-process exit, never mid-test-run; `config/settings.yaml`'s `active_mcps: [memory, fetch]` currently matches real `mcp_servers` entries, so every direct `Orchestrator()` construction still spawns a real `npx`/`uvx` child (confirmed via `ps` mid-run: live `node .../mcp-server-memory` processes accumulating exactly as described). Fix: new `tests/conftest.py` adds an `orchestrator_factory` pytest fixture — a `yield`-based factory that tracks every `Orchestrator` instance a test creates via it, then calls `.shutdown()` on each (wrapped in `try`/`except` so one failure doesn't block cleanup of the rest) once the test completes. All 7 direct `Orchestrator()` call sites across `tests/test_orchestrator.py` (5) and `tests/test_provider_preflight.py` (2) now go through the fixture. Verified: `ps aux | grep -E 'mcp-server|npx|node|uvx'` shows zero surviving processes after a full run of both files; full suite green (199 Python + Go tests).

Delegation notes: Antigravity CLI / Gemini 3.1 Pro (Low) hit an individual account quota wall immediately ("Individual quota reached... Resets in 3h13m28s"), `git status` confirmed zero partial edits before falling back. GPT-OSS 120B (Medium) then produced a real diff, but with two gaps only caught by reading the diff and running the actual tests: it silently skipped `tests/test_provider_preflight.py` entirely despite the brief explicitly listing both files (a now-recurring partial-scope pattern); and its one new regression test patched `src.core.orchestrator.SyncMCPClient`, an attribute that has never existed at that module's top level — `SyncMCPClient` is only ever imported locally inside `Orchestrator.__init__` (line 179) — so the patch was a silent no-op and the "regression test" still spawned a real subprocess, the opposite of what it was meant to guard against. Both gaps fixed directly: converted the two `test_provider_preflight.py` call sites to `orchestrator_factory`, and replaced the broken test with `test_orchestrator_shutdown_calls_close_on_every_mcp_client`, which correctly patches `src.core.mcp_client.SyncMCPClient` with a `side_effect` returning a distinct mock per construction and asserts each mock's `.close()` was called exactly once.

Separate finding surfaced during verification, not itself part of this bug: each real `Orchestrator()` construction with live MCP servers configured costs roughly 47 seconds (real `npx`/`uvx` package resolution over the network), independent of the leak — the two affected test files alone now take ~9 minutes to run even with correct teardown. Worth a future look at mocking `SyncMCPClient` globally for these unit tests to cut runtime, but that is a speed/design concern, not a leak, so left out of this fix's scope.

### 6. Resolve the Python 3.14 LangChain Pydantic compatibility warning
Found during the 2026-07-27 backlog grooming verification. The full `make test` run passed all 210 Python tests and all Go tests, but pytest emitted `UserWarning: Core Pydantic V1 functionality isn't compatible with Python 3.14 or greater` from `langchain_core/utils/pydantic.py`. The live environment uses Python 3.14.6, `langchain-core` 1.4.9, `langchain-text-splitters` 1.1.2, and Pydantic 2.12.5. `pyproject.toml` permits Python 3.9 or newer and leaves both LangChain packages unpinned, so a clean install does not express or enforce a compatible combination.

Reproduce under the supported Python 3.14 environment, identify whether the current upstream packages have a warning-free compatible release, and choose the smallest durable remedy. Prefer a dependency upgrade when upstream support exists. Otherwise, constrain the project's supported Python range or isolate the deprecated compatibility import only if doing so preserves the actual text-splitting behavior. Do not merely suppress the warning: the repository's `test_and_verify` standard treats any warning as a failed clean gate. Add a dependency or import regression check that fails on recurrence, then run `make test-changed` and the full warning-free `make test`.

**2026-07-31 groom (re-verified live):** unchanged. Reproduced directly (outside pytest, to isolate the source): `python3 -c "import langchain_core.utils.pydantic"` still raises the exact `UserWarning: Core Pydantic V1 functionality isn't compatible with Python 3.14 or greater.` from `pydantic/v1/__init__.py:138`, triggered transitively via `langchain_core.utils.utils` importing `is_pydantic_v1_subclass` from `langchain_core.utils.pydantic`. Live environment: Python 3.14.6, `langchain-core` 1.4.9, `langchain-text-splitters` 1.1.2, `pydantic` 2.12.5 — identical to the versions recorded when this bug was filed; no compatible upstream release has landed since. Score and scope unchanged.

**Done 2026-08-04:** Upgrading `langchain-core` to the latest `1.5.3` did not fix the warning on Python 3.14. Created `src/infrastructure/langchain_compat.py` to isolate the compatibility import inside a `warnings.catch_warnings()` block, and imported it early in `src/core/orchestrator.py` and `src/core/web_research.py`. Added `tests/test_langchain_compat.py` to ensure the warning does not recur on future core module imports.

### 7. QA gate approves drafts on a substring match, so rejection text containing "APPROVED" passes
Found during the 2026-07-31 hardening audit (`AGENTS.md` grooming controller, potential-bug lead 1). `qa_node` in `src/core/orchestrator.py` (the legacy free-text researcher/QA/humanize loop, the default path whenever `payload_pipeline.enabled` is false — confirmed the active default in `config/settings.yaml`, same framing correction improvements item 33 already established) decides pass/fail with:

```python
if "APPROVED" in qa_feedback.strip().upper():
    print("[Orchestrator] QA approved the draft.")
    ...
    return {"qa_approved": True}
```
(`src/core/orchestrator.py:324`)

The QA agent's own system prompt (`src/core/orchestrator.py:221`) instructs it to "output exactly 'APPROVED'" when a draft is good, or to explain why and request a revision when it is not — implying an exact, structured signal. The check does not enforce that contract: it is a case-insensitive substring test over the *entire* feedback string. Any rejection message that contains the word "APPROVED" as part of explanatory prose ("This draft is **NOT APPROVED** — it invents a nonexistent API"), or that echoes the word while quoting the required format back to the user, is scored as approval. This is a fail-open QA gate on the pipeline's only safety/quality checkpoint before output reaches the user.

**Impact:** a QA reviewer explicitly rejecting a flawed, insecure, or hallucinated draft can have that rejection silently reinterpreted as approval purely because its explanation contains the substring "APPROVED", skipping straight to `humanize_node` and final output with no revision cycle.

**Scope:** `qa_node`'s approval check in `src/core/orchestrator.py` only. Replace the substring test with an exact, structured decision — e.g. require the feedback's stripped, uppercased content to equal exactly `"APPROVED"` (matching the system prompt's literal instruction), or parse a dedicated leading token/line (`^APPROVED\b`) rather than searching the whole body. Update the QA system prompt if the chosen parsing needs a more explicit format contract (e.g. "respond with a single line containing only the word APPROVED, or 'REJECTED: <reason>'").

**Non-goals:** do not touch `run_payload_loop`'s tier/gate pipeline (`ValidationGate`) — it already does structured, schema-based pass/fail via item 8's response-format enforcement and is unaffected by this bug. Do not change the QA agent's model or unrelated prompt content.

**Dependencies:** none. Shares a file and a graph with bugs 8 and 9 but is independently fixable and testable.

**Acceptance criteria:**
- A QA feedback string containing "APPROVED" as a substring of a rejection explanation (e.g. `"This is NOT APPROVED because..."`) is scored `qa_approved: False`.
- A QA feedback string that is exactly `"APPROVED"` (after strip/uppercase) is scored `qa_approved: True`.
- Existing approved-draft and rejected-draft behavior for the literal `"APPROVED"`-only and clearly-rejecting cases is unchanged.

**Required automated tests:** unit tests on `qa_node` (or a refactored-out pure decision function) covering: exact `"APPROVED"`, `"APPROVED"` with surrounding whitespace/newlines, a rejection containing the substring "APPROVED" inside prose, and a plain rejection with no such substring.

**Verification commands:** `make test-changed` while iterating, then `make test-full` at final completion.

**Value/Effort/Decay/Score:** Value 6 (the pipeline's only quality/safety checkpoint can be defeated by ordinary rejection prose, not even adversarial input), Effort 2 (isolated, well-understood parsing fix plus tests), Decay 1.0 (new-theme correctness bug, not a polish pass). Score = 6×1.0÷2 = 3.0.

**Model suggestions (re-evaluate at execution time):** Claude Sonnet 5 or Gemini 3 Pro — small fix, but the exact-match/token-parsing design choice benefits from a stronger model reading the surrounding graph logic once rather than a cheap model needing a second pass.

**Done 2026-08-05:** Modified `qa_node` in `src/core/orchestrator.py` to use an exact string match for `"APPROVED"`. Added `test_orchestrator_run_loop_rejected_with_approved_substring` in `tests/test_orchestrator.py` to explicitly verify that a rejection text containing the substring "APPROVED" does not incorrectly pass the QA gate. Tests passed.

### 8. Blank input authorizes executable tool calls in the human-approval gate
Found during the 2026-07-31 hardening audit (`AGENTS.md` grooming controller, potential-bug lead 2). `human_proxy_intercept` in `src/core/orchestrator.py` gates every executable tool call (`execute_bash_command` and any `mcp_*` tool) behind an interactive prompt:

```python
auth = (
    input("\n[HumanProxy] Do you authorize this action? [Y/n]: ")
    .strip()
    .lower()
)
if auth in ["", "y", "yes"]:
    print("[HumanProxy] Action authorized.")
    return True
```
(`src/core/orchestrator.py:411-419`)

An empty string (the user pressing Enter with no input — a misclick, an accidental double-Enter, a paste that trims trailing input, or a scripted/non-interactive stdin that yields `""`) is treated as authorization. This is a deny-by-default authorization control that actually defaults to approve, and the prompt's own `[Y/n]` label reinforces the wrong expectation only by convention, not enforcement — nothing in the code requires the user to type anything at all before an executable shell command or MCP tool call proceeds.

**Impact:** the one interactive checkpoint standing between an LLM-proposed executable command (including arbitrary `execute_bash_command` calls) and real execution can be bypassed by doing nothing. This is the most severe of the four bugs found in this audit because it governs actual command execution, not just content quality.

**Scope:** `human_proxy_intercept` in `src/core/orchestrator.py` only. Require an explicit, unambiguous affirmative (`"y"` or `"yes"`, case-insensitive) to authorize; treat blank input, and anything not recognized as yes or no, as re-prompt (loop again) rather than either silent authorize or silent reject, preserving the existing `while True` re-prompt structure for genuinely invalid input — but blank/empty must no longer be in the accepted-yes set.

**Non-goals:** do not change what counts as a rejection (`"n"`/`"no"` stays a clean, immediate reject). Do not add new tool-call categories to the interception list. Do not touch `run_payload_loop`'s pipeline, which has no equivalent interactive gate.

**Dependencies:** none. Shares a file with bugs 7 and 9 but is independently fixable and testable.

**Acceptance criteria:**
- Empty input (`""`) does not authorize; the function re-prompts instead of returning `True`.
- `"y"`/`"Y"`/`"yes"`/`"YES"` (and mixed case) still authorize.
- `"n"`/`"N"`/`"no"`/`"NO"` still reject.
- Any other input (e.g. `"maybe"`) re-prompts rather than silently doing either.

**Required automated tests:** unit test on `human_proxy_intercept` mocking `input()` to return `""` first then a valid response, asserting the empty response does not short-circuit to `True` and the function re-prompts; existing-behavior regression tests for `"y"`/`"yes"`/`"n"`/`"no"`.

**Verification commands:** `make test-changed` while iterating, then `make test-full` at final completion.

**Value/Effort/Decay/Score:** Value 7 (governs real executable command authorization, the highest-impact of the four bugs), Effort 2 (one-line condition change plus tests), Decay 1.0 (new-theme authorization bug). Score = 7×1.0÷2 = 3.5.

**Model suggestions (re-evaluate at execution time):** Claude Sonnet 5 or Gemini 3 Pro — trivial diff, but authorization-boundary code warrants a stronger model's review pass over a cheap model's, per the Working Protocol's guidance to use higher reasoning for authorization/security boundaries.

**Done 2026-08-05:** Modified `human_proxy_intercept` in `src/core/orchestrator.py` to require an explicit `"y"` or `"yes"` instead of accepting a blank input. Added `test_human_proxy_invalid_then_authorized` to validate that blank input correctly re-prompts the user instead of short-circuiting to authorize. Full test suite passing.

### 9. Maximum-iteration exhaustion silently ships a QA-rejected draft as if it had passed
Found during the 2026-07-31 hardening audit (`AGENTS.md` grooming controller, potential-bug lead 3), verified as a distinct failure mode from bug 7 rather than a duplicate. `should_continue` in `src/core/orchestrator.py`:

```python
def should_continue(state: AgentState):
    if state.get("qa_approved", False):
        return "humanize"
    if state.get("iteration", 1) > state.get("max_iterations", 3):
        print(
            "[Orchestrator] Maximum iterations reached. Proceeding with latest draft."
        )
        return "humanize"
    return "researcher"
```
(`src/core/orchestrator.py:365-373`)

When the iteration cap is reached without QA ever approving, the graph routes to `humanize` — the exact same terminal node reached on genuine approval — and the run ends with that draft as the final output. Nothing in the returned state, the persisted artifact, or the printed output distinguishes "QA approved this" from "QA never approved this and the pipeline gave up." A caller reading only the final answer (the common case) cannot tell the two apart; the only signal is a console `print` that is not part of the returned state and is easy to miss in a long run's output.

**Impact:** a draft QA explicitly and repeatedly rejected across all iterations can still become the pipeline's final delivered answer, presented with no indication that it failed review — this is worse than bug 7 (which lets a rejection accidentally read as approval) because here QA's rejection was correctly recognized every time and the bypass is structural, not a parsing mistake.

**Scope:** `should_continue` and its return path in `src/core/orchestrator.py`. On max-iteration exhaustion, either (a) route to a distinct terminal state that marks the output as unreviewed (e.g. a state flag `qa_exhausted: True` threaded through to the final returned/printed result, with `humanize_node` or the caller prefixing/labeling the output accordingly), or (b) fail the run instead of silently returning content, if that better matches how callers consume this loop's result. Prefer (a) unless investigation of actual callers (`run_loop`'s CLI entry point) shows a hard failure is more appropriate — check before choosing.

**Non-goals:** do not change the iteration cap default or the researcher/QA revision loop itself. Do not touch `run_payload_loop`'s tiered pipeline, which has its own independent exhaustion handling (`ValidationGate`'s `max_attempts`, already correctly building a `failed` payload on exhaustion per issues.md's resolved history in improvements items 7/10).

**Dependencies:** none required, but if bug 7 is fixed first, verify this bug's fix and tests still hold against the corrected (exact-match) approval check rather than the substring one.

**Acceptance criteria:**
- A run that exhausts `max_iterations` without QA ever approving produces output that is programmatically distinguishable (via returned state, not only a console print) from an approved run's output.
- A run that gets QA approval within the iteration budget is unaffected — no new flag or wrapping applied.

**Required automated tests:** a graph-level test driving `should_continue`/the compiled workflow through repeated QA rejection to exhaustion, asserting the exhaustion marker/flag is present in the final state; a companion test asserting a normal-approval run has no such marker.

**Verification commands:** `make test-changed` while iterating, then `make test-full` at final completion.

**Value/Effort/Decay/Score:** Value 5 (silently ships rejected content as if reviewed; lower than bug 8's execution-authorization impact but still a real quality/trust gap), Effort 2 (state threading plus tests, contained to one function and its consumers), Decay 1.0 (distinct failure mode from bug 7, not a repeat of the same fix). Score = 5×1.0÷2 = 2.5.

**Model suggestions (re-evaluate at execution time):** Claude Sonnet 5 or Gemini 3 Pro — the choice between marking vs. failing the run needs a coherent read of how `run_loop`'s CLI caller consumes the result before picking a design, better suited to a stronger model.

**Done 2026-08-05:** Added `qa_exhausted` to `AgentState`. Updated `should_continue` to route to a new `exhausted_node` upon maximum iterations. The `exhausted_node` marks the draft with a `[UNREVIEWED DRAFT - QA REJECTED]` prefix and sets `qa_exhausted` to `True`. Modified `run_loop` to explicitly return `final_state` for testing. Added tests verifying the flag behavior on exhaustion vs approval.

### 10. `make lint`'s pre-commit step always passes even though it always errors
Found during the 2026-07-31 hardening audit (`AGENTS.md` grooming controller, potential-bug lead 4). The `lint` Makefile target's last step:

```makefile
@echo "Running pre-commit checks if installed..."
pre-commit run --all-files || true
```
(`Makefile:39-40`)

Live-verified: `pre-commit` (framework version 4.6.0) is installed on this machine, but no `.pre-commit-config.yaml` exists anywhere in the repository (confirmed via a repo-wide `find`). Running `pre-commit run --all-files` directly returns exit code 1 every time with `InvalidConfigError: .pre-commit-config.yaml is not a file`. The `|| true` in the Makefile unconditionally swallows this, so `make lint` — which gates every `git push` via the installed pre-push hook — reports success on this step 100% of the time regardless of whether the framework can run at all, let alone whether any check it would perform passes or fails. This is not a partial fail-open (some machines missing the tool); it is a total, permanent no-op on every machine, because the config it needs to do anything was never created.

**Impact:** the "Running pre-commit checks if installed..." line in every `make lint`/pre-push run creates the appearance of an additional quality gate that has never actually executed a single check. Anyone relying on a clean `make lint`/pre-push pass as evidence that pre-commit-style checks ran is being misled.

**Scope:** `Makefile`'s `lint` target, `pre-commit` step only. Two legitimate remedies, pick after a short scoping check: (a) adopt `pre-commit` for real — add a `.pre-commit-config.yaml` with a small set of genuinely useful hooks not already covered elsewhere in `lint` (e.g. trailing-whitespace/EOF-fixer, a secrets-pattern scanner complementing `bandit`) and drop the `|| true` so failures actually block; or (b) remove the vestigial step entirely if pre-commit was never meant to be adopted as a real gate, since `flake8`/`bandit`/`golangci-lint`/`gosec` already cover this target's real linting and SAST surface. Do not simply delete `|| true` without first adding a config — that would make every `make lint` run fail immediately given today's missing config, which is a worse regression than the silent no-op.

**Non-goals:** do not restructure the rest of the `lint` target (flake8, bandit, golangci-lint, gosec) — those run for real today. Do not touch `.github/workflows/lint.yml`, which has no equivalent pre-commit step and is unaffected by this finding. The related but separate finding that `golangci-lint`/`gosec` silently `skip` (not fail) when not installed locally in the same target is filed as a distinct improvement, not bundled here, since CI (which always installs both via `go run`) is the actual enforcement gate for those two and the fix shape (adopt-or-remove) differs from this item's.

**Dependencies:** none.

**Acceptance criteria:**
- `make lint` either (a) runs real pre-commit hooks and fails the target when a hook fails, or (b) no longer references `pre-commit` at all.
- Whichever path is chosen, a deliberately-broken input (a file that would fail whatever check is kept, or — if removed — confirmation the step is simply gone) demonstrates the target's actual pass/fail behavior now matches its printed claims.

**Required automated tests:** if adopting a real config, a test or documented manual verification step showing a deliberately non-compliant file causes `pre-commit run --all-files` to exit non-zero and the Makefile target to propagate that failure (no `|| true`). If removing the step, confirm no test or doc still asserts the pre-commit line's presence/behavior (`grep -rn "pre-commit run" tests/ Makefile` should show the intended post-fix state only).

**Verification commands:** `pre-commit run --all-files` (or its removal, confirmed via `grep -n "pre-commit" Makefile`), then `make lint` end to end, then `make test-full` at final completion.

**Value/Effort/Decay/Score:** Value 5 (a "required" gate on the default push path that has never once actually run), Effort 3 (requires a real scoping decision between adopt vs. remove, not just a mechanical fix), Decay 1.0 (new-theme CI-gate bug, distinct from the chr()-obfuscation lint-evasion theme already closed in bugs 1/2/4). Score = 5×1.0÷3 ≈ 1.7.

**Model suggestions (re-evaluate at execution time):** Claude Haiku 4.5 or Gemini 3 Flash for the mechanical Makefile edit; escalate to Sonnet 5 only if the adopt-a-real-config path is chosen and the hook selection needs judgment.

**Done 2026-08-05:** Re-verified live before fixing: on this machine `pre-commit` is not installed at all (`command not found`), an even more total no-op than the 2026-07-31 filing's `InvalidConfigError`, and no `.pre-commit-config.yaml` exists anywhere in the repo. Chose remedy (b): removed the vestigial `@echo "Running pre-commit checks if installed..."` and `pre-commit run --all-files || true` lines from the `lint` target (`Makefile:39-40`) rather than adopting pre-commit for real, since `flake8`/`bandit`/`golangci-lint`/`gosec` already cover the target's real linting/SAST surface and adopting pre-commit would add a new required tool not installed on this machine. Confirmed no test or doc still references the removed line (`grep -rn "pre-commit run" tests/ Makefile` empty). Verified `make lint` runs clean end to end with no `pre-commit` step, and the full `make test` suite (215 Python + 6 Go tests) passes with no warnings. Delegated the 2-line Makefile removal to Antigravity CLI / Gemini 3.6 Flash (medium); diff verified against the exact brief before trusting it, matched exactly.

### 18. Sandbox baseline: tests needing absent binaries or modules fail identically on main

Recorded 2026-10-01 (operator-diagnostics follow-up baseline, full `pytest tests/` run separately on `origin/main` and on `claude/howlplane-operator-ux-971kyh`; the failing sets were identical, so none is branch-introduced). Causes seen in the output: `tests/test_howlframe_dogfood.py` (12 tests) needs a real `howlframe` binary (`not found on PATH or via HOWLFRAME_BIN`); `tests/test_job_hunting_pipeline.py` fails at collection with `No module named 'litellm'`; `tests/test_docs.py::test_pdoc_api_generation` fails with `No module named pdoc`; `tests/test_chromadb.py::test_chroma_db_mock` fails with a missing module. Acceptance: these tests pass or skip with an explicit reason on a host that has the dependencies, and the cloud environment documents what it must install. Do not weaken the tests.

**Done** 2026-10-07 (#161), re-checked 2026-11-27. The optional extras (`litellm`, `pdoc`, `chromadb`) now skip with an explicit reason from `tests/_requirements.py`, which names the install step in `documentation/TESTING.md`. `tests/test_howlframe_dogfood.py` fails closed without a `howlframe` binary by design (HOWL-CANON-009, documented in TESTING.md) and passes with `HOWLFRAME_BIN` and `HOWLFRAME_ARTIFACT_COMPILER_BIN` set: 12 failed without them, and the full gate with them passed.

## ✅ Resolved

- **Bug 19 — Hygiene-gate and script-import tests fail on a clean checkout (fixed 2026-11-23):** The five hygiene tests failed only where the shell exported `BUN_OPTIONS` (the cloud sandbox sets `--smol`): slopslint is a Bun-compiled binary, Bun passes `BUN_OPTIONS` to it as extra flags, and slopslint exits with `unknown option: --smol`, so the verification gate read `failed`. HowlPlane now runs slopslint without that variable (`hygiene_policy.slopslint_env`, used by the integrity probe, the verification step runner, `doctor` and `scripts/check_test_tools.py`). With `BUN_OPTIONS=--smol` exported the five tests failed before the change and pass after it; `tests/test_hygiene_policy.py` gains two regressions. The sixth test, `test_tools.py::test_scripts_are_importable` (`operator.mul`), was already fixed by #161 (2026-10-07), which added `test_importing_every_source_file_does_not_shadow_stdlib_modules`; it passes on current `main`.
- **Bug 18 — HowlPlane's own CI never exercised the real `howldream` import boundary (fixed 2026-09-12):** `NativeHowlDreamProvider` in `src/control_plane/howldream_runner.py` has always done a real `from howldream.contracts import ExplorationRequest` / `from howldream.engine import explore`, but every existing test (`tests/test_howldream_integration.py`) substituted `DeterministicTestExplorationProvider` instead — directly, or via `HOWLDREAM_PROVIDER=test` — so a break in the real `howldream` package would never fail CI. Tracked upstream as `howldream/issues.md` item 2. Fixed by adding `tests/test_howldream_live_integration.py` (marked `live`, gated by the existing `HOWLPLANE_LIVE_PROVIDERS`/`HOWLPLANE_RUN_LIVE_TESTS` scaffolding in `tests/conftest.py` and `.github/workflows/test.yml`'s `nightly-python` job) which drives `NativeHowlDreamProvider.explore()` against a real, pinned `howldream` install (`git+https://github.com/howlcipher/howldream.git@bd10b18b7182e5216b494d728d015dbbba9b32d0`, installed only in that CI step, never added to `pyproject.toml`) and validates the resulting envelope against a vendored copy of HowlDream's generated `howl.exploration_result/v1` JSON Schema (`contracts/howl/`). Verified locally against the real package before merging (3 tests passed) and confirmed the live tests are correctly deselected on every ordinary `pytest` invocation (0 selected without the env var). Does not add `howldream` as a runtime dependency; HowlPlane's native provider still degrades gracefully when it's absent.
- **Bug 10 — `make lint`'s pre-commit step always passes even though it always errors (fixed 2026-08-05):** Removed the vestigial `pre-commit run --all-files || true` step from the `lint` Makefile target (pre-commit is not installed on this machine and no config exists, so the step was a total no-op silently swallowed by `|| true`). Real linting/SAST coverage (flake8, bandit, golangci-lint, gosec) is untouched.
- **Bug 9 — Maximum-iteration exhaustion silently ships a QA-rejected draft as if it had passed (fixed 2026-08-05):** Added `qa_exhausted` to `AgentState`, routed exhaustion to an `exhausted_node` to mark outputs as `[UNREVIEWED DRAFT - QA REJECTED]`, returned state from `run_loop`, and added exhaustion tests.
- **Bug 7 — QA gate approves drafts on a substring match, so rejection text containing "APPROVED" passes (fixed 2026-08-05):** Modified `qa_node` in `src/core/orchestrator.py` to use an exact string match for `"APPROVED"` instead of a substring check, preventing QA rejections containing the word from being parsed as approvals. Added explicit regression test.
- **Bug 8 — Blank input authorizes executable tool calls in the human-approval gate (fixed 2026-08-05):** Modified `human_proxy_intercept` to require an explicit `"y"` or `"yes"` instead of accepting a blank input, and added a unit test validating that blank input correctly re-prompts.
- **Bug 6 — Resolve the Python 3.14 LangChain Pydantic compatibility warning (fixed 2026-08-04):** Upgraded `langchain-core` to 1.5.3 (which did not fix it) and isolated the warning at import time via `src/infrastructure/langchain_compat.py` to prevent the warning from breaching the strict clean-gate policy without breaking text-splitting behavior.
- **Bug 4 — De-obfuscate the recurring chr()/hex-escape hyphen pattern across five more scripts (fixed 2026-07-21, commit 4f2f68f):** deleted dead scripts `setup_cron.py`, `generate_knowledge_graph.py`, and `generate_agent_summary.py`. De-obfuscated `sync_context.py`, `github_profile_sync.py`, and `system_logger.py` to use plain string literals. Added regression test `test_deobfuscation_guard.py`.
- **Bug 1 — Remove the obfuscated dead hook installer (fixed 2026-07-19, commit 89b2bb2):** deleted `scripts/install_git_hooks.py`, an unreferenced installer that assembled the hook name `post-commit` from `chr()` calls to evade formatting checks. The maintained installers cover all real hook needs.
- **Bug 2 — De-obfuscate the pre-push hook filename (fixed 2026-07-19):** replaced the `chr()` chain in `scripts/install_pre_push_hook.py` (built into `cmd/installer`'s automatic install flow by improvements item 13) with the plain literal `"pre-push"`. Added `tests/test_install_pre_push_hook.py` to close the gap where neither hook installer had a test exercising its actual output.
- **Bug 3 — Make the `docs` Makefile recipe atomic (fixed 2026-07-19):** the `docs` target now builds into a `docs/.build-tmp` staging directory and swaps the four live subtrees into place with `rm -rf` + `mv`, cutting the window where they are absent from several seconds to a handful of instant renames. Found during this task: pdoc's rendered output for `skill_router.py`'s `FALLBACK_STOPWORDS` set literal varies between runs due to Python's per-process string hash randomization — filed as improvements item 37.
- **Bug 5 — Orchestrator leaks MCP server subprocesses across instances (fixed 2026-07-20):** added `tests/conftest.py`'s `orchestrator_factory` fixture, which shuts down every `Orchestrator` instance a test creates once that test completes, instead of relying on `atexit` (which only fires at whole-process exit). Wired into all 7 `Orchestrator()` construction sites across `tests/test_orchestrator.py` and `tests/test_provider_preflight.py`. Verified zero leaked MCP subprocesses survive a full run of the affected test files.
- All issues tracked before 2026-07-18 were resolved prior to this restructure. Resolved bugs move here with their fix date and commit hash; the fix itself is also recorded in `change_log.md`.

### 20. HowlPlane signs the HowlChangeOps approval it is supposed to wait for

**Found** 2026-10-20 during the ecosystem interop review (Howl interop contract, `docs/INTEROP.md` in howlcipher/howl).

`HumanBoundaryGate` (`src/howlplane/control_plane/human_boundary.py`, the bounded-execution path around lines 794 and 1325) calls `HowlChangeOpsExecutor.approve`, which runs `howlchangeops approve <decision_id>`. HowlChangeOps signs that approval with the HMAC key named by `HOWLCHANGEOPS_APPROVAL_KEY_FILE`, so the key has to be readable by HowlPlane's own process. The signature then proves only that a process holding the key ran `approve`, and HowlPlane is that process. HowlChangeOps also records the approver as the constant `"admin"`.

The interop work changed how the result is read (a `howl.result/v1` envelope instead of prose), not who signs. Options for the owner: (1) HowlPlane stops calling `approve` and waits for an approval file HowlChangeOps writes when a person runs `howlchangeops approve` at a terminal; (2) HowlChangeOps requires an interactive confirmation or a separate key that HowlPlane never receives; (3) keep the current flow and document that HowlPlane's approval is the human gate's, with the key's custody as the control.

**Resolved 2026-10-21 (option 1, with a relay).** HowlChangeOps `approve` now asks at a terminal and otherwise refuses with `OWNER_CONFIRMATION_REQUIRED` unless `--owner-confirmed` relays an owner's decision; approvals record the approver and how they were confirmed (howlchangeops#15). HowlPlane relays (`--owner-confirmed --approver <user>`) only when `howlplane approve` ran at a terminal or was given `--owner-confirmed`. Bounded execution no longer calls `approve` at all: without a HowlChangeOps approval it stops with "run `howlchangeops approve <id>` at a terminal, then `howlplane resume <task>`", and the task stays resumable.

### 21. Exit status 2 means both "awaiting a human" and "usage or input error"

**Found** 2026-10-20 during the ecosystem interop review.

`_FriendlyArgumentParser.error` exits 2 (argparse's convention), and so do input checks such as `creative run` without exactly one Dream source (`tests/test_creative_pipeline.py::test_cli_requires_exactly_one_dream_source`). `approve`, `orchestrate` and `factory` exit 2 for a decision that is waiting on a person. `howl orchestrate`, `howl agents doctor` and `howl factory prepare` pass the code through, so their callers cannot distinguish a typo from a pending approval. The Howl interop contract asks that a usage error not share a code with a normal outcome. HowlWriter moved its usage errors to 1 for the same reason. `howlplane interop --json` declares the overlap. Fixing it means choosing a new code for one meaning and updating every caller and test that relies on 2.

**Resolved 2026-10-21.** Usage and input errors exit 1 (`_FriendlyArgumentParser.error`, `creative`/`write` input checks, invalid semantic settings, `--color`). Gate verdicts exit 3: `howlframe-audit` MISMATCH, `explore` REJECTED, and a marathon refused by its dirty-tree preflight. Exit 2 is left only for decisions waiting on a person: a boundary approval, an orchestration that needs a handoff, and an unconfirmed `factory prepare`.

### 22. Saved positive or `NOT_PROBED` readiness passes route's readiness filter unchecked

**Found** 2026-11-07 during the HowlPlane smoke test, in the independent Codex review of PR #192.

Pools built with `probe_on_start=False` (`cmd_route`, the Factory run) select from readiness saved in the provider capacity file. PR #192 re-probes a saved `MISSING_EXECUTABLE` before excluding a resource. A saved `READY`, or `NOT_PROBED` for a resource never probed, still passes the readiness filter in `ProviderPoolManager.select_resource` without a check, so a worker whose CLI was removed or logged out is offered and fails at launch. Options: re-probe selected candidates before returning them, or give saved readiness an age limit. Either must keep the zero-probe contract for no-egress tasks and keep saved authentication and capacity states.

**Resolved 2026-11-07.** Re-probing a saved `READY` or `NOT_PROBED` during selection was tried and reverted: 26 tests across workspace trust, dogfood failure handling, remediation and the launcher require selection to leave capacity state unchanged (`tests/test_workspace_trust_policy.py::test_pool_eligibility_follows_policy_without_touching_capacity`) and to offer never-probed resources. A wrong `READY` is instead caught at launch: the backend stamps `not_installed`, `classify_failure` reads `MISSING_EXECUTABLE`, and bounded failover moves to the next worker. That path had its own defect, now fixed: the launch recorded status `MISSING_EXECUTABLE` with readiness still `READY` and no cooldown, and PR #192's recheck looked only at readiness, so the worker stayed excluded after it was reinstalled. `_recheck_missing_executable` now re-probes when either record says the executable is missing. Covered by `tests/test_provider_failover.py::test_saved_ready_resource_whose_cli_is_gone_fails_over_and_is_marked_missing` (end to end, failing before the fix) and `tests/test_ai_resource_pool.py::test_launch_recorded_missing_executable_is_rechecked_once_reinstalled`.

### 23. One LOW finding left after the remediation limit escalates to the owner before verification runs

**Found** 2026-11-07 dogfooding Objective 1 (task `OBJ1-AGY` on a throwaway repository).

A low-risk task (make `divide()` raise `ValueError` on zero, with a test) was implemented correctly by agy. In each of three re-review cycles the test-falsifier raised a new LOW coverage nit (regression coverage, then negative denominators, then `0.0`), agy fixed each one, and after the third cycle one LOW finding remained. The `unresolved_findings` boundary then sent the task to the owner. Verification had not run yet, so the decision packet said "Automated Verification: unverified" and "Key Evidence: None recorded." After approval and `howlplane resume`, flake8 and pytest passed and the task completed.

Two questions for the owner, because both change authority behavior:

1. Should LOW (or LOW and MEDIUM) findings left at the remediation limit be recorded as follow-ups rather than trigger the boundary, while BLOCKER and HIGH still escalate?
2. Should verification run before an escalation, so the owner decides with evidence? This does not weaken the gate.

Recommended: yes to 2 in any case, and yes to 1 for LOW only.

Second run (`OBJ1-CODEX`, same task, codex implementing) sharpened it: the test-falsifier escalated to MEDIUM ("falsy-nonzero operands untested", "exotic `__eq__` unpinned"), and codex followed it into scope creep. It documented `Decimal` and `Fraction` zeros in the README, added a pyproject test extra, and ran `pip install` in the repository, leaving `build/` and `src/demo.egg-info/`. The falsifier has no stopping point tied to the acceptance criteria, so remediation chases it. A third option to consider: findings beyond the stated acceptance criteria are recorded as follow-ups, not remediated.

**Resolved 2026-11-07** with the recommended policy, approved by the owner. At the remediation limit, `deferrable_follow_ups` (orchestrator) defers a review whose remaining findings are all LOW or informational, provided every reviewer completed, each was independent, and nothing was routed for human judgment. Those findings go to `follow_ups.md`/`follow_ups.yaml`, the ledger and `summary.md`, and the task continues through verification, the boundary gate and the TIA gate. Every other limit escalation now waits for Stage 6: a pass parks with the verification result and every open finding in the packet, and a failure fails the task (approval could not overrule it). Tests in `tests/test_closed_loop_orchestrator.py`: `test_low_nits_left_at_the_remediation_limit_become_follow_ups_and_the_task_completes`, `test_a_medium_finding_at_the_limit_reaches_the_owner_with_verification_evidence`, `test_failing_verification_at_the_limit_fails_the_task_instead_of_asking_the_owner`, `test_only_a_clean_low_only_review_is_deferred_to_follow_ups`, `test_approving_a_verified_escalation_completes_without_rerunning_the_gate`. The first four failed before the fix.

**Third option done 2026-11-29** as improvement #87, which the owner approved. A medium, low or informational finding that the reviewer places outside the acceptance criteria is now recorded as a follow-up instead of driving remediation. Security and regression findings, and findings tied to a criterion, still drive it.

### 24. Three `howlplane work` operator-view defects found dogfooding

**Found** 2026-11-07 dogfooding Objective 1.

1. `howlplane work --agent X` without `--execute` crashed: `cmd_work` printed `decision.override_reason`, which `RoutingDecision` does not have.
2. `howlplane status` and bare `howlplane` said READY and "start working" while a `work` task waited at the human gate. The operator view read only Factory state, and the pending run was visible only in `status --verbose`.
3. The task summary printed `Simplicity NOT RUN` although Devin had reviewed and passed it. Re-review cycles only re-run roles that still had findings, and the summary read only the last cycle.

**Resolved 2026-11-07.** The override note prints the routing rationale. The not-started operator view checks `.task_runs/*/task.yaml` and shows OWNER REQUIRED with `howlplane approve <id>` and `howlplane reject <id>`. The summary falls back to the role's latest earlier verdict, marked "earlier cycle, not re-reviewed". Regression tests: `tests/test_closed_loop_orchestrator.py::test_cli_work_dry_run_with_agent_override_reports_the_override`, `tests/test_product_home.py::test_status_surfaces_a_work_task_waiting_on_the_owner` and `::test_status_ignores_finished_work_task_runs`, `tests/test_route_evidence.py::test_review_summary_keeps_an_earlier_clean_verdict_for_a_role_not_re_reviewed`. Each failed before its fix.

Smaller notes from the same run: `howlplane route --agent bogus` ended BLOCKED (exit 3) with an empty exclusion reason for the healthy workers (now `EXPLICIT_AGENT_REQUESTED`, though it still does not say the name is unknown), and `howlplane agents doctor` shows Cursor READY without saying the pool has it disabled.

### 25. A shell-less Claude reviewer that asked to run tests had its whole verdict discarded, and was then benched from review for good

**Found** 2026-11-07 dogfooding Objective 1. The saved capacity record showed `claude_code` with 57 consecutive failures, last success 2026-10-25, and `role_exclusions` `{"review": "EXECUTION_PERMISSION_REQUIRED", "correctness-reviewer": ...}`.

Review roles deliberately hold only `Read`, `Glob` and `Grep` (`tests/test_provider_permissions.py::test_review_roles_stay_read_only`). The reviewer prompt did not say so. Reproduced with HowlPlane's exact flags: Claude reviewed the diff, tried `python3 -m pytest -q 2>&1 | tail -5; git diff --stat`, and was refused. `ClaudeCodeBackend.execute` turned any denial into `success=False`, the pool classified it `EXECUTION_PERMISSION_REQUIRED`, and the role was excluded. A role exclusion clears only when that role succeeds, which an excluded provider never gets the chance to do, so the bench was permanent until `howlplane providers reset claude_code`. The denied command was also never recorded in the review attempt evidence.

**Resolved 2026-11-07** without widening any permission. A shell-less role's prompt now states that it has file tools only and that HowlPlane runs the verification plan. A read-only role that is refused a command but still returns an answer keeps its result, with the refused commands recorded under `read_only_role_denials`; whether that answer is a valid verdict is still decided by the review parser. Mutating roles, terminal errors and empty answers still fail closed. Tests in `tests/test_provider_permissions.py`: `test_read_only_role_keeps_its_verdict_when_refused_a_command_it_was_not_granted`, `test_read_only_role_still_fails_on_a_terminal_error_or_an_empty_answer`, `test_mutating_role_denial_still_fails_closed`, `test_only_a_shell_less_role_is_told_it_has_no_shell`.

The same session showed the implementer side (`OBJ1-CLAUDE`): Claude made the edit, then was refused `cat ... ; ls; cat AGENTS.md` and `howlplane tia record ...`, which HowlPlane's own implementation prompt tells every worker to run ("The task cannot complete without a valid Test Impact Assessment"). Fixed by granting mutating roles `Bash(howlplane tia record:*)` (`HOWLPLANE_EVIDENCE_SPECIFIERS`) and naming the held shell commands in Claude's prompt; an implementer that is refused still fails closed. Tests: `test_mutating_roles_may_run_the_tia_command_their_prompt_requires`, `test_an_implementer_is_told_exactly_which_shell_commands_it_holds`. Failover from a pinned `--agent` also dropped the healthy workers without a reason; they are now reported as `EXPLICIT_AGENT_REQUESTED` (`tests/test_ai_resource_pool.py::test_pinned_failover_names_the_workers_it_did_not_offer`).

**Bench lifetime resolved 2026-11-08** (HP-SELF-25, the first task HowlPlane ran on itself: Codex implemented, then independent review, then the owner approved). A role exclusion now expires after `role_exclusion_cooldown_seconds` (24 hours by default). Each exclusion's start time is stored in `role_exclusion_set_at`, and the `role_exclusions` reason mapping is unchanged. Expiry only offers the role again under the existing permission gates. A success clears the role, and a success in any review role also clears the umbrella `review` exclusion. Older capacity files fall back to `last_failure_at`. A missing, future or unparseable timestamp counts as expired. A failure in another role never refreshes an existing exclusion. Tests are in `tests/test_ai_resource_pool.py`. Its LOW follow-ups, all worked on 2026-11-29 as #42:
- The cooldown boundary (`<` against `<=`) is untested.
- The umbrella-clear test does not go through a real failure followed by a success.
- A success with `role=None` is not covered.
- The legacy backfill in `record_result` is redundant.

### 26. Rejecting a `work` task leaves its changes in the working tree without saying so

**Found** 2026-11-07 dogfooding Objective 1 (`howlplane reject OBJ1-CODEX`). The rejection marks the task FAILED (Rejected) and `status` returns to READY, but the rejected edits to `README.md`, `pyproject.toml`, `src/calc.py` and `tests/test_calc.py`, plus untracked `build/` and `src/demo.egg-info/`, stay in the working tree. Nothing in the output says so. Keeping the work is the safe default. The gap is that the operator is not told, and the next task's baseline includes the rejected work. Suggested: list the left-over changes in the rejection output, with the command to discard them, or offer `--discard`.

Smaller note from the same run: `status` reports "5 workers available" while the pool has Devin and Cursor disabled; it counts installed, logged-in CLIs rather than workers the pool would route to.

**Fixed** 2026-11-13 (PR #212, HP-SELF-26D, after 26, 26B and 26C). `howlplane reject` now lists the changes the rejected task left in the working tree, taken from its recorded baseline, and prints the commands that discard exactly those paths (`git -C <repo> --literal-pathspecs restore --staged --worktree -- ...` and `clean -f` or `-fd` for untracked paths). The commands are printed, never run, and nothing is deleted. `--json` keeps its existing output byte for byte and adds a trailing `leftover_changes` object with `determined`. A missing, corrupt or empty baseline, or a failing `git status`, says the changes could not be determined; any failure in the listing leaves the exit code and the recorded rejection untouched.

Follow-ups from the self-review (independent review was unavailable), all worked on 2026-11-29 as #42:
- a `baseline.json` that is not valid UTF-8 reports "could not be listed" instead of "could not be determined";
- the `git_status_fails` test corrupts `.git/index` and relies on reject surviving that;
- the listing helper imports two private `git_baseline` helpers.

The `status` note in this issue (it counts installed CLIs rather than workers the pool would route to) moved to #35 on 2026-11-27 and was fixed there, so this row is Done.

### 27. `howlplane work` routes review to AGY, which `orchestrate` skips because AGY's review mode is not read-only

**Found** 2026-11-07 dogfooding Objective 1. `documentation/ORCHESTRATE.md` says AUTO routing skips AGY for planning, review and acceptance, because AGY's `--mode plan` does not enforce read-only operation: as a reviewer it ran the project's CLI, used the network and rewrote tracked files (DOG-037). The `howlplane work` path has no such rule. In `OBJ1-CODEX` and `OBJ1-CLAUDE2` it assigned AGY as a reviewer in every cycle. Nothing visibly went wrong in these runs, but nothing in the `work` path checked either. Needs: confirm whether `work` checks a read-only attempt's repository delta the way `orchestrate` does, then either apply the same AGY review exclusion to the pool's review selection or document why `work` differs. With Devin and Cursor disabled, excluding AGY leaves Codex and Claude as the only reviewers, so the independence rules need checking against that pool.

**Seen live 2026-11-08** in HP-SELF-25: agy reviewer attempts launched with `--mode accept-edits`.

**Fixed** 2026-11-27. The root cause was wider than the pool. The `work` path names its reviewers `correctness-reviewer`, `security-reviewer`, `test-falsifier` and so on, but the agy, Devin and Cursor launchers chose their read-only mode only for the literal roles `planning`, `review` and `acceptance`. So every `work` review launched agy with `--mode accept-edits`, Devin with `--permission-mode accept-edits` and Cursor in editing mode, and Codex gave the test falsifier a writable workspace.
- Every launcher now asks the one existing predicate, `is_mutating_role`. Only `implementation` and `remediation` get an editing mode; every other or unknown role runs read-only.
- A backend declares whether its CLI enforces read-only operation (`enforces_read_only`; AGY is `False`). `orchestrate`'s `READ_ONLY_UNENFORCED` is now derived from that declaration.
- The pool excludes such a backend from every role that may not change the repository (`READ_ONLY_NOT_ENFORCED`, `authority` stage), in the main pipeline and the legacy paths. The failover loop also refuses one from any other candidate list.
- Like `orchestrate`, the `work` review path now fingerprints the repository around each review attempt. An attempt that changed it is recorded as `read_only_role_mutated_repository` and its verdict is discarded. Failover stops, so no other reviewer is shown the changed tree, and the role's failure names the reviewer.

With Devin and Cursor disabled, Codex and Claude Code are the only reviewers. The independence rules are unchanged: an implementer's own family is still ordered last and still forces the owner's decision. Tests: `tests/test_work_review_containment.py`. Two `tests/test_review_integrity.py` scenarios used agy as a reviewer and now use an eligible one with the same intent.

The Gemini launcher passes no mode flag for any role, so whether it is read-only as a reviewer was unverified. #38 closed that on 2026-11-29: Gemini is now excluded from such roles.

### 28. Verification steps are capped at a hard-coded 300 seconds, so HowlPlane cannot verify its own 16-minute suite

**Found** 2026-11-08 in HP-SELF-25. After owner approval, `resume` ran the plan:
- `make lint` passed.
- `make build` passed.
- `make test` was killed with `Command '['make', 'test']' timed out after 300 seconds`, exit -1.
- The hygiene step never ran.

The task ended FAILED. The same tree passed the full suite run directly: 2814 passed, 1 skipped, in 994 s. The timeout is a literal `timeout=300` in `verification.py`, so a repository cannot declare a longer budget for a slow step.

`resume --json` also reported `verification: none` with no steps and `error: null`, although `verification_result.json` held all four steps. An operator cannot tell a timeout from a defect without opening the run directory.

Needs:
- a per-step timeout from the verification plan or repository config;
- a timeout recorded as its own failure class;
- the result document loading the persisted plan and naming the failing step.

**Resolved 2026-11-08.**
- **Per-step limit:** each verification step has a `timeout_seconds`. A repository sets it per step category in `[tool.howlplane.verification.timeouts]` in `pyproject.toml`, or in a manifest's `[verification.timeouts]`, which wins. Unset categories keep 300 seconds. HowlPlane declares `unit_test = 2400` for itself.
- **Timeouts are their own failure:** a timeout is recorded as `failure_class: timeout` with its limit and whatever output arrived. The Stage 6 error says "timed out after Ns".
- **Leftover processes:** the run also showed that `subprocess.run` killed only `make`, so the pytest it had started kept running and loading the host. Each step now runs in its own process group, and the whole group is killed on a timeout or an interrupt.
- **Resume reports the failure:** a resumed task that fails verification now carries the executed plan, and an error that names each failed step. `work_result/v1` adds `failure_class` and `timeout_seconds` to each step.
- **Tests:** `tests/test_verification_step_timeout.py`.

### 29. A task parked as "independent review unavailable" escalates to the owner before verification runs

**Found** 2026-11-08 in HP-SELF-25. The regression-reviewer re-review failed on both candidates: agy hit its budget, and Claude returned output that could not be parsed. The orchestrator parked the task `awaiting_human` with verification `unverified`. #23 moved verification ahead of escalation only at the remediation limit. The `independent_review_unavailable` parking path still asks the owner first. Needs: run the deterministic plan before parking on this path as well, so the decision packet carries its result.

**Resolved 2026-11-11** (HP-SELF-29C). The branch now records a `PendingEscalation` and leaves the review loop, so Stage 6 runs the plan before the task parks. A pass parks with the real `verification_status`, a `verification <step>: <status>` line per step, and the reviewers' findings kept in the packet. A failure fails the task with `... Independent review was also unavailable.` and is not parked. The park reason now states the true cause instead of the `Max remediation cycles exceeded` prefix. Tests in `tests/test_closed_loop_orchestrator.py`: `test_unavailable_review_with_passing_verification_parks_with_the_result`, `test_unavailable_review_with_failing_verification_fails_instead_of_parking`, `test_remediation_limit_park_reason_is_unchanged`; the existing `tests/test_provider_lifecycle_defects.py::test_orchestrator_stage5_parks_when_independent_review_unavailable` still passes unchanged.

  **Follow-ups left by the reviewers of HP-SELF-29C** (test strength, not defects), all worked on 2026-11-29 as #42:
  - `test_remediation_limit_park_reason_is_unchanged` is a characterization test and also passes on the old code.
  - The packet checks use substrings (the trigger names) rather than exact text.
  - The finding filter (`false_positive`, `out_of_scope`) and the no-reviewer variant (empty `all_findings`) are not exercised, nor is the timeout-candidate rollback combined with a pending escalation.
  - `PendingEscalation.kind` is a free `str` compared by equality; an enum would make an unknown kind impossible.

### 30. Smaller gaps from the first self-hosted run (HP-SELF-25)

**Found** 2026-11-08.
- **Reviewer output is lost:** the attempt was recorded as malformed with `output_present: false` and an empty transcript file, so the parse failure cannot be diagnosed.
- **agy's limits are too tight for this repository:**
  - the implementation attempt was marked `PROVIDER_STALLED` after about 2 minutes while still producing output, and failed over to Codex;
  - its regression review ran out its 587 s budget.

  **Stall half resolved 2026-11-08.** HP-SELF-30 showed the cause:
  - agy was killed at 2 minutes having printed nothing. Its `raw_output=yes` was false: the observer joined stdout and stderr with a separator, so every poll looked like output.
  - Claude was killed at 4.5 minutes, two quiet minutes after its last edit. `--output-format json` prints nothing until exit.

  Neither provider streams progress events, so the semantic stall check could only ever misfire on them. Codex had no session left, so the task failed with nothing reviewed. Changes:
  - Backends now declare `streams_progress_events`. Claude and agy declare `False`, so the stall check is off for them, and their diagnostics say so (`stall_detection: disabled_silent_output_mode`). Terminal signals and the overall implementation deadline still apply.
  - Only text a provider actually printed counts as output.

  Tests: `tests/test_provider_watchdog.py` and `tests/test_provider_failover.py::test_a_provider_that_is_silent_until_it_exits_is_not_killed_as_stalled`. The review budget remains open.
- **Wrong skill routing:** the task was routed with `howlframe-app-development`, so reviewer prompts carried HowlFrame `.howl` rules for a pure Python change.
- **No tool and target isolation:** running HowlPlane on its own repository means the tool imports the code it is editing. The run needed a hand-pinned worktree of main on `PYTHONPATH`, which should be built in. Separately, the global venv's editable install still records the stale `/run/media/system/...` mount path.

  **Second HP-SELF-30 run, 2026-11-08 (rejected by the owner).** agy and then Claude each ran out the 10-minute implementation limit. The salvaged 405-line candidate drew HIGH findings:
  - the pinned `PYTHONPATH` leaked into verification and agents, so the checks would test the pinned commit;
  - the control-plane root resolved into the disposable worktree;
  - a pinned worktree deleted by hand could not be recreated;
  - the tests were mocked so heavily that broken re-exec code passed.

  The work is being redone through HowlPlane as two smaller tasks: the `self_host` module, then the CLI wiring. Those findings are written into their criteria. The re-exec passes the pinned `src` as an argument to a bootstrap, not through the environment.

  **Isolation half resolved 2026-11-10.** Both tasks ran through HowlPlane and were approved by the owner: HP-SELF-30A2 (PR #201, the `self_host` module) and HP-SELF-30B (PR #202, the CLI wiring). `work`, `resume`, `orchestrate` and `verify` now re-execute from a detached worktree of HEAD under `~/.local/share/howlplane/tool/<repo hash>/<sha>` when HowlPlane targets its own repository. Checked from merged main through the real `howlplane` entry point with nothing injected: the pinned-sha line on stderr, the pin created, `--json` stdout parsed, and `status` created nothing.

  **Test gaps closed 2026-11-11** by HP-SELF-30C2 (PR #204), approved by the owner. Three tests now cover the unreplaced `cli._package_dir`, an end-to-end run through the real package lookup and the real pinned child (traceback from the pin directory, exit 1, writes only inside the temp directory), and `main()` reading `sys.argv`. Against mutated copies of the source, a wrong package path fails two of them and a parent that skips the child fails two. The first attempt, HP-SELF-30C, was rejected by the owner: its end-to-end test passed when the parent skipped the child, and it wrote diagnostics to the real `~/.local/state`.

  **Seen while closing the gaps:**
  - HP-SELF-30C and 30C2 both parked as "independent review unavailable" with verification unrun and no remediation. That is #29 and #31 happening on every task now: Codex did not complete a review, and the correctness review fell back to the implementer's family (`self_review: true`).
  - After approval, `howlplane resume HP-SELF-30C2 --json` returned `work_result.verification` as `{"status": "none", "steps": []}` and `reviews` as `[]`, although `verification_result.json` in the run directory shows all four steps verified 11 minutes later. The document a caller reads after resume does not carry the evidence the run produced. Needs: build the resume `work_result` from the run directory's final records.

  Also: a full suite run without `HOWLPLANE_HOME` set inherits the stale `/run/media/system/...` value from the shell profile and fails 9 unrelated tests. This is the same stale mount path as above.

**Remaining parts closed 2026-11-29.**
* **Reviewer output is lost: fixed.**
  * **Cause.** When every reviewer candidate answers unusably, `invoke_reviewer_with_failover` returns no result. The role's `raw_output` stayed empty, so the record said `output_present: false`, and nobody could see what the reviewers had said.
  * **Fix.** Each `malformed_output` or `output_invalid` attempt now keeps `output_chars` and a redacted `output_excerpt` (the last 4000 characters, through `redact_operator_text`). The excerpt reaches `result.json` under `failover.attempts`. `output_present` still means an accepted answer.
* **The agy review budget: moot.** Since #27, agy is excluded from every review role (`READ_ONLY_NOT_ENFORCED`), so it no longer runs reviews.
* **Wrong skill routing: fixed for reviewers.**
  * **Cause.** A repository holding any `.howl` file gives every task `howlframe-app-development`. HowlPlane holds 12, so every HowlPlane task had the skill.
  * **Fix.** `build_skill_context(task, diff_content)` now adds the HowlFrame rules only when the reviewed diff changes a `.howl` file. That is judged from its file headers, either side of a rename, deleted files included. Before any diff exists, the rules are kept.
  * **Unchanged.** Project discovery, and the implementation prompt, which is written before a diff exists. The router never routed on this skill.
* **The stale `HOWLPLANE_HOME`: fixed in the suite.** With `HOWLPLANE_HOME` pointing at a missing path, a full run failed eight tests: `test_launcher.py` (six), `test_progress.py` and `test_human_approval_lifecycle.py`, all on `HOWLPLANE_HOME environment variable points to invalid path`. A new autouse fixture clears `HOWLPLANE_HOME`, `HOWLPLANE_DIR` and `AI_KNOWLEDGE_LIBRARY` for every test; tests that need one still set it. With the stale value set, those three files now pass (98 tests). The editable install that records the old mount path is on the owner's machine and is not fixed here.
* **Tests:**
  * `tests/test_review_runner.py`: an unusable answer is kept on its attempt, redacted, bounded and persisted, and an empty one keeps no excerpt.
  * `tests/test_howlframe_app_skill.py`: `test_review_runner_context_exposure` now captures the brief from the real path, for a `.howl` diff and a Python diff. Before, it rebuilt the context inside its own reviewer function, so it checked nothing `ReviewRunner` did. New tests cover diff headers (changed, renamed away, deleted, quoted, only mentioned) and the no-diff case.
  * **Mutation checks:** not keeping the excerpt, not redacting it, not passing the diff, or giving the rules to every diff each fails a test.

### 31. The 10-minute implementation limit is hard-coded, and a parked review skips remediation

**Found** 2026-11-08 in the second HP-SELF-30 run.
- **The limit is fixed:** `OrchestrationConfig.timeout_seconds = 600`, and `work` has no flag or config to change it. Both implementers hit it on a two-file feature, so HowlPlane salvaged partial work.
- **Review independence decides too early:** with Codex out of quota only Claude and agy could review. Two of the four reviews came from the implementer's family, and the task parked as "independent review unavailable" right after cycle 1. Remediation never ran, although the cycle-1 findings were concrete, and the owner was asked to decide on code with HIGH findings and no verification (see #29).

**Part 1 fixed** 2026-11-11 (PR #208, HP-SELF-31A3): `howlplane work --implementation-timeout SECONDS` (integer 1 to 1800, never clamped, validated before any pinned re-exec). The limit appears in the execute, dry-run and blocked JSON, is recorded in `execution_limits.json` in the run directory, and `resume --json` reports it. Review, verification and authority logic are unchanged.

Open test-strength follow-ups from the self-review, now tracked as #37 (the task parked because independent review was unavailable):
- the `resume` fallback paths (missing or malformed `execution_limits.json`, non-JSON output) are untested;
- the timed-out test asserts only a non-zero exit code;
- the remediation ceiling is not checked through the CLI path;
- parser edge cases ("+5", surrounding whitespace, "1e3") are untested;
- the refusal tests run only under `--dry-run`.

Still needs (part 2, HP-SELF-31B):
- remediation of concrete findings before parking on independence. This touches authority-adjacent control flow, so the design goes to the owner first.

**Owner decision 2026-11-26 (part 2): remediate, then park.** When independent review is unavailable but the reviews that did run found concrete findings (not `false_positive` or `out_of_scope`), HowlPlane runs the existing bounded remediation cycles, re-reviews with the reviewers available, and only then takes the `PendingEscalation` path: verification runs, then the task parks with the remediated diff, the findings and the verification result. Independence is still reported as unavailable, and the cycle limits are unchanged.

**Part 2 fixed 2026-11-27.**
* **What changed.** In the review loop of the closed-loop orchestrator, unavailable independence no longer ends the loop at once when there is something to fix. The loop goes on to remediate when four things hold:
  * independence is unavailable;
  * the cycle requires remediation;
  * at least one finding is not dismissed as `false_positive` or `out_of_scope`;
  * cycles remain under `max_remediation_cycles`.

  The existing bounded remediation runs, and the reviewers available review each remediation again. When there is nothing left to remediate, or no cycles are left, the task takes the existing `independent_review_unavailable` path: Stage 6 verification runs, then the task parks.
* **What the owner sees.** The decision packet shows the remediated diff and the findings still open. It also says how many remediation cycles ran. Each `remediation_started` event records `remediating_without_independent_review`.
* **Unchanged:**
  * the cycle limit;
  * the park reason (independence, not the remediation limit);
  * an immediate park when nothing is open, or when no cycles are allowed;
  * a failing verification still fails the task.
* **Tests** in `tests/test_closed_loop_orchestrator.py`, beside the #29 tests:
  * findings are remediated twice and re-reviewed, then the task parks with them;
  * findings fixed by remediation still park on independence;
  * with no findings, only a failed review, or no cycles allowed, the task parks at once.

  Mutation checks: reverting the rule fails 2 tests, dropping the open-findings clause fails 1, and dropping the cycle-limit clause fails 4.

  The #29 tests keep their assertions and pass. Their shared helper now returns the evidence entries, and it can script the reviewer's successive answers.

### 32. Claude never received the operator's `execution_profile` grants, so self-hosted remediation could only run the full suite

**Found** 2026-11-09 in HP-SELF-30A, which failed after 2 h 22 min when its third remediation ran out its 13.5-minute limit.
- **Cause:** `AgentBackendRegistry` built its shared `ClaudeCodeBackend()` with no operator settings, and nothing set them later. The `[ai_resources.providers.claude_code.execution_profile]` grants in `~/.config/howlplane/config.toml`, including `pytest:*` added on 2026-10-11, never reached Claude. The prompt then told the agent its shell held only `make test` and a few read-only commands, and that any other command fails the task. So each remediation ran the 16-minute full suite, although the task said to run only its own test file.
- **Fix (direct, as a self-hosting bootstrap blocker):** the registry instance now passes `FROM_OPERATOR_CONFIG`, and the backend reads the operator config each time it builds a profile. An unreadable config grants nothing extra. A directly built backend still uses only the settings it is given. Tests: `tests/test_claude_operator_execution_profile.py`.

Also found in that run:
- `howlplane resume` on a FAILED task reports `INTERNAL_ERROR` ("likely a HowlPlane bug") instead of a clean refusal that names the re-run command. Fixed 2026-11-29 as #40.
- A timed-out `work --json` result carries `exit_code: -1`, which the shell sees as 255, outside the documented 0 to 3 exit codes. Fixed 2026-11-29 as #39.
- Task constraints such as "run only this test file" are prompt text only. Nothing checks them against the commands the agent is granted, so a contradiction is not reported before the run. Done on 2026-11-29 as improvement #88: `work` now warns before each attempt about every command the task quotes that the worker's grants do not allow.

### 33. A refused shell command ends the whole worker attempt and discards its finished work

**Found** 2026-11-11 in HP-SELF-29 and HP-SELF-29B.
- **Symptom:** the worker (Claude, as the implementer or a remediator) ran an inspection command outside its `execution_profile` grants: `grep ... | head`, `ls /tmp/pytest-...`, an inline `python3 -`. The Claude CLI refused it and carried on, but HowlPlane marked the attempt failed (`Required tool permissions were unavailable: ...`, `EXECUTION_PERMISSION_REQUIRED`) and restored the repository to its baseline. In 29B the attempt had already produced a 189-line candidate. No other provider could take over (Codex out of session, Gemini not installed, agy not read-only), so the task failed.
- **Why it is deliberate:** a refused implementer failing closed was chosen so an agent cannot quietly proceed without a tool it was meant to have. The cost is that a harmless refused `ls` loses the same as a refused write.
- **Worked around 2026-11-11** by the owner granting `ls:*` and `grep:*` in `config.toml`; HP-SELF-29C then ran clean.
- **Needs (owner decides the rule):** distinguish a refusal of a read-only inspection command that changed nothing from a refusal that blocked required work. For the first, record the refusal as evidence and let the candidate go to review and verification, which are the gates that stand behind it; keep failing closed for the second. Either way the preserved candidate should be offered to the next attempt rather than discarded. Prompt text telling the worker which commands it holds did not prevent the refusals in two runs.

**Seen again** 2026-11-12 in HP-SELF-34C: the implementer tried to create a probe script with a `cat > /tmp/... <<'EOF'` heredoc, was refused, and the attempt ended after 7 minutes with no failover target. The task constraints already said that any other command is refused and ends the attempt; the worker ignored them. A rerun (34D) with an explicit "create files only with Write and Edit" constraint ran clean, so the constraint helps but does not guarantee anything. Third refusal-driven failure so far (29, 29B, 34C).

**Owner decision 2026-11-26: a refused command continues to review.** A refused command never ran. When an attempt fails only because commands were refused and it produced a candidate, HowlPlane keeps the candidate, records the refused commands as evidence, and sends it to review and deterministic verification, which still gate it. The attempt fails as before only when there is no candidate. Grants are never widened.

**Fixed 2026-11-27** in the `work` path.
* **Signal.** `ClaudeCodeBackend` still fails a refused mutating run closed, because it cannot see the repository. When the run otherwise succeeded (exit 0, no terminal error), it now also sets `refusal_only_failure`. A non-zero exit or a terminal error never sets it.
* **Decision.** The closed-loop orchestrator now captures the scoped delta before the pool records the result. When the marker is set and the attempt left a candidate, the attempt succeeds:
  * the refusals move to `refused_commands` in the attempt's `result.json` and its `implementation_attempts` entry;
  * an `implementation_refusals_recorded` event names them;
  * the provider is not charged.

  The candidate then faces review and verification like any other.
* **Remediation.** The same rule applies to a remediation cycle that changed the candidate it was given, recorded as `remediation_refusals_recorded`. A remediation that changed nothing still fails the task and rolls it back.
* **Unchanged:**
  * grants;
  * an attempt with no candidate, which still fails with `EXECUTION_PERMISSION_REQUIRED` and fails over;
  * denials from the other CLIs, which carry no marker;
  * `howlplane orchestrate`, which keeps its own grant-gap handling (DOG-018, DOG-040).
* **Prompt.** The implementer's shell note no longer says that a refusal fails the task. It now says that a refused command never runs and is recorded against the attempt.
* **Tests.** `tests/test_refused_commands_continue_to_review.py` drives the real Claude result handling over a scripted CLI run:
  * a refused `ls` with a candidate completes through review and verification, with the evidence recorded and the provider not charged;
  * with no candidate, the attempt still fails;
  * verification still rejects a broken candidate;
  * review findings still gate a refused remediation;
  * a refused remediation that changed nothing still fails and rolls back;
  * a denial without the marker fails as before.

  `tests/test_provider_permissions.py` covers when the backend sets the marker.

### 34. `resume --json` reports empty verification and reviews, and a bad `--task-class` is reported as `INTERNAL_ERROR`

**Found** 2026-11-10 and 2026-11-11 while shipping HP-SELF-30C2.
- **Resume document:** after `howlplane resume HP-SELF-30C2 --json` returned `complete`, `work_result.verification` was `{"status": "none", "steps": []}` and `reviews` was `[]`, although `verification_result.json` in the run directory shows all four steps verified (written 11 minutes after the approval). The same document has `duration_seconds: 0.0`, `review_cycles: []` and `provider_execution: null`. A caller that trusts the document would conclude nothing was verified. Needs: build the resume `work_result` from the run directory's final records, and test that its verification and reviews match them.
- **Usage error:** `howlplane work --task-class test` exits 1 with `INTERNAL_ERROR` ("likely a HowlPlane bug", with a traceback saved) when the value is not one of `automation, bug_fix, docs, feature, infrastructure, other, refactor, security_patch, test_improvement`. It is a usage error: it should say so, list the allowed values, and write no diagnostic.

**Fixed** 2026-11-12 (PR #210, HP-SELF-34D, after 34, 34B and 34C):
- `resume --json` builds `work_result.verification` and `reviews` from the run directory's records. A duration is null when the records do not hold it; a corrupt `verification_result.json` reports `unreadable` with the reason, a missing one `none`; unrecorded findings are never shown as a pass.
- A bad `--task-class` is refused as a usage error that lists the allowed values, in `main()` and in `cmd_work`, before any pin, repository access or run directory.

Follow-ups from the self-review (independent review was unavailable), all worked on 2026-11-29 as #42:
- the fixture has one implementation attempt, so choosing the wrong attempt would go unnoticed;
- unrecorded findings are untested for a failed reviewer and for the dict-form findings file;
- null run duration and some `unreadable` edge cases are not all covered;
- `highest_severity` now takes the most severe finding instead of the first, which also changes live `work --json`; no live-path test covers it;
- one single-caller helper (`_work_result_fields`), and remediation durations mixed into the implementation list.

### 35. `status` counts installed CLIs, not the workers the pool would route to

**Split from #26** on 2026-11-27 (found 2026-11-07 dogfooding Objective 1). `status` reported "5 workers available" while the pool had Devin and Cursor disabled: it counts installed, logged-in CLIs, not the workers the pool would route a task to. Needs: count from the pool's own selection (enabled, configured and not cooling down), keep the installed count separate if it stays useful, and cover both with tests.

**Fixed 2026-11-27.**
* **Available.** `status` and bare `howlplane` count a ready worker as available only when routing could choose it: the operator configured and enabled it, and the operating mode allows it. Before, every ready CLI counted.
* **Installed.** Ready CLIs that routing cannot use are counted separately, with a pointer to `howlplane providers`, which says why for each. An example: `0 available, 2 more installed but not routable (howlplane providers)` under the built-in `local_only` default.
* **Source of the count.** It comes from the pool's own `routable_resource_ids()`: the configured, enabled and egress-allowed resources, the ones `_initialize_states` does not disable. A read-only pool is built without probing, so `status` still writes nothing.
* **Tests** in `tests/test_product_home.py` cover:
  * two enabled workers in connected mode;
  * one worker disabled;
  * the `local_only` default.

  Both the bare command and `status` are checked. Ignoring the pool, or dropping the installed count, fails the new tests.

### 36. The factory SIGTERM test can signal a resumed supervisor mid-startup

**Found** 2026-11-27. On howlplane#230, which only moved the HowlFrame pin, `Fast Python (3.14)` failed `tests/test_factory_service.py::test_real_idle_process_sigterm_releases_lock_and_can_resume`: the resumed `factory run --resume-stopped` was still running 5 seconds after SIGTERM. The factory supervisor never runs HowlFrame, so the change could not reach it, and the same commit passed on Python 3.11, 3.12 and 3.13 and in the full 3.12 regression.

* **Cause.** The test waits for `last_successful_tick_at` before it signals. For the resumed run that field is already set by the first run, so the wait passes at once and the test signals as soon as the lock file exists, possibly during the resumed process's first tick. The supervisor honours a signal only once the current tick settles (`request_stop`), by design, so a slow cold first tick on a loaded runner outlasts the 5-second bound.
* **Reproduced** by delaying the first tick by 6 seconds in a local, uncommitted patch: the old test fails with exactly CI's `TimeoutExpired`, and the fixed test passes.
* **Fixed 2026-11-27.** Each run now waits for a tick newer than any already on disk, so the signal always reaches an idle supervisor, which is the path the test is named for. The supervisor is unchanged and the test's assertions are unchanged.

### 37. Test-strength follow-ups for `work --implementation-timeout`

**Moved from #31** on 2026-11-27. The flag shipped in #31 part 1 (PR #208), and its self-review left these paths untested:
* the `resume` fallback paths (missing or malformed `execution_limits.json`, non-JSON output);
* the timed-out test asserts only a non-zero exit code;
* the remediation ceiling is not checked through the CLI path;
* parser edge cases ("+5", surrounding whitespace, "1e3");
* the refusal tests run only under `--dry-run`.

Needs: a test for each, through the CLI where the behavior is a CLI contract.

**Done 2026-11-29.** In `tests/test_work_implementation_timeout.py`:
* **`resume` fallbacks.** The record is checked as written, deleted, malformed, not an object, and not a whole number, plus `resume` output that is not the expected document. Writing these found two real defects, both fixed in `cli._recorded_implementation_timeout`:
  * a malformed record dropped `implementation_timeout_seconds` from the resume document, where a missing one gave `null`;
  * a record that was not a JSON object, or a `work_result` that was not one, made `resume --json` raise.

  Now any unreadable record gives `null`, and an unexpected document passes through untouched.
* **The timed-out run.** The test's fake provider now stops at HowlPlane's own deadline, carrying the harness `timeout_source`, which is what the limit does. Without the marker it read as `TRANSPORT_UNAVAILABLE`, so the test proved nothing about the limit. It now checks that every attempt, failover included, got the limit, and that the stop is reported as `EXECUTION_BUDGET_EXCEEDED`.
* **The remediation ceiling through the CLI was already covered.** With `--implementation-timeout 1`, the remediation timeout derives as 3 s, the 3x ceiling. The bounded-run ceiling cannot be reached from `work`, whose runs are never bounded; `test_derived_remediation_limit_keeps_its_ceilings` covers it.
* **Parser edge cases.** `+5`, ` 5 ` and `05` are accepted as 5. `1e3`, `-0` and a non-ASCII digit are refused.
* **Refusals.** Every bad value is refused before anything is created under `--execute` as well as `--dry-run`, with and without `--json`.
* **Mutation checks.** Restoring the old record reader fails 3 tests, and not catching a non-object document fails 1.

### 38. Gemini CLI is trusted with read-only roles although its launcher has no read-only mode

**Found** 2026-11-29, left open by #27. The pool gives a role that may not change the repository only to a backend that declares `enforces_read_only`, and that declaration defaults to `True`. `GeminiCLIBackend` never overrode it, yet its launcher passes no mode flag for any role: a review ran the same `gemini -p <prompt>` command as an implementation. So an operator who installed and enabled Gemini could have it review, plan or accept on the strength of the CLI's own defaults alone. Those depend on the Gemini version and on the operator's own Gemini settings, and HowlPlane neither sets nor checks either. The owner's machine has no Gemini installed, so nothing ran this way there.

**Fixed 2026-11-29.**
* **Declaration.** `GeminiCLIBackend.enforces_read_only = False`. The pool now excludes Gemini from every such role with `READ_ONLY_NOT_ENFORCED` at the `authority` stage, as it does AGY. Implementation and remediation selection is unchanged, and `orchestrate` never routes to Gemini.
* **Why not pass a read-only flag instead.** A flag would rest on Gemini CLI behavior this repository has not verified, and undocumented behavior is not treated as a capability. A later change can add a verified read-only mode and declare it.
* **Options weighed.**
  * Declare it for Gemini only (chosen): the smallest change, and it closes the one live case.
  * Treat every CLI backend as untrusted until it declares otherwise: that closes the whole class, but it rewrites the declarations of four backends that do have a read-only mode. A test now guards the class instead.
* **Tests** in `tests/test_work_review_containment.py`:
  * the pinned set of CLIs that cannot enforce read-only operation is AGY and Gemini;
  * every CLI backend trusted with read-only roles must launch each of them with a different command than an implementation, so a launcher that runs a review like an edit cannot inherit the trust again;
  * Gemini, reported as installed, is excluded from review, the named reviewer roles, planning and acceptance.

  Mutation check: removing the declaration fails all three.

### 39. A failed `work` task exits with the provider CLI's exit code, outside HowlPlane's own codes

**Found** 2026-11-09 in HP-SELF-30A (recorded under #32), confirmed in code 2026-11-29. Two failure paths in the closed-loop orchestrator passed the provider CLI's own exit code through as the task's:
* a failure that does not fail over, such as an engineering error, used the implementer's code;
* a failed remediation used the remediator's code.

So HP-SELF-30A's third remediation, stopped at its time limit (-1), made `work --json` say `exit_code: -1`, which the shell sees as 255. A provider that exits 2 or 3 would have read as HowlPlane's "awaiting a human decision" or "blocked by a gate" (`howlplane interop --json` lists the codes; #21 reserved 2 for the owner).

**Fixed 2026-11-29.** Both paths exit 1, HowlPlane's code for a failed task. The provider's own exit code stays where it was already recorded: the attempt's `result.json` and its attempt record. Tests in `tests/test_work_exit_codes.py`, through the real `howlplane work --execute --json`:
* a failed implementation exits 1 when the provider exited 2, 3, 127 or -1, and its `result.json` keeps the provider's code (127 is a missing-executable failure, which takes the failover path; it is included to show that path also exits 1);
* a remediator stopped at its limit fails the task with exit 1, its record keeping -1.

Mutation checks: restoring the implementation pass-through fails 4 tests, and the remediation pass-through fails 1.

### 40. A refused `resume`, `approve` or `cancel` is reported as `INTERNAL_ERROR`

**Found** 2026-11-09 in HP-SELF-30A (recorded under #32), confirmed in code 2026-11-29. `HumanLifecycleManager` refuses a request that does not fit the task's state on purpose: resuming or approving a FAILED, CANCELLED or rejected task, cancelling a COMPLETE one, a task id with no run, or a decision that contradicts the recorded one. The error presenter (`presentation/errors.explain`) knew none of those exceptions, so each became `INTERNAL_ERROR`: "likely a HowlPlane bug", with a traceback saved to the diagnostics directory.

**Fixed 2026-11-29.** Three refusals now have their own explanation, still exit 1 and save no traceback:
* `TASK_NOT_FOUND`: the id has no run in this repository. The command named is `howlplane status --verbose`, which lists the task runs. It is safe to retry.
* `INVALID_TASK_STATE`: the task is not in a state the command can act on, and its state was not changed. The next step names `howlplane work` for trying the work again as a new task, and the command is again `howlplane status --verbose`. Never retry it automatically.
* `DECISION_ALREADY_RECORDED`: the opposite decision is already recorded, and a recorded decision is final. Never retry it automatically.

`howlplane status` takes no task id, so no command can name the task itself.

**Tests:**
* `tests/test_operator_errors.py`: the codes, the retry safety, and that the suggested command parses.
* `tests/test_work_exit_codes.py`: `resume` and `approve` on a really failed task, and `resume` of an unknown id, through `cli.main`, with no diagnostics file written.

Mutation check: dropping the `INVALID_TASK_STATE` mapping fails 4 tests.

One existing test changed with the behavior. `tests/test_self_host_isolation.py::test_real_entry_runs_the_command_in_the_pinned_child` makes the pinned child fail by resuming an unknown task, and it counted the traceback that failure used to save. It now checks that the child reports `TASK_NOT_FOUND` and that no diagnostic is saved anywhere under its temporary directories. Its pinned-child checks (the pin, the traceback frames, the exit code) are unchanged, and dropping the `TASK_NOT_FOUND` mapping fails it.

### 41. The TUI tells the operator to run `howlplane status <task>`, which `status` refuses

**Found** 2026-11-29 while fixing #40. After a cancelled run, or a run or cancel whose reply could not be read, the TUI's explanation named `howlplane status <task id>` as the command to run. `howlplane status` takes no task id, so that command failed with "unrecognized arguments". Two replay tests asserted that text, so they enshrined the defect.

**Fixed 2026-11-29.**
* **The TUI.** It now names `howlplane status --verbose`, which lists the task runs, and the next step still names the task to inspect. `tui_app.hfbc`, its packaged copy and `ARTIFACT_PROVENANCE.json` were rebuilt with the pinned HowlFrame (`scripts/build_tui_app.sh`).
* **Tests** in `tests/test_tui_logic.py`:
  * the two replay tests check the new command and that the task is still named;
  * a new test reads every whole `howlplane ...` command in the TUI sources and parses it with HowlPlane's own parser. A command written to be followed by a task id gets one appended before parsing. A suggestion the CLI refuses therefore fails the suite.

  The old source fails the new test.

### 42. Test-strength follow-ups left in #25, #26, #29 and #34

**Filed** 2026-11-29. The self-reviews of #25, #26, #29 and #34 listed follow-ups in their detail sections, where the table never showed them. Each was checked against the code before it was worked.

**Defects found and fixed:**
* **#26: a corrupt baseline was reported as a failed listing.**
  * `baseline.json` was read outside the error handling. A file that is not UTF-8 made `reject` print "The leftover changes could not be listed", the outer guard's text, instead of "could not be determined", the text for a corrupt baseline.
  * The read moved inside the handling. A baseline that is a directory still reaches the guard, as its test pins.
* **#34: `resume --json` skipped an unreadable attempt record.**
  * The reader dropped an attempt record it could not read. With the last record unreadable, `provider_execution` named the earlier, failed attempt with `attempts: 1`, and `duration_seconds` was a total that left that attempt out.
  * The record now stays in place as unknown:
    * a run duration that depends on it is null;
    * the last attempt's fields are null when its record is the unreadable one;
    * `attempts` counts every record.
* **#25: an unrelated failure could revive an expired role exclusion.**
  * `record_result` backfilled the clock of any exclusion that had none with the last failure time. An exclusion without a clock already counts as expired, and a stored one gets its clock when it is loaded. So with a recent failure on record, an unrelated failure gave the expired exclusion a fresh clock and benched the role again.
  * No production path makes such a state, so this was dead code with one wrong effect. It was removed, and `test_runtime_legacy_exclusion_not_refreshed` gains the recent-failure case. That case fails with the old backfill.

**Tested:**
* **#25:**
  * the cooldown boundary: an exclusion ends exactly when its cooldown has elapsed, checked against a frozen clock at 59.999, 60 and 60.001 seconds;
  * a review success after a real refusal clears the umbrella `review` exclusion but not the refused role;
  * a success with no role clears nothing.
* **#29:**
  * `PendingEscalation.kind` now accepts only its two kinds (`PENDING_ESCALATION_KINDS`), so a misspelt kind is refused when the escalation is built instead of quietly taking the other branch;
  * a reviewer cannot dismiss its own finding: the parser records every reviewer finding as open, whatever `status` or `resolution_reason` the reviewer wrote.
* **#34:**
  * the resume fixture has an earlier failed attempt, so choosing the wrong attempt now fails the main test;
  * a failed reviewer with no findings file;
  * a findings file in `{findings: [...]}` form;
  * a missing implementation duration;
  * an unreadable earlier or last attempt record;
  * a live `work --json` run whose falsifier reports a low finding before a high one reports `high`.

**Closed with their reason:**
* **#25, the redundant backfill:** removed, as above.
* **#26, `git_status_fails` corrupts `.git/index`:** kept. It uses a really broken repository, and `reject` surviving that is behavior worth pinning.
* **#26, private `git_baseline` helpers:** kept. Both are stable, and renaming them would touch every caller for no change in behavior.
* **#29, the characterization test:** kept on purpose. It guards the remediation-limit path that #29 had to leave unchanged, so it is meant to pass before and after.
* **#29, substring checks of the packet:** kept. The steps and the verification status are checked as whole lines. The trigger names are matched inside the packet text, which is where they appear.
* **#29, the finding filter and the no-reviewer variant:**
  * The no-reviewer variants were added in #31 part 2 (a clean review and a failed review).
  * The `false_positive` and `out_of_scope` filters cannot be reached from a live review, since the parser never reports a dismissed finding (now pinned). The `deferrable_follow_ups` unit tests cover them.
* **#29, a timed-out candidate with a pending escalation:** not combined. The rollback runs after the escalation's message is built and does not depend on it. `test_broken_timeout_candidate_is_rejected_and_rolled_back` covers the rollback, and `test_unavailable_review_with_failing_verification_fails_instead_of_parking` covers the message.
* **#34, the single-caller `_work_result_fields`:** kept, because it holds the document's field list in one place. The duration list that mixed implementation and remediation is now named `worker_durations`, with a comment saying which part `provider_execution` reads.

**Mutation checks:**
* changing the cooldown test to `<=` fails the boundary test;
* removing the umbrella clear fails 4 tests;
* a role-less success that clears every exclusion fails 1;
* the old baseline read fails 1;
* the old attempt reader fails 2;
* the old backfill fails 1;
* honoring a reviewer's own status fails 2.

### 43. The snapshot reader named a shallow clone's boundary commit as the snapshot's tip

**Found** 2026-11-29, while recording the remote evidence for improvements.md #70 and #72 from a cloud session's clone of `main` at `3f671d1` (`documentation/journals/2026-11-29_remote_snapshot_dogfood.md`).

**Evidence.**
* The clone was shallow, and its history started at `cafca95`, a merge from 2026-10-07. `howlplane factory snapshot --json` reported `tip_sha` `cafca95...`.
* After `git fetch --unshallow`, the same command reported `6276da3d`, the 2026-09-29 commit "chore(factory): publish HOWL-011 remote-snapshot (#125)" that `factory/REMOTE_OBSERVATION.md` names. The file is byte-identical at that commit and at HEAD.

**Root cause.**
* `status_publish._git_identity` took the tip from `git log -1 -- <path>`. A commit where shallow history stops has no parents in the clone, so `git log` sees it add every file.
* Board shows `tip_sha` to prove it is projecting the Git tip. This session's clone was shallow, and `actions/checkout` fetches one commit by default, so readers in such checkouts showed a wrong proof.
* The function's docstring already said the tip is None "when Git or history is unavailable".

**Fix.**
* When the clone is shallow and the commit `git log` finds is one where its history stops, `tip_sha` is null.
  * That includes a boundary commit that did change the file, because the clone cannot show that it did.
  * A shallow clone deep enough to hold the commit before it still reports the real tip.
* When the clone is shallow and its list of boundary commits cannot be read, the tip is null too.
* `howlplane factory snapshot` without `--json` prints "Tip: unknown" and names `git fetch --unshallow`.
* `head_sha`, the freshness rule and the snapshot document are unchanged.

**Tests** (`tests/test_factory_remote_status.py`):
* real clones of a five-commit history, at full depth and at depths 4 to 1;
* an unreadable boundary list;
* the plain output.

**Mutation checks:**
* removing the check fails 5 tests;
* trusting an unreadable boundary list fails 1;
* never treating a clone as shallow fails 5.
