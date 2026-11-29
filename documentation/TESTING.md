# Testing Strategy

HowlPlane optimizes for useful defect detection per developer and CI minute.
Plain `pytest` and `make test-full` remain full regression gates. `live` is the
single exception, and it is not silent: `tests/conftest.py` deselects it and
reports the deselection unless `HOWLPLANE_LIVE_PROVIDERS` is set.

## Tiers

| Tier | Meaning | Typical use |
| --- | --- | --- |
| `unit` | Fast isolated contract with no live boundary | Inner-loop behavior and error paths |
| `contract` | Multi-component or boundary tests executing against hermetic in-process or mock doubles | System contracts and boundary simulation |
| `integration` | Real multi-component tests invoking genuine external binaries (real HowlFrame, Git, etc.) and environment boundaries | Subsystem changes and sibling toolchain integration |
| `acceptance` | End-to-end full workflow capability across real system components | Important end-to-end capability |
| `slow` | Orthogonal measured runtime marker | Explicit local run, full PR gate, nightly |
| `live` | Intentional real provider, GitHub, or remote-service check | Explicitly enabled nightly or release only |

`tests/conftest.py` assigns exactly one primary tier during collection. There
are currently no intentionally live pytest tests; the marker exists to prevent a
future live check from entering normal pytest or ordinary CI accidentally.

That prevention lives in the collection hook, not in a marker expression. Only
`test-fast` passes `-m "not live"`; `pytest`, `make test-full`,
`make test-coverage`, and the full and nightly CI jobs all collect without one,
so a command-line gate would be no gate at all. `HOWLPLANE_LIVE_PROVIDERS` is
the one signal that opens it, and `make test-live` and the nightly live step
both set it explicitly.

A deselected marker does not stop a test from finding a real agent CLI on
`PATH`, so the same signal also governs `PATH`. For every test that is not
`live`, `tests/conftest.py` replaces `PATH` with one on which the agent CLIs in
the routing and backend registries (`agy`, `codex`, `claude`, `agent`, `devin`,
`gemini`) and `ollama` do not resolve. Directories that hold them are mirrored
without them, so Go, Node and the other tools beside them still resolve (a
virtualenv keeps its interpreter); empty and relative entries are dropped. CI
installs none of these CLIs; without this, a developer machine probed and ran
real provider sessions, took hours, and failed tests that pass in CI. Tests
that install fake CLIs set `PATH` themselves and are unaffected
(`tests/_provider_isolation.py`).

Evidence follows the same rule. Code that is not handed a ledger writes
`logs/control_plane/evidence_ledger.jsonl` under the control plane root, which
during a test run is this checkout or, through `~/.config/howlplane/config.toml`,
the operator's own HowlPlane. Tests relying on that default made 99% of a
422 MB operator ledger fixture records, fake approvals included.
`tests/conftest.py` therefore refuses any evidence append outside the temporary
directory and fails the run naming the test, even when the code under test
swallows the refusal. Give an orchestrator a `control_plane_root` under
`tmp_path`, a command `--ledger-file`, or, for a test that drives the CLI as a
user types it, a private install from `tests/_control_plane_home.py`.

### How `slow` is decided

`slow` is applied at the granularity the measurement supports, not per module.
A whole module is marked slow only when the family is uniformly expensive
(`_SLOW_MODULES`); where one or two tests dominate an otherwise cheap module,
those tests are named individually (`_SLOW_TESTS`). Marking a module slow to buy
back a single expensive test is what silently removes its cheap authority,
security, isolation, and durable-recovery assertions from `make test-fast`.

Recorded profile (`pytest --durations=0`, 1290 tests, 271.7s total, 254.1s
attributable to tests):

| Kept slow as a whole module | Cost |
| --- | --- |
| `test_provider_failover.py` | 87.8s / 66 tests, uniformly ~1.3s |
| `test_effective_implementer_identity.py` | 9.2s / 6 tests, ~1.5s each |
| `test_clean_environment_regression.py` | 8.1s / 6 tests, end-to-end |
| `test_scratch_isolation.py` | 7.2s / 6 tests, uniformly ~1.2s |
| `test_reasoning_strategy_dogfooding.py` | 5.8s / 8 tests |
| `test_howlframe_dogfood.py` | 5.2s / 8 tests |
| `test_closed_loop_orchestrator.py` | 5.0s / 7 tests |

| Marked per test instead | Module cost | Dominated by |
| --- | --- | --- |
| `test_docs.py` | 19.5s / 8 | `test_pdoc_api_generation` (19.5s) |
| `test_orchestrator.py` | 21.6s / 26 | 8 `run_loop` tests (~18.7s); `human_proxy_intercept` is free |
| `test_interrupted_governance_recovery.py` | 16.0s / 41 | 8 tests (~14.9s) |
| `test_langchain_compat.py` | 8.1s / 1 | its single test |
| `test_hygiene_policy.py` | 7.6s / 18 | 1 test (6.3s); the ATTACK A-F suite is free |
| `test_verification_view.py` | 6.4s / 22 | 3 tests (~5.3s) |
| `test_provider_preflight.py` | 6.6s / 14 | 2 `payload_loop` tests |
| `test_doctor.py` | 4.3s / 10 | 2 tests (~4.0s) |
| `test_install_global_codex.py` | 4.3s / 1 | its single test |
| `test_operational_resilience.py` | 4.4s / 26 | 1 test (3.1s) |
| `test_git_env_isolation.py` | 3.1s / 20 | 1 test (1.7s) |

`tests/test_test_taxonomy.py` fails if any entry stops resolving to a real
module or test, so a rename cannot silently drop a test from its tier or let an
expensive test rejoin the fast gate under a new name.

Re-profile with `pytest --durations=0` and update both sets when the numbers
move.

## Local commands

| Goal | Command |
| --- | --- |
| Fastest change feedback | `make test-changed` |
| Explain selection | `python scripts/select_relevant_tests.py --from-ref origin/main --dry-run` |
| Fast normal verification (Python + Go) | `make test-fast` |
| Fast Python only | `make test-fast-python` |
| Tier-specific checks | `make test-unit`, `make test-contract`, `make test-integration`, `make test-acceptance` |
| Measured expensive checks | `make test-slow` |
| Full PR or final gate | `make test-full` |
| Pre-push fast check | `make push-check PUSH_BASE=origin/main` |
| Branch coverage | `make test-coverage` |
| Runtime visibility | `python -m pytest --durations=25` |

`test-changed` maps a changed source to a conventional corresponding test, to
tests importing or exercising its module, and to tests naming any first-party
module that transitively imports it -- a test frequently reaches a module only
through an intermediate import and never names it. Changed tests run directly.
A changed non-Python path runs the tests that name it (a `.gitignore` or a docs
asset has an executable contract here too). Agent and skill changes run their
policy and manifest checks. Test configuration, CI, central
authority/orchestration seams, Go changes, and paths with no evidence at all
deliberately fall back to `tests/`. Documentation-only changes select no
application regression.

The evidence is static text, not execution: a test that reaches a module
without naming it or any of its importers is still not detected. That is the
residual false-negative risk `test-changed` trades for speed, and it is why the
full gate, not the selector, is what a pull request is judged on. Renames
and deleted paths are expanded from Git name-status output so their previous
behavioral contract is still considered. The selector prints every changed path, selected test, reason,
and fallback decision.

## Verification policy

One policy, used by `AGENTS.md`, the `test_and_verify` and `quality_assurance`
skills, and the verify and ship prompts:

- **While iterating**, run the directly affected tests and the relevant fast
  tier (`make test-changed`, `make test-fast-python`). Do not run the full suite
  after every small edit.
- **Before pull-request integration or final completion**, run the regression
  scope the Test Impact Assessment calls for. The full gate is `make test-full`
  when risk, shared infrastructure, authority or security behavior, or
  orchestration warrants it. The result must correspond to the final tree.
- **Failures and warnings:** a failing test, compiler or linter error, or a
  warning from the project's configured gate keeps a task from being marked
  complete. A required check that failed is never reported as done.
- **Coverage is a signal, not a quota.** Use it to find untested risk, and do not
  add tests only to raise it. A coverage gate the project actually enforces
  (`--cov-fail-under=70` in `make coverage-python` and CI; the last CI measurement was 80.1%) is still a gate. Raise it only from a measured CI run, and keep it below normal variance.
- **Tests are not append-only.** Do not add redundant tests to raise counts;
  consolidate or remove a test only with written evidence that equivalent
  protection remains.

## Default suite and optional tools

Run `make check-tools` first: it reports which tools each tier needs and what is
missing here, instead of letting a long run fail to explain it.

- **Default hermetic tier (`make test-fast-python`)** needs the declared
  development dependencies (`pip install -e ".[dev]"` plus the extras below, or
  `.[all,dev]`, which CI uses) and `slopslint` 0.1.0
  (`bash scripts/install_slopslint.sh`; the hygiene tests verify the live tool and
  fail closed without it). It needs no authenticated provider, live service, or
  HowlFrame binary: the dogfood suite is `slow` and is excluded here.
- **Full gate (`make test-full`)** additionally needs Go and a real `howlframe`
  binary (built from `howlcipher/howlframe`, pinned in `test.yml`, or via
  `HOWLFRAME_BIN`). `test_howlframe_dogfood` fails closed without it by design
  (HOWL-CANON-009, proved by `test_clean_environment_regression`); that failure is
  never converted into a skip.
- **Optional Python extras** skip with an explicit reason when absent
  (`tests/_requirements.py`):

| Needs | Tests | Install |
| --- | --- | --- |
| `chromadb` | `test_chromadb`, `test_docs::test_pdoc_api_generation` | `pip install ".[vector]"` |
| `litellm` | `test_job_hunting_pipeline` | `pip install ".[agent-frameworks]"` |
| `bs4` | `test_frontend` | `pip install ".[research]"` |
| `pdoc` | `test_docs` | `pip install ".[dev]"` |

CI sets `HOWLPLANE_REQUIRE_TOOLS=1` and installs everything, so there a missing
extra does not skip: it fails. Set the same variable locally to prove an
environment is complete. A tool that is installed but cannot run is reported by
`make check-tools` as installed-but-failing, not as missing. `slopslint` is a
Bun-built binary and rejects flags injected through `BUN_OPTIONS` (for example
`--smol`), so HowlPlane removes that variable whenever it runs slopslint
(`hygiene_policy.slopslint_env`, issues.md #19); only a manual `slopslint` run
still needs it unset.

## Continuous Test Impact Assessment

Before finishing every code-changing task, answer and act on:

1. What observable behavior changed, and which current tests prove it?
2. Do those tests still represent intended behavior?
3. Is a happy-path, failure, edge, durability, or authority test missing?
4. Did a test become obsolete or duplicate another behavioral contract?
5. What is the smallest appropriate tier, and are integration or acceptance
   tests also warranted?
6. Which exact tests ran, and why was the broader gate sufficient?

For bugs, reproduce the failure, implement the correction, pass the targeted
test, then run relevant regression. For new behavior, define and test the
observable contract before implementation. Do not add tests merely for line
coverage. Remove or consolidate a test only with written evidence that better
or equivalent protection remains.

For a code-changing task, record the assessment as structured evidence and let
the ship check enforce it:

```bash
howlplane tia record --task-id TASK --file tia.json   # validated against schemas/test-impact-assessment.schema.json
howlplane tia check TASK                              # fails without a valid record; --no-code-change for tasks that changed no code or tests
```

Final reported regression results must correspond to the final working-tree
state. Any source, test, test configuration, CI, or testing-policy modification
after the final regression invalidates that result and requires the applicable
final verification gate to be rerun.

## Pre-push gate

`scripts/install_pre_push_hook.py` installs a hook that runs the tracked
`scripts/pre_push_gate.sh`. It gives quick feedback before a push, without
replacing the full regression:

| Push | Runs |
| --- | --- |
| A branch | `make push-check`: flake8 syntax checks, affected tests without measured slow tests, and Go tests when Go files changed. It stops at the first failure. |
| A branch, where the selection is above 30 test files | The same, keeping only tests with direct evidence |
| A branch, where the selector would fall back to everything, or direct evidence is still above 30 files | The same, with the unit tier in place of affected tests |
| Targeting `main`, or with `HOWLPLANE_PUSH_GATE=full` | The full gate: `make test lint build docs` |
| Only deleting a branch | Nothing |

The fast check can miss what the selector can't see. That risk is accepted
because the `main-protection` ruleset requires CI to pass before a merge. A green
fast check never means a pull request is ready; the full CI result decides that.

## CI and runtime governance

Pull requests and normal pushes run `test-fast` on Python 3.11, 3.12, 3.13, and 3.14, then
one full branch-coverage regression on Python 3.12. Go coverage runs once.
This preserves compatibility validation without multiplying every slow
behavioral flow by every interpreter. The full job publishes its duration
report as an artifact, on failing runs as well as passing ones. Nightly and
manual runs execute the full pytest suite on all four versions (3.11, 3.12,
3.13, 3.14), including slow and acceptance markers. A live marker only runs when the
repository variable `HOWLPLANE_RUN_LIVE_TESTS` explicitly enables it, and that
step tolerates pytest's exit code 5 so an empty `live` selection does not fail
the job the moment the gate is switched on.

The full regression step declares `shell: bash`, which is load-bearing. It
pipes pytest into `tee` to capture the timing report, and GitHub's default
shell is `bash -e {0}` with no `pipefail`, so without the declaration the step
would take `tee`'s exit status and the gate could never fail.

The `main-protection` ruleset requires the status check context `test-python`.
Because the Python work is now split across a matrix, an aggregator job named
`test-python` depends on `fast-python` and `full-python` and reports their
combined result. Do not rename or remove it without updating the ruleset first:
a required check that never reports is not a skipped check, it is a permanently
blocked pull request.

Both Python jobs install the pinned Go toolchain (`tests/test_go_build.py` is
`integration`, not `slow`, and shells out to `go build` and `gofmt`), and all
Python jobs install the pinned SlopsLint binary
(`test_hygiene_policy.py::test_provider_integrity_verification` and repository
hygiene verification steps verify it on the live system and fail closed when it
is absent).

HowlPlane requires Python 3.11 or newer (`requires-python = ">=3.11"`): the
source imports the standard-library `tomllib`, which exists from 3.11. CI tests
3.11, 3.12, 3.13, and 3.14 (the Docker image runs 3.14). `tests/test_python_support_contract.py`
fails if the declared floor, the classifiers, the CI matrix, or a `tomllib`
import drift apart. Older interpreters are refused by pip at install time
rather than failing after installation; no `tomli` backport is carried.

## Audit record

| Family | Decision | Evidence and retained coverage |
| --- | --- | --- |
| Authority profiles, human boundary, permissions | KEEP / integration | Security and irreversible-action invariants remain explicitly protected |
| Provider pool, failover, review traversal | KEEP / integration + slow | Durable fallback, exhaustion, and attribution have high regression value despite filesystem cost |
| Synthesis, acceptance canary, closed loop, dogfood, marathon | KEEP / acceptance | These prove major user capabilities with external seams faked |
| Core legacy orchestrator approval loop | REWRITE / unit, `run_loop` tests slow | It now fakes configured MCP startup; the approval contract remains while accidental `npx` processes are removed. The `human_proxy_intercept` authority tests stay in the fast gate. **Known gap:** `run_loop`'s `mcp_`-prefixed tool dispatch has no test, and `orchestrator_factory` now forces `mcp_clients == {}`, so it cannot gain one by accident **2026-11-29:** the legacy orchestrator, its `run_loop` tests and `human_proxy_intercept` have since been removed, so this known gap and improvements.md #66 no longer apply. |
| Selector infrastructure | REWRITE + ADD COVERAGE / unit | Direct, multiple, changed-test, docs, agent, central, unknown, rename/delete, no-diff, fallback, and explanation paths are tested |
| Documentation generation, installer, hygiene, compiler discovery | KEEP / slow | Measured expensive boundaries remain valuable at full and nightly gates |

No test was removed in this milestone. The intentionally deferred work is
per-test timing history or hard budgets: duration artifacts and `--durations=25`
make meaningful regressions visible without brittle millisecond limits.

## Measured gate cost

| Gate | Tests | Wall time |
| --- | --- | --- |
| `make test-fast` (Python) | 1109 of 1296 | 51.2s |
| Full `pytest tests/` | 1296 | ~272s |
| Full + branch coverage | 1296 | ~302s, 77.2% |

Moving `slow` from module to test granularity returned 164 tests to the fast
gate for 2.9s, including the ATTACK A-F hygiene suite, 25 of 26 operational
resilience tests, 33 of 41 interrupted-governance-recovery tests, 19 of 22
verification-view tests, 19 of 20 git-environment-isolation tests, and the
legacy orchestrator's human-approval intercept tests.
