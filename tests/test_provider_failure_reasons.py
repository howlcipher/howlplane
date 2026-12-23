#!/usr/bin/env python3
"""Focused tests for durable retention and display of per-provider failure reasons."""

from datetime import timedelta
import json
from pathlib import Path
import shutil
from typing import Dict, Optional, Tuple

import pytest

from howlplane.control_plane import cli
from howlplane.control_plane.agent_execution import FakeAgentBackend
from howlplane.control_plane.agent_registry import AgentRegistry
from howlplane.control_plane.authority_envelope import create_envelope, save_envelope
from howlplane.control_plane.authority_profile import get_profile
from howlplane.control_plane.factory.campaign import prepare_campaign, resolve_campaign
from howlplane.control_plane.factory.dispatcher import DispatchOutcome, MarathonDispatcherAdapter
from howlplane.control_plane.factory.work_item import WorkItem, WorkItemOrigin, WorkItemState, WorkItemStore
from howlplane.control_plane.git_integration import GitIntegrationExecutor
from howlplane.control_plane.resource_models import (
    AuthenticationStatus,
    BackendReadiness,
    ReadinessStatus,
)
from howlplane.control_plane.synthesis.campaign_state import (
    DurableCampaignState,
    GitIntegrationRecord,
)
from howlplane.control_plane.synthesis.marathon import (
    MarathonDogfoodEngine,
    _PROVIDER_FAILURE_REASON_LIMIT,
)
from howlplane.control_plane.synthesis.provider_pool import (
    ProviderAvailabilityStatus,
    ProviderPoolManager,
    ProviderResourceSettings,
)
from tests._dogfood_test_helpers import (
    ProviderScriptedOrchestrator,
    ScriptedRunner,
    build_full_merge_flow,
    init_minimal_python_repo,
)
from tests._factory_test_helpers import (
    FakeProviderPool,
    RecordingDispatcher,
    START,
    make_supervisor,
    ready_work_item,
)


class _ReadinessBackend(FakeAgentBackend):
    """Fake backend reporting a deterministic readiness status without touching host binaries."""

    def __init__(self, agent_id: str, readiness: ReadinessStatus):
        super().__init__(agent_id=agent_id)
        self._readiness = readiness

    def probe_readiness(self) -> BackendReadiness:
        installed = self._readiness != ReadinessStatus.MISSING_EXECUTABLE
        auth = (
            AuthenticationStatus.AUTH_REQUIRED
            if self._readiness == ReadinessStatus.AUTH_REQUIRED
            else AuthenticationStatus.AUTHENTICATED
        )
        return BackendReadiness(
            status=self._readiness,
            installed=installed,
            reachable=installed,
            authentication=auth,
            reason=self._readiness.value if self._readiness != ReadinessStatus.READY else None,
        )


def _build_configured_pool(
    *,
    disabled: Tuple[str, ...] = ("codex", "gemini_cli", "local_ollama"),
    readiness_overrides: Optional[Dict[str, ReadinessStatus]] = None,
) -> ProviderPoolManager:
    registry = AgentRegistry()
    overrides = readiness_overrides or {
        "claude_code": ReadinessStatus.AUTH_REQUIRED,
        "cursor": ReadinessStatus.MISSING_EXECUTABLE,
    }
    resources = {
        profile.resource_id: ProviderResourceSettings(enabled=(profile.resource_id not in disabled))
        for profile in registry.list_resources()
        if not profile.requires_explicit_configuration
    }

    def resolve_backend(agent_id: str) -> FakeAgentBackend:
        status = overrides.get(agent_id, ReadinessStatus.READY)
        return _ReadinessBackend(agent_id, status)

    pool = ProviderPoolManager(
        registry=registry,
        resources=resources,
        operating_mode="connected",
        backend_resolver=resolve_backend,
        probe_on_start=True,
    )
    for rid in ("agy", "devin_cli"):
        if rid in pool.get_all_statuses():
            pool.set_status(rid, ProviderAvailabilityStatus.AVAILABLE)
    return pool


def _build_engine(
    tmp_path: Path,
    repo_root: Path,
    pool: ProviderPoolManager,
    script: Dict[str, Tuple[str, str]],
    *,
    campaign_id: str,
    repo_slug: str = "howlcipher/howlplane",
    campaign_dir: Optional[Path] = None,
    envelope: Optional[object] = None,
    git: Optional[ScriptedRunner] = None,
    gh: Optional[ScriptedRunner] = None,
) -> Tuple[MarathonDogfoodEngine, ProviderScriptedOrchestrator]:
    bound_envelope = envelope or create_envelope(
        get_profile("overnight-safe"), campaign_id, "cli:test@host"
    )
    orch = ProviderScriptedOrchestrator(repo_root / "run", script)
    git_r = git or ScriptedRunner()
    gh_r = gh or ScriptedRunner()
    engine = MarathonDogfoodEngine(
        provider_pool=pool,
        base_output_dir=tmp_path / "out",
        campaign_dir=campaign_dir or (tmp_path / "campaigns"),
        target_repo=repo_root,
        repo_slug=repo_slug,
        orchestrator_factory=lambda _config: orch,
        git_executor_factory=lambda env, merges: GitIntegrationExecutor(
            repo_root,
            repo_slug,
            env,
            git_runner=git_r,
            gh_runner=gh_r,
            merges_so_far=merges,
        ),
    )
    engine.authority_envelope = bound_envelope
    engine.git_executor = engine._git_executor_factory(bound_envelope, 0)
    return engine, orch


# ---------------------------------------------------------------------------
# 1. Backward compatibility
# ---------------------------------------------------------------------------


def test_schema_defaults_missing_and_null_provider_failure_reasons():
    git_missing = GitIntegrationRecord.from_dict({"task_id": "T-1", "target_repo": "repo"})
    git_null = GitIntegrationRecord.from_dict(
        {"task_id": "T-2", "target_repo": "repo", "provider_failure_reasons": None}
    )
    assert git_missing.provider_failure_reasons == {}
    assert git_null.provider_failure_reasons == {}

    base_wi = WorkItem.create(
        origin=WorkItemOrigin.EXISTING_BACKLOG,
        repository="howlcipher/howlplane",
        title="Backward compat item",
        identity_keys=["issues.md", "1"],
    )
    raw = base_wi.to_dict()
    raw.pop("provider_failure_reasons", None)
    assert WorkItem.from_dict(raw).provider_failure_reasons == {}
    raw["provider_failure_reasons"] = None
    assert WorkItem.from_dict(raw).provider_failure_reasons == {}

    outcome_default = DispatchOutcome(
        success=False,
        work_item_id=base_wi.work_item_id,
        next_work_item_state=WorkItemState.DEFERRED,
        reason="NO_ELIGIBLE_PROVIDER_REMAINING",
    )
    outcome_null = DispatchOutcome(
        success=False,
        work_item_id=base_wi.work_item_id,
        next_work_item_state=WorkItemState.DEFERRED,
        reason="NO_ELIGIBLE_PROVIDER_REMAINING",
        provider_failure_reasons=None,  # type: ignore[arg-type]
    )
    assert outcome_default.provider_failure_reasons == {}
    assert outcome_null.provider_failure_reasons == {}


# ---------------------------------------------------------------------------
# 2. Marathon failover collection (configured + legacy + redaction + clearing)
# ---------------------------------------------------------------------------


def test_configured_pool_collects_distinct_skip_and_attempt_reasons(tmp_path):
    repo_root = init_minimal_python_repo(tmp_path / "repo")
    pool = _build_configured_pool()
    script = {
        "agy": ("unavailable", "Error: timeout waiting for response\n"),
        "devin_cli": ("unavailable", "Error: credits exhausted\n"),
    }
    engine, orch = _build_engine(tmp_path, repo_root, pool, script, campaign_id="CFG-REASONS")
    state_dir = tmp_path / "campaigns" / "CFG-REASONS"
    state_dir.mkdir(parents=True, exist_ok=True)
    state = DurableCampaignState(campaign_id="CFG-REASONS")

    ok, rec = engine._execute_governed_engineering_improvement(
        task_id="ENG-REASONS-CFG",
        benchmark_key="reasons",
        gap_type="REASONS",
        gap_desc="verify per-provider reasons",
        risk_level="medium",
        campaign_state=state,
        state_dir=state_dir,
    )

    assert ok is False
    assert rec["failure_reason"].startswith("NO_ELIGIBLE_PROVIDER_REMAINING")
    assert orch.attempted == ["agy", "devin_cli"]

    reasons = rec["provider_failure_reasons"]
    assert reasons["codex"] == "OPERATOR_DISABLED"
    assert reasons["claude_code"] == "AUTH_REQUIRED"
    assert reasons["cursor"] == "MISSING_EXECUTABLE"
    assert "TRANSPORT_UNAVAILABLE" in reasons["agy"]
    assert "timeout waiting for response" in reasons["agy"]
    assert "ALREADY_ATTEMPTED" not in reasons["agy"]
    assert "QUOTA_EXHAUSTED" in reasons["devin_cli"]
    assert "credits exhausted" in reasons["devin_cli"]
    assert "ALREADY_ATTEMPTED" not in reasons["devin_cli"]


def test_legacy_pool_collects_distinct_skip_and_attempt_reasons(tmp_path):
    repo_root = init_minimal_python_repo(tmp_path / "repo")
    pool = ProviderPoolManager()
    assert pool._legacy_mode is True
    pool.set_status("codex", ProviderAvailabilityStatus.DISABLED)
    pool.set_status("claude_code", ProviderAvailabilityStatus.AUTH_REQUIRED)
    pool.set_status("cursor", ProviderAvailabilityStatus.MISSING_EXECUTABLE)
    pool.set_status("local_ollama", ProviderAvailabilityStatus.AVAILABLE)
    pool.set_status("agy", ProviderAvailabilityStatus.AVAILABLE)
    pool.set_status("devin_cli", ProviderAvailabilityStatus.AVAILABLE)

    script = {
        "agy": ("unavailable", "Error: timeout waiting for response\n"),
        "devin_cli": ("unavailable", "Error: credits exhausted\n"),
    }
    engine, orch = _build_engine(tmp_path, repo_root, pool, script, campaign_id="LEG-REASONS")
    ok, rec = engine._execute_governed_engineering_improvement(
        task_id="ENG-REASONS-LEG",
        benchmark_key="reasons",
        gap_type="REASONS",
        gap_desc="verify legacy reasons",
        risk_level="medium",
    )

    assert ok is False
    assert rec["failure_reason"].startswith("NO_ELIGIBLE_PROVIDER_REMAINING")
    assert orch.attempted == ["agy", "devin_cli"]

    reasons = rec["provider_failure_reasons"]
    assert reasons["codex"] == "DISABLED"
    assert reasons["claude_code"] == "AUTH_REQUIRED"
    assert reasons["cursor"] == "MISSING_EXECUTABLE"
    assert reasons["local_ollama"] == "LOCAL_INELIGIBLE"
    assert "timeout waiting for response" in reasons["agy"]
    assert "credits exhausted" in reasons["devin_cli"]


def test_provider_failure_reasons_redact_secrets_collapse_whitespace_and_bound_length(tmp_path):
    repo_root = init_minimal_python_repo(tmp_path / "repo")
    pool = _build_configured_pool()
    secret_stderr = (
        "Error: timeout waiting for response\n"
        "  Authorization: Bearer sk-supersecret9876543210\n"
        "  token=mysecretvalue12345  " + ("z" * 400)
    )
    script = {
        "agy": ("unavailable", secret_stderr),
        "devin_cli": ("unavailable", "Error: credits exhausted\n"),
    }
    engine, _orch = _build_engine(tmp_path, repo_root, pool, script, campaign_id="REDACT-REASONS")
    ok, rec = engine._execute_governed_engineering_improvement(
        task_id="ENG-REDACT",
        benchmark_key="redact",
        gap_type="REDACT",
        gap_desc="verify redaction",
        risk_level="medium",
    )

    assert ok is False
    agy_reason = rec["provider_failure_reasons"]["agy"]
    assert "sk-supersecret9876543210" not in agy_reason
    assert "mysecretvalue12345" not in agy_reason
    assert "[REDACTED]" in agy_reason
    assert "\n" not in agy_reason
    assert "  " not in agy_reason
    assert agy_reason.endswith("...")
    assert len(agy_reason) <= _PROVIDER_FAILURE_REASON_LIMIT + 3


def test_failover_success_and_supervisor_retry_clear_provider_failure_reasons(tmp_path):
    repo_root = init_minimal_python_repo(tmp_path / "repo")
    pool = _build_configured_pool()
    git, gh = ScriptedRunner(), ScriptedRunner()
    build_full_merge_flow(
        git,
        gh,
        task_id="ENG-CLEAR",
        repo_slug="howlcipher/howlplane",
        pr_number=42,
        commit_message="fix: failover success",
        pr_title="fix: failover success",
        pr_body="Automated fix",
        merge_sha="msha42",
        ci_green=True,
    )
    script = {
        "agy": ("unavailable", "Error: timeout waiting for response\n"),
        "devin_cli": ("complete", ""),
    }
    engine, _orch = _build_engine(
        tmp_path, repo_root, pool, script, campaign_id="CLEAR-REASONS", git=git, gh=gh
    )
    ok, rec = engine._execute_governed_engineering_improvement(
        task_id="ENG-CLEAR",
        benchmark_key="clear",
        gap_type="CLEAR",
        gap_desc="succeed on second provider",
        risk_level="medium",
    )
    assert ok is True
    assert rec["provider"] == "devin_cli"
    assert rec["provider_failure_reasons"] == {}

    # Supervisor retry/success clears previously persisted provider_failure_reasons on WorkItem.
    sup_dir = tmp_path / "sup_state"
    dispatcher = RecordingDispatcher([
        DispatchOutcome(
            success=False,
            work_item_id="placeholder",
            next_work_item_state=WorkItemState.DEFERRED,
            reason="NO_ELIGIBLE_PROVIDER_REMAINING: tried agy",
            blocker="provider_unavailable",
            provider_unavailable=True,
            retry_after=(START + timedelta(seconds=10)).isoformat(),
            provider_failure_reasons={"agy": "TRANSPORT_UNAVAILABLE: timeout", "codex": "OPERATOR_DISABLED"},
        ),
        DispatchOutcome(
            success=True,
            work_item_id="placeholder",
            next_work_item_state=WorkItemState.SHIPPED,
            reason="governed_lifecycle_completed",
            git_record={"provider": "devin_cli", "merged": True},
        ),
    ])
    fake_pool = FakeProviderPool(has_capacity=True)
    supervisor, now, _sleeps = make_supervisor(
        tmp_path, dispatcher=dispatcher, pool=fake_pool, state_dir=sup_dir
    )
    item = ready_work_item(supervisor.work_item_store, title="Retry clearing test", key="retry-clear")
    dispatcher.outcomes[0].work_item_id = item.work_item_id
    dispatcher.outcomes[1].work_item_id = item.work_item_id

    supervisor.tick()
    deferred_item = supervisor.work_item_store.load(item.work_item_id)
    assert deferred_item.state == WorkItemState.DEFERRED
    assert deferred_item.provider_failure_reasons == {
        "agy": "TRANSPORT_UNAVAILABLE: timeout",
        "codex": "OPERATOR_DISABLED",
    }

    now["t"] += timedelta(seconds=20)
    supervisor.tick()
    shipped_item = supervisor.work_item_store.load(item.work_item_id)
    assert shipped_item.state == WorkItemState.SHIPPED
    assert shipped_item.provider_failure_reasons == {}


# ---------------------------------------------------------------------------
# 3. End-to-end worktree-removal survival & CLI rendering test
# ---------------------------------------------------------------------------


def test_provider_failure_reasons_survive_worktree_removal_and_render_in_status(
    tmp_path, monkeypatch, capsys
):
    source_repo = init_minimal_python_repo(tmp_path / "source_repo")
    xdg_state = tmp_path / "xdg_state"
    xdg_data = tmp_path / "xdg_data"
    monkeypatch.setenv("XDG_STATE_HOME", str(xdg_state))
    monkeypatch.setenv("XDG_DATA_HOME", str(xdg_data))
    monkeypatch.chdir(source_repo)

    campaign = prepare_campaign(resolve_campaign(source_repo))
    assert campaign.target_dir.is_dir()
    assert campaign.metadata_path.is_file()

    envelope = create_envelope(
        get_profile("overnight-safe"), campaign.repository.campaign_id, "cli:test@host"
    )
    save_envelope(envelope, campaign.state_dir / "campaign")

    pool = _build_configured_pool()
    script = {
        "agy": ("unavailable", "Error: timeout waiting for response\n"),
        "devin_cli": ("unavailable", "Error: credits exhausted\n"),
    }

    def engine_factory() -> MarathonDogfoodEngine:
        engine, _orch = _build_engine(
            tmp_path,
            campaign.target_dir,
            pool,
            script,
            campaign_id=campaign.repository.campaign_id,
            repo_slug=campaign.target_dir.name,
            campaign_dir=campaign.state_dir / "marathon",
            envelope=envelope,
        )
        return engine

    supervisor, _now, _sleeps = make_supervisor(
        tmp_path,
        dispatcher=MarathonDispatcherAdapter(engine_factory),
        pool=pool,
        state_dir=campaign.state_dir,
    )
    item = ready_work_item(
        supervisor.work_item_store,
        title="Retain provider reasons",
        key="retain-reasons",
        repository=campaign.target_dir.name,
    )

    supervisor.tick()

    # Explicitly delete the managed worktree directory to prove durability lives in state_dir.
    shutil.rmtree(campaign.target_dir)
    assert not campaign.target_dir.exists()

    reloaded_store = WorkItemStore(campaign.state_dir / "work_items", read_only=True)
    reloaded = reloaded_store.load(item.work_item_id)
    assert reloaded.state == WorkItemState.DEFERRED
    assert reloaded.admission_blocked_reason.startswith("NO_ELIGIBLE_PROVIDER_REMAINING")
    expected_reasons = reloaded.provider_failure_reasons
    assert expected_reasons["codex"] == "OPERATOR_DISABLED"
    assert expected_reasons["claude_code"] == "AUTH_REQUIRED"
    assert expected_reasons["cursor"] == "MISSING_EXECUTABLE"
    assert "TRANSPORT_UNAVAILABLE" in expected_reasons["agy"]
    assert "timeout waiting for response" in expected_reasons["agy"]
    assert "QUOTA_EXHAUSTED" in expected_reasons["devin_cli"]
    assert "credits exhausted" in expected_reasons["devin_cli"]

    # 1) howlplane factory status --verbose
    assert cli.main(["factory", "status", "--verbose"]) == 0
    factory_verbose_out = capsys.readouterr().out
    assert item.work_item_id in factory_verbose_out
    for provider, reason in expected_reasons.items():
        assert f"{provider}: {reason}" in factory_verbose_out

    # 2) howlplane factory status --json
    assert cli.main(["factory", "status", "--json"]) == 0
    factory_json = json.loads(capsys.readouterr().out)
    parked = [p for p in factory_json["parked_items"] if p["work_item_id"] == item.work_item_id]
    assert len(parked) == 1
    assert parked[0]["provider_failure_reasons"] == expected_reasons

    # 3) howlplane status --verbose
    assert cli.main(["status", "--verbose"]) == 0
    top_verbose_out = capsys.readouterr().out
    assert "PROJECT STATUS" in top_verbose_out
    assert "HowlPlane Factory" in top_verbose_out
    assert item.work_item_id in top_verbose_out
    for provider, reason in expected_reasons.items():
        assert f"{provider}: {reason}" in top_verbose_out

    # 4) howlplane status --verbose --json
    assert cli.main(["status", "--verbose", "--json"]) == 0
    top_json = json.loads(capsys.readouterr().out)
    top_parked = [p for p in top_json["parked_items"] if p["work_item_id"] == item.work_item_id]
    assert len(top_parked) == 1
    assert top_parked[0]["provider_failure_reasons"] == expected_reasons
