# OpenCode Go Planning Adapter

## Status and Boundary

HowlPlane includes an opt-in adapter for the existing OpenCode CLI. The reviewed contract is limited to explicitly selected, text-only planning. It has no repository read or write capability, no shell, no implementation or remediation role, no independent review role, and no automatic routing or fallback.

The adapter requires OpenCode `2.6.4`. Other versions are reported as `UNSUPPORTED_CLI_VERSION` because their policy and JSON event behavior has not been reviewed. This is not an upgrade request. The existing installation and native TUI remain unchanged.

Live inference remains blocked until the operator confirms all of these facts in private local configuration:

1. The OpenCode account has an active included Go entitlement.
2. Go **Use balance** is disabled, so included quota exhaustion cannot create paid overflow.
3. The exact model is present in `opencode models` and its variant is present in the current catalog.
4. The selected model and region satisfy the repository's privacy policy, and the task is explicitly classified as `public` or `synthetic`.

The configuration flags are operator attestations, not provider telemetry. Authentication from `opencode auth list` does not prove entitlement. Attestations expire after 24 hours; older evidence returns `ENTITLEMENT_STALE` or `PRIVACY_STALE` and must be reviewed again. Quota remains `UNKNOWN` until a supported observation exists. HowlPlane does not read tokens, call the Go usage endpoint, or poll disabled providers.

## Selection and Readiness Boundary

OpenCode is never chosen automatically. The pool excludes it unless it is named explicitly, and the pool-less `TaskRouter` and the reviewer-independence fallback in `RoleDispatcher` skip every profile that requires explicit selection or configuration. Merely finding the binary on `PATH` grants nothing. A planning-only provider is also not counted as capacity when the pool decides whether all providers are exhausted.

`agents doctor` makes no version, model-list, or authentication call for a disabled, unconfigured, or stale-attested OpenCode installation, and reports its models as `NOT_PROBED`. When the configuration is valid, those probes use the adapter's minimal environment, transient policy and fresh empty working directory. A disabled `[ai_resources.providers.opencode]` block does not change the legacy provider set: the other providers are still migrated as if the block were absent.

## Known Limitations

- Configuration precedence is unverified for 2.6.4. The temporary policy is delivered as the global `XDG_CONFIG_HOME` configuration, and the child runs in an empty directory under `XDG_RUNTIME_DIR` when that directory is user-owned (otherwise the system temporary directory). HowlPlane has not verified how OpenCode 2.6.4 treats configuration found in ancestor directories or in `~/.opencode`, which in upstream OpenCode can take precedence over global configuration. `OPENCODE_CONFIG_CONTENT` is not used because the integration journal records that a repository policy overrode it. Treat live use as limited to the synthetic smoke until this is verified.

## Verified Installation and Locality

The installation reviewed on 2026-12-18 has these properties:

| Fact | Evidence |
| --- | --- |
| Host | Bazzite 45, x86_64 |
| Development container | Distrobox `devbox`, Ubuntu 26.04 |
| Executable in both contexts | `~/.opencode/bin/opencode` |
| Canonical host target | `~/.opencode/bin/opencode` |
| Version in both contexts | `opencode v2.6.4` |
| Repository mount in `devbox` | `<howlplane checkout>`, read/write |

Every adapter invocation uses `--standalone` and runs in a fresh, empty temporary directory that is removed afterward. The task directory is never the child's working directory, so repository-local OpenCode configuration, plugins, and policy files cannot apply. A text-only planner needs no repository access. This avoids attaching task execution to the shared background service when the host and container share home and XDG locations. A minimal environment retains native data authentication without forwarding provider API keys or unrelated environment secrets.

The adapter writes a temporary global OpenCode policy with no credentials and removes it after the invocation. It pins Kimi's documented chat-completions base URL, `https://opencode.ai/inference/go/openai/v1`, allows only `opencode-go`, and denies repository tools, extensions, web access, shell, and external directories. The policy denies every tool with a leading `tool.use` wildcard and then names each known tool again. OpenCode resolves the last matching statement, and the installed 2.6.4 build treats a `*` tool resource as a universal match in its own approval code, but wildcard matching could not be exercised offline without running the CLI. The named denials therefore stay as a second layer, and `tests/test_agent_execution.py` pins both. Re-verify the wildcard when the supported version changes. A contradictory repository policy cannot restore another provider. Archived OpenCode sessions remain in the native data directory, so live evaluation must use synthetic prompts until native retention is accepted for the intended content.

## Model Selection

Discover exact IDs and variants from the current interfaces rather than copying a permanent preference list:

```bash
opencode models
curl https://opencode.ai/inference/go/v1/models
```

Observed on 2026-12-18:

| Model | Exact selector | Verified variants | Privacy gate |
| --- | --- | --- | --- |
| Kimi K3.1 Pro | `opencode-go/kimi-k3.1-pro` | `low`, `high`, `max` | Included Go entitlement and permitted Europe or United States region |
| DeepSeek V4.1 Flash 1214 | `opencode-go/deepseek-v4.1-flash` | `low`, `high`, `max` | Global region must be explicitly enabled and allowed by repository policy |
| DeepSeek V4.1 Flash 1214 Fast | `opencode-go/deepseek-v4.1-flash-fast` | `low`, `high`, `max` | Same Global requirement |

HowlPlane enforces the region per model family: Kimi requires `data_region = "europe_us"`, DeepSeek requires `"global"`, and any other model family has no reviewed region and returns `DATA_REGION_NOT_PERMITTED`. The reported model identity must match the configured selector exactly, so a base-only selector accepts only a variantless identity; configure `#max` if OpenCode reports its default variant. Kimi's catalog default is `max`. Add `#high` only when that exact variant is wanted. DeepSeek is not enabled for HowlPlane repository content by this adapter documentation. Go models share one allowance, not additive per-model balances. Official Go documentation describes five hour, weekly, and monthly windows and model-dependent allowance equivalents.

## Opt-In Configuration

Add this block to `~/.config/howlplane/config.toml` only after checking the official Console and current model catalog. Keep `enabled = false` while any fact is unverified. Set the timestamp to the actual observation time in UTC.

```toml
[ai_resources]
operating_mode = "connected"

[ai_resources.providers.opencode]
enabled = false
model_id = "opencode-go/kimi-k3.1-pro#high"
included_entitlement_confirmed = false
paid_overflow_disabled = false
entitlement_observed_at = 2026-12-18T18:00:00Z
privacy_confirmed = false
data_region = "unknown"
privacy_observed_at = 2026-12-18T18:00:00Z

[ai_resources.provider_policy]
allow_paid_api = false
```

To enable a reviewed route, change `enabled`, `included_entitlement_confirmed`, `paid_overflow_disabled`, and `privacy_confirmed` to `true`, and set `data_region` to the reviewed `europe_us` or `global` value. Do not set any confirmation merely to make a route eligible. Unclassified, restricted, company, and credential tasks fail closed. Only tasks explicitly marked `public` or `synthetic` are eligible. No billing, privacy, subscription, credential, or overflow setting is changed by HowlPlane.

## Read-Only Commands

The currently installed HowlPlane 0.1.0 entry point has a pre-existing `ModuleNotFoundError`. Use the source checkout inside `devbox` until that separate installation defect is repaired:

```bash
distrobox enter devbox -- bash -lc 'cd /path/to/howlplane && PYTHONPATH=src:. venv/bin/python -m howlplane.control_plane.cli providers --json'

distrobox enter devbox -- bash -lc 'cd /path/to/howlplane && PYTHONPATH=src:. venv/bin/python -m howlplane.control_plane.cli agents doctor --agent opencode --json'

distrobox enter devbox -- bash -lc 'cd /path/to/howlplane && PYTHONPATH=src:. venv/bin/python -m howlplane.control_plane.cli route "Plan a safe migration" --role planning --agent opencode --data-class synthetic --json'
```

The first two commands send no model prompt. The model list and authentication metadata may contact the native provider in connected mode. The route command performs no inference and explains eligibility and exclusions.

An unverified billing path returns `BLOCKED` with `ENTITLEMENT_UNVERIFIED` or `PAID_OVERFLOW_UNVERIFIED`. Missing model or privacy evidence returns `MODEL_ID_REQUIRED` or `PRIVACY_UNVERIFIED`. A non-Go model returns `INVALID_MODEL_ID`. Explicit selection cannot bypass these gates.

## Synthetic Live Smoke

Only after the configuration is truthful and current, run this single bounded smoke:

```bash
distrobox enter devbox -- bash -lc 'cd /path/to/howlplane && PYTHONPATH=src:. venv/bin/python -m howlplane.control_plane.cli agents doctor --agent opencode --live --json'
```

It sends the fixed prompt `Respond exactly: HOWL_READY` in a fresh empty directory through HowlPlane's adapter. It does not read a repository. The adapter requires the exact configured model, a complete JSON event stream, and a matching observed model identity from the event stream or the documented read-only session API. Timeout, malformed output, permission requests, and provider errors are failures. Output is bounded and the standalone process group is terminated before the result is returned.

Success requires a `step_finish` whose finish reason is `stop` (or `session.execution.succeeded`), one coherent session identity across events, and no permission request of any shape. A `tool-calls`, `length`, or other finish, a mixed session, a malformed event field type, or any `permission.asked` event fails closed. A specific provider error class is never replaced by a later generic failure. Only allowlisted, bounded fields (error class, numeric status and retry delay, numeric token counters, observed model, `ses_` session identifier) reach evidence; provider message text is discarded. Streamed `session.text.delta` text is only accepted when a `session.text.ended` event confirms it (deltas never completed, or arriving after the last completed text, are malformed output), the two must be equal, v1 `text` and v2 delta events cannot be mixed in one stream, any tool event (an event name with a `tool` segment such as `session.tool.called`, or a `tool`-typed `part` or `data`) is a denied-tool failure even with a `stop` finish, and JSON nested too deeply to parse is malformed output. A `data_class` that is not the string `public` or `synthetic` is `PRIVACY_UNVERIFIED`. Every recognized event must have a valid payload, content after a terminal event is rejected, and once any event carries a session identity (event, `data`, or `part`) every content event must carry the same one. Generated text can never set `timed_out` or transcript timeout evidence, and it is cleared from every failed result. A missing executable returns the unlaunched `MISSING_EXECUTABLE` result without invoking OpenCode. The output bound is enforced while the process runs and again after it exits, and isolated pipes are drained to end of file so a trailing failure event is not lost.

The smoke always runs in an empty scratch directory, even with `--repo`. Its result is stored as the global smoke and is never recorded as evidence about the requested workspace. The model shown in readiness comes from the decoder's structured identity, never from `model:` text in the answer, and no quota window is read from generated text.

Structured subscription and quota errors may supply a relative retry interval.
HowlPlane preserves a nonnegative interval up to 31 days for subscription or
quota exhaustion and up to 24 hours for transient rate, network or service
failures. Authentication and model eligibility remain separate operator and
capability checks. Generated text and watchdog prose cannot set these intervals.
A known active OpenCode readiness or durable execution-pool cooldown suppresses
another smoke even when `--refresh` is used. The execution pool imports typed
native smoke recovery evidence from the durable readiness cache before selection,
so observing exhaustion in doctor cannot be bypassed by starting a new planning
task. Service and network recovery intervals remain distinct from allowance
exhaustion. Campaign resume preserves active cooldowns, and an advisory route
cannot re-admit an elapsed cooldown without a readiness probe. Once the window has elapsed, a new explicit smoke
still requires current entitlement, disabled overflow, privacy, region and
model evidence. No automatic model or provider substitution occurs.

This smoke is the only live evaluation enabled by the current adapter. Repository planning, file edits, implementation, automatic fallback, and weekly benchmark canaries are not enabled.

## Disable, Re-Enable, and Rollback

Set `enabled = false` to stop future selection and probing. Historical evidence remains intact. Remove the provider block to return to `NOT_CONFIGURED`. Either action is local configuration only and does not cancel a subscription or delete credentials.

Rollback of the integration itself is the same disable or removal operation. No migration, daemon, database, global OpenCode file, or credential copy is required. If a future task is already running when configuration changes, the current P0 contract does not claim mid-flight disable handling. Stop new work and reconcile it through the existing HowlPlane cancellation path before changing routes.

## Deferred Work

Pool reservation and deduplication beyond the existing identity model, mid-flight disable policy, repository execution locality with a real file edit, automatic fallback, usage endpoint reconciliation, adaptive quality promotion, and benchmark scheduling remain incomplete. They require separate contracts and verification. No paid benchmark or automatic policy mutation is scheduled.
