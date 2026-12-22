# Task Journal: OpenCode Integration and Adaptive Routing

## Summary

- **Task:** HP-OPENCODE-20261218, integrate the preserved OpenCode CLI with HowlPlane and improve provider replaceability
- **Status:** Blocked on owner billing and privacy verification plus the pre-existing HowlFrame TUI runtime
- **Started:** 2026-12-18
- **Agent and model:** OpenCode lead, `opencode-go/kimi-k3.1-pro`, harness supplied default effort
- **Base commit:** `b9ca7a14c14c710437694a5b45ae2b1d0d4d4289`
- **Actual repository and cwd:** `<howlplane checkout>`

## Pre-Flight Re-Evaluation

- **Model choice:** The lead uses the model supplied by the existing OpenCode session. The catalog verifies `low`, `high`, and `max` variants, with `max` as the catalog default. No effort selector was exposed by this harness, so no model restart or unsupported effort flag was attempted.
- **Skills routed:** `opencode`, `software_development`, `test_and_verify`, `cyber_security`, `quality_assurance`, `architectural_guardrails`, and `technical_writing`.
- **Free tools:** Existing OpenCode 2.6.4, Codex 0.178.0, Claude Code 2.1.352, AGY 1.6.0, Distrobox `devbox`, the checkout virtual environment, and the container Go 1.26.4 toolchain. No installation or upgrade is authorized or needed.
- **Host evidence:** The agent runs on Bazzite 45 directly. `devbox` runs Ubuntu 26.04. Both resolve `~/.opencode/bin/opencode` as version 2.6.4. The canonical host target is `~/.opencode/bin/opencode`, an x86_64 ELF executable. The repository mount is read/write in `devbox`.
- **Resource evidence:** About 4.4 GiB RAM was available at inventory, with an active QEMU workload. Verification remains serial. No heavy build was active.
- **Baseline defects:** The installed HowlPlane 0.1.0 entry point fails with `ModuleNotFoundError`. The host default Python lacks pytest and its Go wrapper targets a missing host binary. The existing virtual environment works inside `devbox`. These defects predate this task.
- **Baseline routing:** Connected mode selects AGY for a routine implementation objective. Claude Code and Codex are eligible. Gemini and local Ollama are unavailable, while Devin and Cursor are disabled or unconfigured.
- **Baseline tests:** `190 passed in 7.99s` for `test_agent_execution.py`, `test_ai_resource_pool.py`, and `test_agent_readiness.py` inside `devbox`.
- **Live catalog evidence:** `opencode models` lists `opencode-go/kimi-k3.1-pro`, `opencode-go/deepseek-v4.1-flash`, and `opencode-go/deepseek-v4.1-flash-fast`. The public Go model API verifies Kimi variants `low`, `high`, and `max`, with default `max`, and DeepSeek variants `low`, `high`, and `max`.
- **Privacy evidence:** Go documentation reports one shared allowance across paid models, rolling five hour, weekly, and monthly meters, and a supported usage endpoint. DeepSeek requires the workspace Global region setting. No Global enablement, active Go entitlement, or paid overflow state has been verified. Live OpenCode inference through HowlPlane is blocked pending owner verification.
- **Library conflict:** `documentation/model_tool_roster.md` contains a July model snapshot and no OpenCode route. Live catalogs supersede it. The roster will gain dated source commands instead of a fixed preference hierarchy.

## Architecture Decision

| Option | Pros | Cons | Disposition |
| --- | --- | --- | --- |
| Existing registry and backend with standalone OpenCode CLI | Reuses governance, capacity, checkpoints, failover, evidence, and rollback. Clear cwd and container locality. No new service. | JSON events and policy precedence are version dependent. | Selected for P0 |
| Direct OpenCode Go API | Direct usage and allowance metadata. | Requires direct credential handling, bypasses native harness execution, and creates a second execution contract. | Rejected for P0 |
| Shared OpenCode background service | Reuses existing sessions and service discovery. | Host versus container tool execution is ambiguous when home and XDG paths are shared. | Rejected for task execution |

## Team Assignment Manifest

| Lane | Objective | Harness, model, effort | Owned paths | Budget and state |
| --- | --- | --- | --- | --- |
| Lead baseline and P0 | Inventory, adapter contract, implementation, integration, acceptance, report | OpenCode, `opencode-go/kimi-k3.1-pro`, supplied default | Source and tests listed below, integration docs | Active, serial |
| Independent security review | Challenge policy, privacy, cancellation, fallback, and handoff design | Claude Code, `sonnet`, `high`, Claude Pro | None, read-only | Blocked by native 429 five hour limit. Zero tokens and no tool calls. No retry |
| Independent security review | Same frozen review brief and acceptance evidence | Codex, `gpt-6.2-sol`, `high`, ChatGPT authentication | None, read-only sandbox | One five minute session, active |
| AGY capability assessment | Verify actual model and quota interfaces, scheduler efficiency | AGY metadata only, no inference | None | `gemini-4-hydrogen-high` available. Gemini weekly 87 percent and five hour 47 percent remaining at observation. Claude and GPT pools 100 percent. No agent session launched |
| P1 core | Pool identity, deduplication, eligibility, error classification, reservation review | To be assigned only after P0 contract readiness | Disjoint lane required | Not started |

Only the lead changes ownership. No worker may spawn peers or background jobs. No helper writes to the repository. Secrets, credentials, unrelated dirty work, remote pushes, billing changes, paid overflow, and live benchmarks are excluded from every lane.

## Interface Contract v1 Frozen

1. Add an opt-in `opencode` resource through `AgentProfile`, `AgentBackendRegistry`, readiness `SPECS`, and the existing provider pool. Both legacy constructors must leave it unconfigured. Automatic selection and fallback are forbidden; only explicit planning selection is supported.
2. Require an exact configured `opencode-go/...` model, with an optional catalog variant. Do not use the OpenCode account default, another provider, a direct API key, or a free model fallback. Live dispatch also requires operator-recorded included entitlement, paid overflow disabled, model privacy, and region confirmations with observation timestamps. Stored authentication is not entitlement evidence. Only explicitly `public` or `synthetic` task content is eligible; unclassified content fails closed.
3. Invoke `opencode --standalone run` with argv, declared cwd, `--model`, `--format json`, `--archived`, the `plan` agent, and `--` before the prompt. Do not use `--auto`, `--worktree`, shell interpolation, or account switching.
4. Create a temporary global XDG policy per invocation. Retain the native data directory for authentication. Do not copy or modify credentials or user configuration. Pin the documented Go endpoint. Deny all non-Go providers and every file, shell, external directory, subagent, MCP, skill, plugin, web, image, video, and execution tool. P0 has no repository read, write, implementation, remediation, review, or automatic failover capability.
5. Pass a minimal environment without provider API keys or unrelated secrets. Set `OPENCODE_DISABLE_FREE_MODELS=1`. Redact the prompt from the durable command field.
6. Parse actual and documented JSON events defensively. Restore text, retain non-secret metadata only when observed, fail closed on structured errors, incomplete or malformed successful output, and model identity mismatch. Keep unknown telemetry unknown. The decoder's structured failure classification outranks generated text.
7. Reuse existing timeout, classification, and evidence paths. Use a streaming launcher with bounded output and process group cancellation before any result is returned. P0 does not hand off to another provider.
8. Preserve existing route preferences and behavior for every provider that is not explicitly enabled or removed by the operator. Live evaluation uses only a fixed synthetic prompt in an empty scratch directory until the owner separately approves repository planning content.

### Policy Precedence Evidence

An `OPENCODE_CONFIG_CONTENT` provider deny was overridden by a contradictory repository-local policy, so that mechanism is rejected. The same deny in a temporary global `XDG_CONFIG_HOME` restricted the model list to `opencode-go` despite the contradictory repository policy. An invalid model then returned actual JSON `{"type":"error","error":{"type":"provider.no-route","message":"Model unavailable: opencode-go/not-a-real-model"}}` with exit code 1 and no inference.

## Lead Owned Paths

- `src/howlplane/control_plane/agent_execution.py`
- `src/howlplane/control_plane/agent_registry.py`
- `src/howlplane/control_plane/agent_readiness.py`
- `src/howlplane/control_plane/config_loader.py`
- `src/howlplane/control_plane/cli.py`
- `src/howlplane/control_plane/workspace_trust.py`
- `src/howlplane/control_plane/synthesis/provider_pool.py`
- `schemas/agent-registry.schema.json`
- `tests/test_agent_execution.py`
- `tests/test_ai_resource_pool.py`
- `tests/test_agent_readiness.py`
- `tests/test_work_review_containment.py`
- `tests/test_workspace_trust_policy.py`
- `tests/test_route_probe.py`
- `config/provider_resources.example.toml`
- `documentation/AI_RESOURCE_POOL.md`
- `documentation/AGENT_DOCTOR.md`
- `documentation/data_flows.md`
- `documentation/model_tool_roster.md`
- `documentation/OPENCODE.md`
- `README.md`
- `change_log.md`
- `documentation/task_journals/2026-12-18_opencode_integration.md`

## Independent Review and Disposition

Codex completed the read-only review using `gpt-6.2-sol` with `high` effort. The event stream contains one started and one completed turn, 52 completed items, and no error events. It ran no tests, as requested. Claude did not participate because its native five hour limit was exhausted.

| Finding | Disposition |
| --- | --- |
| Effective policy and filesystem containment unproven | Accepted. P0 is text-only planning with all tools denied, no repository access, a pinned Go endpoint, and synthetic live smoke in an empty scratch directory. Linked worktree and repository edit tests are deferred with mutation support. |
| Subscription label bypasses spend controls | Accepted. Stored authentication is not entitlement. Live dispatch requires both operator confirmations and an observation timestamp. Doctor live smoke must make zero launches without them. |
| Opt-in and exact model propagation can be bypassed | Accepted. Both legacy constructors leave OpenCode unconfigured. Explicit selection is required. The backend independently validates current operator authorization and exact model configuration on every invocation. |
| Cancellation and fallback need an explicit boundary | Accepted for P0. A streaming process group is cleaned before result capture. Automatic fallback is not supported. Privileged fallback and uncertain repository cleanup remain deferred. |
| Reduced environment and prompt evidence can leak data | Accepted. The environment is allowlisted, the prompt is redacted from the durable command, `--` terminates option parsing, and live prompts are synthetic. Native archived session retention is documented. No mutating context injection exists in P0. |
| Generated text can steer capacity and failover | Accepted. The adapter emits a structured normalized failure class that takes precedence over transcript scans. Partial text cannot hide a later error. Completion and identity are required. |
| Shell-free mutation has no completion contract | Out of scope for P0. Repository mutation, TIA completion, and candidate verification are not enabled. Their environment containment must be reviewed before any later implementation lane. |

The reviewer recommended this smaller text-only planning slice. The lead adopted it rather than carrying forward the original editing design.

### Final Independent Diff Review

A second Codex `gpt-6.2-sol` `high` review completed with 48 completed items and no error events. All five findings were corrected and retested:

| Finding | Resolution and evidence |
| --- | --- |
| Default or repository smoke could bypass explicit scratch planning | Default sweeps skip OpenCode. Explicit smoke uses planning and an empty directory even with `--repo`; direct review is rejected. Tests cover all three boundaries. |
| Caller could apply attestations to another model or variant | Dispatch binds the configured selector exactly. Caller overrides, missing configuration, and malformed selectors fail. Routing and backend share the registry pattern. |
| Raw diagnostics could survive normalization | Only decoded answer text and allowlisted diagnostics remain. Raw stdout, stderr, and response bodies are discarded on errors, timeouts, and watchdog exits. Serialized results and capacity records have synthetic leak tests. |
| Textless success and requested identity presented as observed | Success requires nonblank decoded text, terminal completion, and matching observed identity. Requested and observed model metadata are separate. |
| Exceptions could leave the process group alive | Selector and pipes close in `finally`, and process groups are terminated and reaped on callback exceptions, interrupts, timeouts, and parent exit. Fake descendant tests cover both exception classes. |

The final focused suite passed `267 tests`, and shared cleanup, containment, isolation, route, trust, and failover suites passed `170 tests`.

## Acceptance Tests

- Existing providers and baseline route choices remain unchanged when OpenCode is absent, disabled, or not configured.
- Legacy connected configuration does not enable OpenCode. Explicit enablement without a valid Go model fails closed before launch.
- Argv, cwd, exact model and variant, standalone execution, temporary policy, and minimal environment are tested with fakes. Injection-shaped prompts and model IDs never become shell syntax.
- A contradictory repository policy cannot restore a non-Go provider.
- Structured text, error, permission, and usage events normalize correctly. Empty, malformed, authorization, entitlement, missing model, and timeout outcomes do not report success.
- Timeout kills a fake standalone process group and leaves no child process.
- Provider disable and removal retain startup and fallback behavior. All unavailable providers produce a parked or blocked result rather than a retry storm.
- Non-generative OpenCode readiness works in host and `devbox` contexts. Live execution locality remains blocked until entitlement and overflow are verified.
- Directly affected tests, relevant fast tests, and the final appropriate regression gate run serially in `devbox`.

## Rollback

Disable `[ai_resources.providers.opencode]` or remove that local configuration block. No global OpenCode configuration, credentials, installation, or subscription is changed. Removing the source patch restores the previous registry and backend set. Historical evidence remains valid.

## Progress Log

- 2026-12-18 18:00 UTC — Completed read-only inventory and baseline. Preserved the existing OpenCode installation and clean working tree. Recorded 190 passing baseline tests and the pre-existing installed CLI and host tool failures.
- 2026-12-18 18:15 UTC — Verified exact Go model IDs and variants, native account states, AGY quota metadata, and standalone OpenCode behavior in host and container contexts.
- 2026-12-18 18:25 UTC — Claude review blocked by a native five hour limit with zero processed tokens. Preserved the structured result. Started one bounded Codex read-only review using verified `gpt-6.2-sol` with `high` effort.
- 2026-12-18 18:35 UTC — Rejected inline policy configuration after a repository override test. Verified temporary global policy precedence and actual invalid model error JSON without inference.
- 2026-12-18 18:45 UTC — Codex returned seven findings with no error events. Froze the smaller planning-only contract and recorded disposition of every finding.
- 2026-12-18 19:00 UTC — Implemented the opt-in pool, billing and version gates, standalone adapter, temporary policy, minimal environment, structured event decoder, readiness metadata, output bound, and process group cleanup. Directly affected tests pass `232 passed`; shared containment, isolation, route probing, and failover tests pass `119 passed`; the final version-gate check passed `139 passed`.
- 2026-12-18 19:05 UTC — Actual `devbox` doctor reported OpenCode 2.6.4, stored authentication, Go models, unknown capacity, and `NOT_RUN` live smoke. Isolated unverified routing returned `BLOCKED` with `ENTITLEMENT_UNVERIFIED`; fixture-only attestation selected `opencode-go/kimi-k3.1-pro#high` with no inference. Existing routine implementation still selects AGY.
- 2026-12-19 04:25 UTC — Added model privacy and region attestations, `public` or `synthetic` task classification with `route --data-class`, and 24-hour freshness. Registry schema and standalone workspace trust now cover the adapter. The combined affected suite passes `312 tests` directly inside `devbox`.
- 2026-12-19 04:30 UTC — The previous fast gate reached `3149 passed` and `55 failed`. Registry and trust defects were corrected. Remaining failures are old HowlFrame replay and TUI incompatibilities under independent classification. A final Codex read-only diff review is running. HowlProject plan stage is preserved locally with no publish or push.
- 2026-12-19 12:00 UTC — Two independent reviews (Codex, AGY) requested changes. The four subprocess tests were unrunnable because of a swapped fixture signature; fixed, so process-group, timeout, watchdog, and output-limit cleanup are now exercised, and the real version parser is tested (anchored, suffixed versions rejected). Corrected: explicit-selection-only providers no longer reach `RoleDispatcher` fallback or the pool-less router; a disabled OpenCode block no longer suppresses legacy migration; decoder requires a `stop` finish, one session identity, fails closed on malformed `permission.asked` and event shapes, keeps specific error classes, and retains only allowlisted bounded evidence; output limit holds after exit with a drain to end of file; readiness does no probes for disabled or unconfigured OpenCode and uses the minimal environment otherwise; structured model identity outranks generated text; scratch smoke is not recorded as workspace evidence; a wildcard `tool.use` deny was added; planning-only providers do not count as exhaustion capacity; small error-code and timezone field fixes. Wildcard semantics could not be exercised offline, so named denials remain and the limit is documented.
- 2026-12-19 15:00 UTC — Round 2 reviews requested further changes. Corrected: dispatch always runs in a fresh empty directory (never the task repository); model-specific region enforcement (`DATA_REGION_NOT_PERMITTED`); session identity checked on event, data, and part with coherent attribution; ordered, validated event sequences with variant validation; no generated-text timeout evidence; generated text cleared on every failure; opt-in auth probe never uses the parent environment; missing binary returns the unlaunched result directly; retry-after stored as integer seconds; resets do not unpark attestation-blocked OpenCode; doctor render shows the opt-in reason; planning-only providers are not counted as workers.
- 2026-12-19 18:00 UTC — Round 3: Codex requested changes, Claude and Antigravity approved. Corrected the SlopsLint ceiling (python_src 9, python_tests 2) by sharing the pipe-read step and test helpers, text assembly validation against completed text, tool events as permission failures, bounded JSON nesting, fail-closed malformed `data_class`, scratch directories under `XDG_RUNTIME_DIR`, and a configured-pool leak test. Ancestor and `~/.opencode` configuration precedence and probe isolation are documented as known limitations.

- 2026-12-21 03:05 UTC — Final review fixes and duplication consolidation pass `359` focused tests. Hygiene passes at 9 source clones and 2 test clones. Flake8, Bandit, and Gosec report no issues. `go test ./...` passes all packages.
- 2026-12-21 03:20 UTC — Final `make test-full` reports `3617 passed`, `52 failed`, `1 skipped`, and one pre-existing ChromaDB deprecation warning. All 52 failures are old HowlFrame 0.1.0 TUI and replay incompatibilities in unchanged paths. The earlier hygiene failure was fixed by deduplication, not by raising a ceiling. The Test Impact Assessment is recorded as `ev-6763fbba03ec` and `tia check` passes.
- 2026-12-21 03:25 UTC — HowlProject candidate `86e8970ca0c79b1f9837453389e5d8cfb32aca3f` has a verified ED25519 signature and is not attached to `main` or published. Another session integrated the adapter as PR #249 `887c20d`; subsequent main commits are preserved.

- 2026-12-21 19:11 UTC — Owner confirmed Use balance is off and approved Kimi for one fixed synthetic prompt. The official usage API verified Go meters before smoke. The first smoke exposed a 404 from the temporary policy's base URL; corrected it to the catalog's `/openai/v1` endpoint. Two successful provider responses then exposed missing model identity in the CLI stream; added the assistant message decoder and a read-only session API fallback. Final smoke passes with exit code 0, exact `opencode-go/kimi-k3.1-pro#high`, `HOWL_READY`, and `unattended_execution: true`. No further inference was launched.

## Next Step

Run final regression for the endpoint and identity parser fixes, commit the signed evidence, and keep OpenCode restricted to synthetic planning until a separate repository-content policy is approved. P1 reservations and P2 adaptive evaluation remain future work.
