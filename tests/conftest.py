import json
import os
from pathlib import Path
import re
import shutil
import tempfile
import pytest

from howlplane.control_plane.evidence_ledger import EvidenceLedger
from howlplane.control_plane.git_env import GIT_REPOSITORY_SELECTION_ENV_VARS
from tests._provider_isolation import path_without, provider_binaries


# Real HowlFrame compiler integration tests deliberately exercise the genuine
# `HOWLFRAME_BIN` env override -> `command -v howlframe` -> "unavailable" discovery
# contract (see src/control_plane/howlframe_runner.find_howlframe_binary) and
# already call `pytest.skip`/assert on `HOWLFRAME_UNAVAILABLE` when no real
# compiler is provisioned. They must NOT be pointed at the synthesis fixture's
# fake compiler, or they silently exercise a compiler substitute that does not
# implement their expected fidelity (real dogfood tests are the deliberately
# unfaked real-integration layer; only unit/control-plane and synthesis tests
# get the fake compiler injected).
_REAL_COMPILER_INTEGRATION_MODULES = {
    "test_frame_artifact_compatibility.py",
    "test_howldream_integration.py",
    "test_howlframe_dogfood.py",
    "test_launcher.py",
}

# The taxonomy is deliberately file-family based so it stays visible at
# collection time without hiding tests behind a changed default invocation.
# Every test gets exactly one primary tier. ``slow`` is orthogonal and contains
# families that appeared in the measured duration report, not name guesses.
_ACCEPTANCE_MODULES = {"test_product_journey.py"}

_INTEGRATION_MODULES = {
    "test_frame_artifact_compatibility.py",
    "test_git_baseline.py",
    "test_git_env_isolation.py",
    "test_git_integration.py",
    "test_go_build.py",
    "test_howlframe_dogfood.py",
    "test_install_global_codex.py",
    "test_install_pre_commit_hook.py",
    "test_install_pre_push_hook.py",
    "test_test_taxonomy.py",
    "test_verification_view.py",
}

_CONTRACT_MODULES = {
    "test_interop_contract.py",
    "test_acceptance_canary.py",
    "test_acceptance_runner.py",
    "test_ai_resource_pool.py",
    "test_authority_execution_gap.py",
    "test_authority_profile.py",
    "test_backlog_marathon.py",
    "test_clean_environment_regression.py",
    "test_cli_synthesis.py",
    "test_closed_loop_orchestrator.py",
    "test_dogfood_crash_recovery_git.py",
    "test_dogfood_failure_handling.py",
    "test_dogfood_hardening.py",
    "test_dogfood_parking.py",
    "test_factory_self_modification.py",
    "test_howldream_integration.py",
    "test_human_approval_lifecycle.py",
    "test_interrupted_governance_recovery.py",
    "test_local_ollama_provider.py",
    "test_marathon_dogfood.py",
    "test_operational_resilience.py",
    "test_product_synthesis.py",
    "test_progress.py",
    "test_provider_failover.py",
    "test_provider_permissions.py",
    "test_provider_pool.py",
    "test_reasoning_strategy_dogfooding.py",
    "test_review_integrity.py",
    "test_review_runner.py",
    "test_reviewer_pool_traversal.py",
    "test_scratch_isolation.py",
    "test_spec_synthesizer.py",
}
# ``slow`` is orthogonal to the tier and is applied at the granularity the
# measurement actually supports. A module belongs in _SLOW_MODULES only when the
# whole family is expensive; where one or two tests dominate an otherwise cheap
# module, the individual tests are named in _SLOW_TESTS instead. Marking a whole
# module slow to buy back one expensive test is what pushed the authority,
# security, isolation, and durable-recovery suites out of `make test-fast`.
#
# Both sets are seeded from `pytest --durations=0` (see documentation/TESTING.md
# for the recorded profile). tests/test_test_taxonomy.py fails if an entry here
# stops resolving to a real module or test.
_SLOW_MODULES = {
    "test_clean_environment_regression.py",   # 8.1s / 6 tests, end-to-end
    "test_closed_loop_orchestrator.py",       # 5.0s / 7 tests, end-to-end
    "test_effective_implementer_identity.py",  # 9.2s / 6 tests, ~1.5s each
    "test_howlframe_dogfood.py",              # 5.2s / 8 tests, real-compiler dogfood
    "test_provider_failover.py",              # 87.8s / 66 tests, uniformly ~1.3s
    "test_reasoning_strategy_dogfooding.py",  # 5.8s / 8 tests, governed dogfood
    "test_scratch_isolation.py",              # 7.2s / 6 tests, uniformly ~1.2s
}
# Individually expensive tests inside otherwise fast modules. Keeping these out
# of _SLOW_MODULES returns ~148 tests to the fast gate for ~9s.
_SLOW_TESTS = {
    "test_docs.py::test_pdoc_api_generation",                                      # 19.48s
    "test_hygiene_policy.py::test_verification_plan_executes_with_hygiene_integrity_checks",  # 6.30s
    "test_install_global_codex.py::test_posix_installer_registers_codex_globally",  # 4.26s
    "test_operational_resilience.py::test_cancel_running_process_terminates_and_preserves_code",  # 3.14s
    "test_doctor.py::test_doctor_main",                                            # 2.02s
    "test_doctor.py::test_run_diagnostics",                                         # 2.01s
    "test_git_env_isolation.py::test_suite_passes_under_a_hook_shaped_environment",  # 1.71s
    # Governance recovery: 8 of 41 tests carry ~15s of the module's ~16s.
    "test_interrupted_governance_recovery.py::test_resume_does_not_credit_a_producer_for_another_resources_work",
    "test_interrupted_governance_recovery.py::test_interrupted_candidate_review_resumes_and_completes",
    "test_interrupted_governance_recovery.py::test_a_parked_candidate_is_never_recorded_as_an_accepted_implementation",
    "test_interrupted_governance_recovery.py::test_resume_after_an_interrupted_promotion_governs_the_fallback",
    "test_interrupted_governance_recovery.py::test_the_final_attempt_states_why_no_provider_follows_it",
    "test_interrupted_governance_recovery.py::test_route_stays_provisional_while_the_candidate_is_still_under_review",
    "test_interrupted_governance_recovery.py::test_provider_scratch_cannot_manufacture_a_fake_attempt",
    "test_interrupted_governance_recovery.py::test_the_real_attempt_directory_is_never_swept",
    # Verification view: 3 of 22 tests carry ~5.3s of the module's ~6.4s.
    "test_verification_view.py::test_no_worktree_is_leaked_after_a_governed_run",
    "test_verification_view.py::test_isolation_can_be_disabled_for_the_previous_in_place_behaviour",
    "test_verification_view.py::test_orchestrator_verifies_in_the_view_and_records_evidence",
}


def pytest_collection_modifyitems(config, items):
    """Apply the canonical tier and measured-runtime markers to every test.

    Also enforces the `live` gate. A marker expression on the command line is
    not enforcement: `pytest`, `make test-full`, `make test-coverage`, and the
    full/nightly CI jobs all collect without one, so the first `live` test
    added would contact a real provider on every ordinary run. Deselecting here
    means the gate holds for every invocation, including a bare `pytest`.
    """
    for item in items:
        existing_tiers = {
            m.name for m in item.iter_markers() if m.name in {"unit", "contract", "integration", "acceptance"}
        }
        module_name = Path(str(item.fspath)).name
        if not existing_tiers:
            if module_name in _ACCEPTANCE_MODULES:
                item.add_marker(pytest.mark.acceptance)
            elif module_name in _INTEGRATION_MODULES:
                item.add_marker(pytest.mark.integration)
            elif module_name in _CONTRACT_MODULES:
                item.add_marker(pytest.mark.contract)
            else:
                item.add_marker(pytest.mark.unit)
        if item.get_closest_marker("slow"):
            continue
        # Strip any parametrisation so a parametrised test matches by its name.
        base_name = getattr(item, "originalname", None) or item.name.split("[")[0]
        if module_name in _SLOW_MODULES or f"{module_name}::{base_name}" in _SLOW_TESTS:
            item.add_marker(pytest.mark.slow)

    if os.environ.get("HOWLPLANE_LIVE_PROVIDERS"):
        return
    gated = [item for item in items if item.get_closest_marker("live")]
    if not gated:
        return
    config.hook.pytest_deselected(items=gated)
    items[:] = [item for item in items if item.get_closest_marker("live") is None]


@pytest.fixture(scope="session", autouse=True)
def _cleanup_tmp_git_contamination():
    """Remove a stale temp-root .git created by earlier agent/tool runs so that
    repository-discovery tests see a clean temp namespace."""
    tmp_git = Path(tempfile.gettempdir()) / ".git"
    if tmp_git.exists():
        try:
            shutil.rmtree(tmp_git)
        except OSError:
            pass
    yield


@pytest.fixture(scope="session", autouse=True)
def _fail_on_campaign_pollution_of_this_repository():
    """Fail the run if the suite wrote a campaign into this checkout.

    `MarathonDogfoodEngine` resolves its default `campaign_dir` against the
    process cwd, so a test that forgets `campaign_dir=tmp_path / ...` silently
    creates `.dogfood_runs/DOGFOOD-*` in the repository the suite is running in.
    860 such directories accumulated before anyone noticed, because nothing
    failed. tests/test_campaign_isolation.py catches the omission statically;
    this catches whatever the static scan cannot see, at the cost of two
    directory listings per session.
    """
    campaign_root = Path(__file__).resolve().parent.parent / ".dogfood_runs"

    def snapshot():
        if not campaign_root.is_dir():
            return set()
        return {entry.name for entry in campaign_root.iterdir()}

    before = snapshot()
    yield
    created = sorted(snapshot() - before)
    assert not created, (
        f"The test suite wrote {len(created)} campaign director"
        f"{'y' if len(created) == 1 else 'ies'} into {campaign_root}:\n"
        + "\n".join(f"  {name}" for name in created[:10])
        + ("\n  ..." if len(created) > 10 else "")
        + "\nA test constructed a campaign engine without campaign_dir=tmp_path / \"campaigns\"."
    )


def _real_factory_worktrees_from(root: Path) -> set[str]:
    """Factory worktrees in the operator's real data home whose target belongs under `root`."""
    worktrees = Path.home() / ".local" / "share" / "howlplane" / "worktrees"
    if not worktrees.is_dir():
        return set()
    found = set()
    for entry in worktrees.iterdir():
        try:
            gitdir = (entry / "target" / ".git").read_text().removeprefix("gitdir:").strip()
        except OSError:
            continue
        if gitdir.startswith(str(root)):
            found.add(entry.name)
    return found


@pytest.fixture(scope="session", autouse=True)
def _fail_on_factory_worktrees_in_the_real_data_home(tmp_path_factory):
    """Fail the run if a test prepared a factory worktree in the operator's real data home.

    Factory preparation resolves `$XDG_DATA_HOME/howlplane/worktrees/<campaign>`; a test
    without isolated XDG paths wrote there, keyed by its temp repository path. 73 such
    worktrees accumulated, and when pytest reused a temp path the stale target made
    `test_explicit_state_dir_wins_in_bounded_run` fail intermittently (DOG-024). Only
    worktrees pointing into this session's pytest temp root count, so the operator's
    own concurrent `howl factory prepare` never trips this.
    """
    root = tmp_path_factory.getbasetemp().resolve().parent
    before = _real_factory_worktrees_from(root)
    yield
    created = sorted(_real_factory_worktrees_from(root) - before)
    assert not created, (
        f"The test suite prepared {len(created)} factory worktree(s) in the real data home: "
        + ", ".join(created[:10]) + ". A test ran factory preparation without isolated XDG paths."
    )


@pytest.fixture(scope="session", autouse=True)
def _keep_evidence_out_of_real_ledgers():
    """Fail any test that appends evidence outside the temporary directory.

    Code not given a ledger writes `logs/control_plane/evidence_ledger.jsonl` under
    the control plane root: this checkout for an orchestrator built without
    `control_plane_root`, and the operator's configured HowlPlane (through
    ~/.config/howlplane/config.toml) for a CLI command run without `--ledger-file`.
    Tests relying on those defaults put roughly 400 MB of fixture records,
    including fake approvals and rejections, into real ledgers. A snapshot of the
    file could not tell those apart from the operator's own concurrent sessions,
    so the write itself is refused. Code under test that swallows the refusal
    still fails the run here, with the test named.
    """
    allowed = Path(tempfile.gettempdir()).resolve()
    append_entry = EvidenceLedger.append_entry
    refused = {}  # test id -> first refused append

    def append_under_tmp_only(self, entry):
        target = self.ledger_file.resolve()
        if not target.is_relative_to(allowed):
            test = os.environ.get("PYTEST_CURRENT_TEST", "?").split(" ")[0]
            refused.setdefault(test, f"{entry.task_id} {entry.action} -> {target}")
            raise AssertionError(
                f"a test appended evidence ({entry.task_id} {entry.action}) to {target}, outside "
                f"{allowed}; give the code under test a ledger_file, --ledger-file or "
                "control_plane_root under tmp_path"
            )
        return append_entry(self, entry)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(EvidenceLedger, "append_entry", append_under_tmp_only)
        yield
    assert not refused, (
        f"{len(refused)} test(s) appended evidence outside {allowed}:\n"
        + "\n".join(f"  {test}: {first}" for test, first in sorted(refused.items())[:30])
    )


@pytest.fixture(autouse=True)
def _isolate_provider_capacity(monkeypatch, tmp_path_factory):
    """Point the shared provider capacity file at a per-test directory.

    Tests hide the real agent CLIs from PATH, so a pool built through
    `from_config` that probed and saved recorded MISSING_EXECUTABLE for every
    worker in the operator's ~/.config/howlplane/provider_capacity.json, and
    `howlplane route` then excluded them all. Tests that need a specific file
    set HOWLPLANE_CAPACITY_PATH themselves or pass `state_path`.
    """
    home = tmp_path_factory.mktemp("capacity")
    monkeypatch.setenv("HOWLPLANE_CAPACITY_PATH", str(home / "provider_capacity.json"))


@pytest.fixture(scope="session", autouse=True)
def _keep_capacity_out_of_real_config():
    """Fail any test that saves provider capacity outside the temporary directory.

    Defense in depth for `_isolate_provider_capacity`: a pool given an explicit
    path, or code that builds its own, still cannot reach the operator's file.
    """
    from howlplane.control_plane.synthesis.provider_pool import ProviderCapacityStore

    allowed = Path(tempfile.gettempdir()).resolve()
    save = ProviderCapacityStore.save
    refused = {}  # test id -> refused path

    def save_under_tmp_only(self, states):
        if not self.path.resolve().is_relative_to(allowed):
            test = os.environ.get("PYTEST_CURRENT_TEST", "?").split(" ")[0]
            refused.setdefault(test, str(self.path))
            raise AssertionError(
                f"a test saved provider capacity to {self.path}, outside {allowed}; "
                "pass state_path under tmp_path or set HOWLPLANE_CAPACITY_PATH"
            )
        return save(self, states)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(ProviderCapacityStore, "save", save_under_tmp_only)
        yield
    # The isolation test provokes one refusal on purpose.
    expected = "tests/test_provider_capacity_isolation.py::"
    unexpected = {t: p for t, p in refused.items() if not t.startswith(expected)}
    assert not unexpected, (
        f"{len(unexpected)} test(s) saved provider capacity outside {allowed}:\n"
        + "\n".join(f"  {test}: {path}" for test, path in sorted(unexpected.items())[:30])
    )


@pytest.fixture(autouse=True)
def _isolate_xdg_homes(monkeypatch, tmp_path_factory):
    """Point XDG data and state homes at per-test directories (DOG-024).

    Outside the test's own tmp_path, because tests assert on exactly what they create
    there. Tests that need specific paths still set them with `set_xdg_paths` or
    `monkeypatch.setenv`, which win over this fixture.
    """
    homes = tmp_path_factory.mktemp("xdg")
    monkeypatch.setenv("XDG_DATA_HOME", str(homes / "data"))
    monkeypatch.setenv("XDG_STATE_HOME", str(homes / "state"))


@pytest.fixture(autouse=True)
def _scrub_inherited_git_repository_selection(monkeypatch):
    """Removes inherited Git repository-selection variables for every test.

    Defense in depth only. The real fix is that test helpers and production
    code launch git through `howlplane.control_plane.git_env`, which sanitizes the
    environment itself -- a fresh clone must be safe even with no conftest and
    no patched hook. Tests that deliberately prove that guarantee re-set these
    variables with `monkeypatch.setenv`, which wins over this fixture.
    """
    for name in GIT_REPOSITORY_SELECTION_ENV_VARS:
        monkeypatch.delenv(name, raising=False)


@pytest.fixture(scope="session")
def _path_without_provider_clis(tmp_path_factory):
    return path_without(provider_binaries(), os.environ.get("PATH", ""), tmp_path_factory.mktemp("path-without-provider-clis"))


@pytest.fixture(autouse=True)
def _hide_real_provider_clis(request, monkeypatch, _path_without_provider_clis):
    """Ordinary runs never find the operator's real agent CLIs on PATH.

    CI has no agent CLI installed; a developer machine usually has several, and
    tests that discover providers would probe and call them (see
    tests/_provider_isolation.py). `live` tests and runs with
    HOWLPLANE_LIVE_PROVIDERS keep the real PATH. Tests that install fake CLIs
    set PATH themselves with `monkeypatch.setenv`, which wins over this fixture.
    """
    if os.environ.get("HOWLPLANE_LIVE_PROVIDERS") or request.node.get_closest_marker("live"):
        return
    monkeypatch.setenv("PATH", _path_without_provider_clis)


@pytest.fixture(autouse=True)
def _isolate_agent_readiness_cache(monkeypatch, tmp_path):
    """Keep every test away from the operator's real agent readiness cache.

    Orchestration reads readiness evidence for routing and writes real session
    outcomes back to it; a test must neither see nor pollute live evidence.
    """
    monkeypatch.setenv("HOWLPLANE_AGENT_READINESS_FILE", str(tmp_path / "agent_readiness.json"))


@pytest.fixture(autouse=True)
def _ignore_the_operators_control_plane_home(monkeypatch):
    """No test reads the operator's own control-plane location from the environment.

    A shell profile exporting a stale `HOWLPLANE_HOME` failed eight unrelated
    tests, because the CLI refuses an invalid one (issues.md #30). Tests that need
    a control plane set it with `private_control_plane` or `monkeypatch.setenv`,
    which win over this fixture.
    """
    for name in ("HOWLPLANE_HOME", "HOWLPLANE_DIR", "AI_KNOWLEDGE_LIBRARY"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture(autouse=True)
def _isolate_workspace_trust(monkeypatch, tmp_path_factory):
    """Keep every test away from real vendor trust stores and HowlPlane authorizations.

    Fake agent CLIs do not enforce trust, so by default the pytest base
    directory is trusted (as an operator-prepared root would be) and existing
    routing tests are unaffected. Trust tests point these at their own stores.
    """
    base = tmp_path_factory.getbasetemp().resolve()
    # Outside the test's own tmp_path: tests assert on exactly what they create there.
    stores = tmp_path_factory.mktemp("trust-stores")
    slug = re.sub(r"^-+|-+$", "", re.sub(r"-+", "-", re.sub(r"[^a-zA-Z0-9]", "-", str(base))))
    marker = stores / "cursor-data" / "projects" / slug
    marker.mkdir(parents=True)
    (marker / ".workspace-trusted").write_text(json.dumps({"workspacePath": str(base), "trustMethod": "test"}))
    devin_store = stores / "devin_trusted_workspaces.json"
    devin_store.write_text(json.dumps({"trusted_paths": [str(base)]}))
    monkeypatch.setenv("CURSOR_DATA_DIR", str(stores / "cursor-data"))
    monkeypatch.setenv("HOWLPLANE_DEVIN_TRUST_FILE", str(devin_store))
    monkeypatch.setenv("HOWLPLANE_WORKSPACE_AUTHORIZATION_FILE", str(stores / "workspace_authorizations.json"))


@pytest.fixture(autouse=True)
def _pin_workspace_trust_policy(monkeypatch):
    """Tests run under the built-in `prepare` policy unless they choose another.

    The operator's real config (for example `policy = "bypass"`) must never
    change what the suite asserts. Policy tests override or delete this.
    """
    from howlplane.control_plane import workspace_trust
    workspace_trust.reset_cli_policy()
    monkeypatch.setenv(workspace_trust.POLICY_ENV, workspace_trust.PREPARE)
    configured = workspace_trust._configured_policy
    # Only an explicitly supplied loader is read; the operator's own config never is.
    monkeypatch.setattr(workspace_trust, "_configured_policy",
                        lambda loader=None: None if loader is None else configured(loader))
    yield
    workspace_trust.reset_cli_policy()


@pytest.fixture(autouse=True)
def _pin_connected_operating_mode(monkeypatch):
    """Tests run as a connected install unless they opt into `local_only`.

    The built-in default is `local_only`, and the operator's real config would
    otherwise decide hosted routing for the whole suite (CI has none).
    """
    monkeypatch.setattr("howlplane.control_plane.agent_readiness.hosted_probes_allowed", lambda: True)


@pytest.fixture(autouse=True)
def setup_test_environment(request, monkeypatch):
    """
    Ensures deterministic compiler discovery and fake agent availability
    for all unit, synthesis, and CLI tests across clean CI and local environments.
    """
    repo_root = Path(__file__).resolve().parents[1]
    fake_compiler = repo_root / "tests" / "fake_compiler.py"
    module_name = Path(str(request.node.fspath)).name

    # If HOWLFRAME_BIN is not set and howlframe is not on PATH, point to fake_compiler
    # -- ONLY for unit and contract tests. Real integration and acceptance tests
    # must NEVER have fake_compiler injected, ensuring external binary fidelity.
    is_integration_or_acceptance = (
        module_name in _INTEGRATION_MODULES
        or module_name in _ACCEPTANCE_MODULES
        or module_name in _REAL_COMPILER_INTEGRATION_MODULES
        or "integration" in {m.name for m in request.node.iter_markers()}
        or "acceptance" in {m.name for m in request.node.iter_markers()}
    )
    if not is_integration_or_acceptance:
        if not os.environ.get("HOWLFRAME_BIN") and not shutil.which("howlframe"):
            if fake_compiler.is_file():
                monkeypatch.setenv("HOWLFRAME_BIN", str(fake_compiler))

    # In automated test runs, set deterministic baseline mode unless live providers requested
    if not os.environ.get("HOWLPLANE_LIVE_PROVIDERS") and not os.environ.get("HOWLPLANE_SYNTHESIS_MODE"):
        monkeypatch.setenv("HOWLPLANE_SYNTHESIS_MODE", "deterministic_baseline")
