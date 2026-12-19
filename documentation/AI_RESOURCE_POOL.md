# Configurable AI Resource Pool

HowlPlane uses one shared `ProviderPoolManager` for readiness, current capacity,
hard filtering, final selection, implementation failover, and reviewer failover.
`AgentRegistry` supplies declarative profiles, `AgentBackendRegistry` supplies
adapters, and `TaskRouter` supplies an advisory deterministic recommendation
only after hard eligibility. The older Go provider interface remains a
compatibility API, not a second production pool.

## Identity and authority

- `provider_id`: organization or runtime family, such as `openai` or `ollama`.
- `interface_id`: access contract, such as `codex_subscription_cli`.
- `resource_id`: operator-configurable unit, such as `codex` or `local_ollama`.
- `model_id`: exact observed/configured model, or JSON `null` when unobserved.

For OpenCode, `provider_id = opencode_go` identifies the billing pool,
`interface_id = opencode_go_subscription_cli` identifies the native CLI access
contract, `resource_id = opencode` identifies the HowlPlane adapter, and
`model_id` carries the exact model and optional variant. The model developer is
not inferred from the billing pool or used as a second quota identity.

Registration means an adapter/profile is known. Configuration means the
operator named the resource. `enabled = true` grants permission to consider it,
not authority to use it for every task. Readiness, capability, current capacity,
economics, egress, repository authority, and required review remain independent.
Provider intelligence and future recommendations cannot grant authority.

## Operator configuration

Repository defaults do not enable a personal provider set. Put local choices in
`~/.config/howlplane/config.toml`, or set `HOWLPLANE_LOCAL_CONFIG` to another
private TOML file. This path is outside the repository and is not committed.
See `config/provider_resources.example.toml` for a sanitized template.

```toml
[ai_resources]
operating_mode = "connected"

[ai_resources.providers.claude_code]
enabled = true

[ai_resources.providers.codex]
enabled = true

[ai_resources.providers.local_ollama]
enabled = true

[ai_resources.provider_policy]
strategy = "adaptive_capacity"
subscription_first = true
prefer_existing_capacity = true
external_before_local = true
allow_paid_api = false
preserve_independent_review = true
preferred_external = ["claude_code", "codex"]
preferred_local = []
cooldown_seconds = 300
```

Supported subsets include a mixed pool, two external resources, one external
resource, and local-only. A resource may remain configured while its executable
or authentication is unavailable; startup stays valid and the resource is
reported but excluded. `enabled = false` stops selection and probing without
deleting historical trajectories, experiments, or evidence.

Legacy configuration without `providers` migrates deterministically. Existing
`local_only` configuration permits only registered local Ollama; existing
connected configuration retains the formerly registered provider set, excluding
profiles such as OpenCode that require explicit configuration. No migration
enables metered APIs, opt-in providers, or paid overflow, and `allow_paid_api`
defaults to false.

Validation rejects unknown or duplicate resource IDs, duplicate YAML keys,
unknown preferences, unsupported strategies, invalid interface/model
references, and malformed values. A missing optional executable or temporary
outage is runtime readiness, not a configuration error.

## Selection pipeline

The exact order is:

1. registered resources;
2. operator-configured and enabled resources;
3. non-generative runtime readiness;
4. authority, privacy, safety, task egress, and operating-mode policy;
5. task and role capability eligibility;
6. shared current capacity;
7. economic policy;
8. advisory deterministic cognitive/routing recommendation;
9. stable ranking by economics, available capacity, recommendation, diversity
   avoidance, and lexical `resource_id` tie-break.

An explicit `--agent` overrides automatic preference only within the eligible
set. It cannot bypass local-only, no-egress, capability, paid API, authority, or
review. A profile may additionally require explicit selection. OpenCode supports
only `planning`, is excluded from automatic routing and fallback, and requires
an exact Go model plus operator-recorded included entitlement, disabled
overflow, model privacy, and region confirmations. Task content must be
explicitly classified as `public` or `synthetic`; unclassified and restricted
content fails closed. `route --data-class` records that classification for a
read-only preview. These attestations are provenance, not fabricated provider
telemetry. See [OpenCode Go planning](OPENCODE.md).
An empty set returns a versioned `BLOCKED` outcome with reason
`NO_ELIGIBLE_AI_RESOURCE` and explainable exclusions.

`CognitiveRecommendation` is the optimization seam. It receives only already
eligible candidates and cannot alter permission, egress, spend, budget,
repository scope, approval, or authority. The deterministic router fills it by
default. An optional System 1 judgment from HowlInstinct can inform the same
ranking position when an operator enables it; see
[Semantic Recommendation](SEMANTIC_RECOMMENDATION.md). Plane does not learn or
persist provider-quality preferences.

## Economics and capacity

Economic classes are `SUBSCRIPTION`, `METERED_API`, `LOCAL`, and `UNKNOWN`.
`subscription_first` ranks an allowed subscription ahead of local, unknown, and
metered resources. `allow_paid_api = false` removes metered candidates before
recommendation, so subscription exhaustion never silently creates spend.
When paid API use is allowed, `max_metered_invocations` is an attempt budget:
every invocation is counted even when its engineering result fails, and the
resource is excluded after the configured limit. Configuration rejects a
positive metered budget while paid API use is forbidden.
HowlPlane records no price, quota percentage, or reset time unless observed.
OpenCode's inventory separately reports `entitlement_observed_at`,
`entitlement_evidence`, `paid_overflow`, `privacy_observed_at`,
`privacy_evidence`, and `data_region`. Their default values are unknown, not
included or unlimited. Attestations older than 24 hours are stale and must be
reviewed before re-enable.

Current states include `AVAILABLE`, `DEGRADED`, `RATE_LIMITED`,
`SESSION_EXHAUSTED`, `QUOTA_EXHAUSTED`, `AUTH_REQUIRED`,
`MISSING_EXECUTABLE`, `UNREACHABLE`, `UNAVAILABLE`, `DISABLED`, and `UNKNOWN`.
They are atomically stored in `~/.config/howlplane/provider_capacity.json`, or
the path in `HOWLPLANE_CAPACITY_PATH` when set. The test suite sets it to a
temporary file and refuses any save outside the temporary directory.
A saved `MISSING_EXECUTABLE`, whether a probe recorded it as readiness or a launch
that found no binary recorded it as status, is re-probed locally before selection
excludes the resource, so pools built without probing on start (`howlplane route`, Factory)
do not trust it forever. A readiness state that was never recorded is not probed by
`howlplane route`, so its preview can select a resource whose executable is gone;
`howlplane route --probe` probes first (read only, no agent is launched) and
`howlplane tui` always does. The probe runs after egress policy and never contacts a
hosted provider. Saved authentication and capacity states are kept.
Availability failures update that single state for implementation and review.
Engineering failures, failed tests, review defects, malformed output, and
verifier rejection do not become quota exhaustion. Temporary states recover
through observed retry/cooldown, targeted reset/re-probe, or later success; no
resource is permanently blacklisted.

Role exclusions retain their `role_exclusions` reason mapping and store each
exclusion's timestamp separately in `role_exclusion_set_at`. Both selection and
capacity checks ignore exclusions once their cooldown elapses (24 hours by
default). Callers can configure `ProviderPoolManager` with
`role_exclusion_cooldown_seconds` (a finite, nonnegative number of seconds).
Expiry offers the role again under the existing permission gates; it does not
grant execution permission. A success clears that role's exclusion and timestamp;
a success in any review role also clears the umbrella `review` exclusion.
Resource reset clears all role exclusions and timestamps. Older capacity files
without a per-role timestamp snapshot `last_failure_at` when loaded; without
either timestamp, the exclusion counts as expired. Invalid or future timestamps
also count as expired; timestamps without a timezone are interpreted as UTC.
Later failures in other roles never refresh an existing exclusion. A new
permission failure in the same role restarts its cooldown.

Configured model overrides apply only to adapters that declare model selection
support. The selected and inventoried identity then records that configured
model; unobserved hosted CLI models remain JSON `null`. Marathon failover also
records the prior resource ID on the resulting trajectory, without reclassifying
the underlying engineering result as capacity exhaustion.

## Local-only and independent review

With `operating_mode = "local_only"`, hosted resources are marked not probed
before adapter lookup. There is no hosted health request, readiness probe,
planning, generation, or review. `howlplane orchestrate`, its AUTO model
discovery, the agent doctor, and Factory preflight apply the same rule: no
hosted agent CLI is dispatched or has its models listed in `local_only` mode. Local Ollama is a normal registered resource,
not a magical fallback, and is selected only for roles/capabilities it supplies.
Its current profile supports bounded planning, synthesis, and eligible review,
but not repository implementation because it has no repository execution
contract.

When independent review is required, selection prefers another provider family
from the implementer. Routing records `review_diversity_achieved` truthfully. A
same-provider/model request is not described as independent, and unavailable
diversity does not weaken required review.
When `howlplane work` cannot get independent review, it still remediates
the concrete findings that the available reviewers raised (those inside the
acceptance criteria; the rest become follow-ups, improvements.md #87), within the usual
remediation cycle limit, and has those reviewers review each remediation
again. Only then does the task park as independent review unavailable. It
parks after deterministic verification, and the decision packet carries the
remediated diff, the findings still open and the verification result
(issues.md #29, #31).

A role that may not change the repository (every reviewer role, the test
falsifier, planning, acceptance and verification) runs only on a CLI that
enforces read-only operation, and in that CLI's read-only mode. A backend
declares `enforces_read_only = False` when it cannot. AGY's `--mode plan`
rewrote tracked files as a reviewer (DOG-037). Gemini CLI is launched with no
read-only mode at all, so whether it stays read-only rests on the CLI version
and the operator's own Gemini settings (issues.md #38). Selection excludes such
a backend for those roles with reason `READ_ONLY_NOT_ENFORCED` at the
`authority` stage.
It still implements and remediates. With Devin and Cursor disabled this leaves
Codex and Claude Code as the only reviewers. A review attempt that changes the
repository anyway is discarded, and no other reviewer is shown the changed tree
(issues.md #27).

## Execution profiles and unattended provider permissions

Headless CLI providers (such as Claude Code) require explicit tool permissions
to perform unattended implementation or remediation work without waiting for an
interactive terminal prompt. HowlPlane derives these per-invocation permissions
from the target project's discovered test/build/lint verification commands,
read-only Git commands, and `howlplane tia record`, which the implementation
prompt requires before a task can complete. Claude's prompt names the exact
shell commands it holds.

Before each implementation attempt, `howlplane work` checks the commands the
task's constraints and acceptance criteria tell the worker to run against that
worker's execution profile (improvements.md #88). A command counts when it is
quoted in backticks after "run", "execute" or "invoke", as in "Run only
`pytest tests/test_auth.py`". Each one that no grant allows is reported as a
`CONSTRAINT NOT GRANTED` progress line and a `constraint_command_not_granted`
evidence entry.

This is a warning only: the run goes ahead and no grant changes. A command with
shell operators always counts as not granted. A worker with no execution
profile (every CLI except Claude Code) is recorded as
`constraint_commands_unchecked`.

Review roles hold file tools only (Read, Glob, Grep) and are told so. A
reviewer refused a command it was never granted keeps its answer, and the
refused commands are recorded as `read_only_role_denials`; the review parser
still decides whether the answer is a valid verdict. In a mutating role the
backend still fails the attempt closed on a refusal, and marks it when the run
otherwise succeeded. In `howlplane work`, such an implementation or
remediation attempt that left a candidate goes on to review and deterministic
verification, which decide it as they do any other: a refused command never
ran (issues.md #33). The refusals are kept as `refused_commands` in the
attempt's `result.json` and its entry in `implementation_attempts`, and as an
`implementation_refusals_recorded` or `remediation_refusals_recorded`
evidence event. The provider is not charged. An attempt that left nothing
fails as before, and no grant changes.

With an explicit agent (`--agent X`), failover stays on X: once X is attempted,
the other workers are reported as `EXPLICIT_AGENT_REQUESTED` rather than tried.

Operators can configure overrides under `[ai_resources.providers.<name>.execution_profile]`:
* `extra_allowed_bash`: list of additional command patterns to permit (e.g. `["pytest -q:*"]`).
* `disallowed_tools`: list of tools to deny (denials always take precedence).
* `permission_mode`: headless permission mode (`"acceptEdits"`, `"plan"`, `"manual"`, `"dontAsk"`).
  Dangerous bypasses (`bypassPermissions`, `--dangerously-skip-permissions`) are strictly forbidden.

Readiness distinguishes between executable presence (`status: READY`) and mutation capability
(`unattended_mutation_capable: true/false`). A provider lacking required mutation tools fails
with `EXECUTION_PERMISSION_REQUIRED`, triggering bounded provider failover rather than misreporting
a false success.
In a new repository there are no discovered commands yet. `howlplane orchestrate` asks the plan to
end with `VERIFY_COMMAND: <command>`; the implementer is told that command and granted it (an
operator `--verify` command takes precedence), subject to the same deny floor as discovered
commands, so an interpreter is granted only as that exact command line. If a refusal still
happens after edits, the role is rerouted for the session without marking the agent
interactive-only (see ORCHESTRATE.md).

## CLI

`howlplane providers` shows all registered resources and distinct configured, enabled,
readiness, authentication, and capacity facts. `--json` emits
`howlplane.ai_resources/v1` and never guesses quota percentages.

`howlplane providers reset <resource-id>` clears and re-probes only current state for
that resource and appends an audit event. It does not remove trajectories,
experiments, performance history, or other evidence.

`howlplane route "objective" --role implementation` is read-only. It loads persisted
capacity without probing or generation and explains requirements, eligible and
excluded resources, economics, recommendation, and likely selected identity.
`--json` emits `howlplane.resource_selection/v1`.

`howlplane agents doctor` verifies each agent CLI independently: auth,
advertised models, unattended execution through HowlPlane's own invocation
(`--live`, one tiny prompt each), and capacity only where the CLI reports it.
OpenCode's stored account is reported separately from unverified Go entitlement,
and its live smoke is skipped unless all billing and model gates pass.
Orchestration routing and `factory doctor` consume its cache. See
[AGENT_DOCTOR.md](AGENT_DOCTOR.md).

The built-in resources include Cursor (resource ID `cursor`, backend: Cursor
Agent CLI, executable `agent`). It is ordered last among hosted agents so
existing preferences are unchanged, and an operator configuration that lists
providers explicitly must enable it (`[ai_resources.providers.cursor]`).
Selection also excludes a resource whose CLI would meet a workspace trust prompt
in the task's repository (`WORKSPACE_TRUST_REQUIRED`, scoped to that workspace
only). The check uses effective readiness under the workspace trust policy, so under `bypass` Cursor and Devin stay eligible in a fresh worktree. See [WORKSPACE_TRUST.md](WORKSPACE_TRUST.md).

`howlplane doctor` validates configuration and runs non-generative readiness checks.
Hosted CLI checks inspect executable presence only; generation capacity and
authentication remain unknown unless safely observed elsewhere. In local-only
mode it does not touch hosted adapters.

## Provider onboarding and removal

Adding a provider normally requires only an `AgentProfile` registration, an
`AgentBackend` adapter with non-generative readiness and normalized execution,
and operator configuration. Profiles may also require an exact model, explicit
selection, and current billing confirmations. The CI-only `fake_future_provider` proves inventory,
configuration, capability filtering, selection, durable capacity, and trajectory
recording without edits to the orchestrator, generic selection algorithm,
review selector, CLI inventory, or trajectory schema. Disabling/removing a
resource changes future eligibility only; historical evidence stays valid.

## Trajectory evidence

`ExecutionTrajectory` v2 extends the existing artifact instead of creating an
analytics log. It records candidates, exclusions and stages, selected identities,
role, capacity before/after, economics, cognitive recommendation,
implementation/reviewer provider events, failover, diversity, verification, and
result. Version 1 trajectories continue to load and verify against their
original digest rules. Resume retains stable trajectory identity and does not
duplicate provider events.

## Acceptance evidence

Milestone #61 used two bounded live canaries. A `local_only` canary selected
only `local_ollama`, returned the exact expected token, and observed zero hosted
adapter lookups. A separate isolated governed repository automatically selected
the Codex subscription resource for implementation and Claude Code for two
independent reviewer roles. It changed only the permitted file, passed the
repository's deterministic verifier, left both invoked resource states
`AVAILABLE`, and produced a digest-valid `howlplane.execution_trajectory/v2`
artifact. Exact model IDs remained `null` because neither CLI exposed one.
