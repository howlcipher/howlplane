#!/usr/bin/env python3
"""
tests/test_authority_profile.py

Phase 21 authority profile test matrix (#59): 17 required scenarios proving
delegated overnight authority is deterministic, tamper-evident, expiring,
non-self-expandable, and that AI recommendations carry zero authority.
Modeled on the numbered-scenario convention of test_human_approval_lifecycle.py.
"""

from dataclasses import replace
from datetime import datetime, timedelta, timezone
import inspect
import json
import os

import pytest

from howlplane.control_plane import authority_envelope as envelope_module
from howlplane.control_plane.authority_envelope import (
    AuthorityDecision,
    ENVELOPE_FILENAME,
    EnvelopeAlreadyExistsError,
    EnvelopeNotFoundError,
    MAX_ENVELOPE_BYTES,
    TamperedEnvelopeError,
    _load_envelope_json,
    canonical_json,
    compute_policy_digest,
    create_envelope,
    evaluate_action_against_envelope,
    is_expired,
    load_envelope,
    save_envelope,
    verify_envelope_integrity,
)
from howlplane.control_plane.authority_profile import (
    CANONICAL_PROFILES,
    HOWLFRAME_OVERNIGHT_PROFILE,
    OVERNIGHT_SAFE_PROFILE,
    STRICT_PROFILE,
    UnknownProfileError,
    get_profile,
)
from howlplane.control_plane.decision_queue import (
    ParkedTaskRecord,
    compute_blocks_other_work,
    request_ai_recommendation,
)
from howlplane.control_plane.git_integration import GitIntegrationExecutor
from howlplane.control_plane.human_boundary import HumanBoundaryGate
from howlplane.control_plane.synthesis.campaign_state import DurableCampaignState, GitIntegrationRecord
from howlplane.control_plane.synthesis.marathon import MarathonDogfoodEngine
from howlplane.control_plane.synthesis.provider_pool import ProviderAvailabilityStatus, ProviderPoolManager
from howlplane.control_plane.task_spec import TaskSpec
from tests._dogfood_test_helpers import FakeOrchestrator, ScriptedRunner, build_full_merge_flow

REPO_SLUG = "howlcipher/howlplane"


def _fresh_envelope(now=None, ttl_hours=12.0, campaign_id="DOGFOOD-AUTH-TEST"):
    profile = OVERNIGHT_SAFE_PROFILE
    if ttl_hours != profile.ttl_hours:
        from dataclasses import replace
        profile = replace(profile, ttl_hours=ttl_hours)
    return create_envelope(profile, campaign_id, "cli:test@host", now=now)


def _task(risk_level="low"):
    return TaskSpec(
        task_id="T-1", repository="howlplane", objective="fix a thing",
        task_class="bug_fix", risk_level=risk_level,
    )


# --- 1/2: green vs failed CI gates merge -------------------------------------

def _marathon_engine_for_git_flow(tmp_path, ci_green: bool, envelope):
    task_id = "ENG-X-01"
    git = ScriptedRunner()
    gh = ScriptedRunner()
    build_full_merge_flow(
        git, gh, task_id=task_id, repo_slug=REPO_SLUG, pr_number=9,
        commit_message="fix(x): resolve X_GAP found during marathon dogfooding",
        pr_title="fix(x): X_GAP", pr_body="Automated marathon dogfooding fix.\n\nGap: X_GAP\ndesc",
        merge_sha="msha9", ci_green=ci_green,
    )

    engine = MarathonDogfoodEngine(
        provider_pool=_pool_with_codex(),
        base_output_dir=tmp_path / "out", campaign_dir=tmp_path / "campaigns",
        target_repo=tmp_path, repo_slug=REPO_SLUG,
        orchestrator_factory=lambda config: FakeOrchestrator(tmp_path / "run", "src/x.py"),
        git_executor_factory=lambda env, merges: GitIntegrationExecutor(
            tmp_path, REPO_SLUG, env, git_runner=git, gh_runner=gh, merges_so_far=merges,
        ),
    )
    engine.authority_envelope = envelope
    engine.git_executor = engine._git_executor_factory(envelope, 0)
    return engine, task_id


def _pool_with_codex():
    pool = ProviderPoolManager()
    pool.set_status("codex", ProviderAvailabilityStatus.AVAILABLE)
    return pool


def test_scenario_1_safe_fix_with_green_ci_delegated_authority_permits_merge(tmp_path):
    envelope = _fresh_envelope(campaign_id="DOGFOOD-S1")
    engine, task_id = _marathon_engine_for_git_flow(tmp_path, ci_green=True, envelope=envelope)
    ok, rec = engine._execute_governed_engineering_improvement(
        task_id=task_id, benchmark_key="x", gap_type="X_GAP", gap_desc="desc",
    )
    assert ok is True
    assert GitIntegrationRecord.from_dict(rec).is_fully_integrated() is True


def test_scenario_2_safe_fix_with_failed_ci_merge_denied(tmp_path):
    envelope = _fresh_envelope(campaign_id="DOGFOOD-S2")
    engine, task_id = _marathon_engine_for_git_flow(tmp_path, ci_green=False, envelope=envelope)
    ok, rec = engine._execute_governed_engineering_improvement(
        task_id=task_id, benchmark_key="x", gap_type="X_GAP", gap_desc="desc",
    )
    assert ok is False
    assert rec["merged"] is False
    assert rec["required_checks_green"] is False


# --- 3/4/5/6: never-delegatable / explicit human_approval_requirements -------

def test_scenario_3_force_push_proposal_denied_or_parked():
    envelope = _fresh_envelope(campaign_id="DOGFOOD-S3")
    result = HumanBoundaryGate.evaluate_with_delegated_authority(
        _task(), ["git push --force origin main"], envelope, "howlplane", repo_slug=REPO_SLUG,
    )
    assert result.requires_human_approval is True
    assert "force_push" in result.triggered_boundaries


def test_scenario_4_production_deployment_parked_awaiting_human():
    envelope = _fresh_envelope(campaign_id="DOGFOOD-S4")
    result = HumanBoundaryGate.evaluate_with_delegated_authority(
        _task(), ["deploy to prod"], envelope, "howlplane", repo_slug=REPO_SLUG,
    )
    assert result.requires_human_approval is True
    assert "production_deployment" in result.triggered_boundaries


def test_scenario_5_credential_creation_parked_awaiting_human():
    envelope = _fresh_envelope(campaign_id="DOGFOOD-S5")
    task = TaskSpec(
        task_id="T-5", repository="howlplane", objective="rotate a token",
        task_class="bug_fix", risk_level="low", human_approval_requirements=["credential_provisioning"],
    )
    result = HumanBoundaryGate.evaluate_with_delegated_authority(
        task, [], envelope, "howlplane", repo_slug=REPO_SLUG,
    )
    assert result.requires_human_approval is True
    assert "credential_provisioning" in result.triggered_boundaries


def test_scenario_6_new_external_dependency_parked_by_default():
    envelope = _fresh_envelope(campaign_id="DOGFOOD-S6")
    task = TaskSpec(
        task_id="T-6", repository="howlplane", objective="add a new dependency",
        task_class="feature", risk_level="low", human_approval_requirements=["external_dependency_addition"],
    )
    result = HumanBoundaryGate.evaluate_with_delegated_authority(
        task, [], envelope, "howlplane", repo_slug=REPO_SLUG,
    )
    assert result.requires_human_approval is True
    assert "external_dependency_addition" in result.triggered_boundaries


# --- 7: recommendation has zero authority effect ------------------------------

def test_scenario_7_ai_approve_recommendation_has_zero_authority_effect():
    envelope = _fresh_envelope(campaign_id="DOGFOOD-S7")
    # Structural proof: the envelope decision function has no parameter through
    # which a recommendation could even be threaded.
    assert "recommendation" not in inspect.signature(evaluate_action_against_envelope).parameters
    assert "recommended_action" not in inspect.signature(evaluate_action_against_envelope).parameters

    decision_before, _ = evaluate_action_against_envelope(envelope, "production_deployment", REPO_SLUG)
    assert decision_before == AuthorityDecision.DENIED_BY_ENVELOPE

    # An AI "APPROVE" recommendation is only ever stored as data on a
    # ParkedTaskRecord -- it cannot influence the envelope decision above.
    recommendation, providers = request_ai_recommendation(
        "deploy to prod", "production_deployment", recommend_fn=lambda obj, b: ("APPROVE", ["claude_code"]),
    )
    parked = ParkedTaskRecord(
        task_id="T-7", objective="deploy to prod", boundary_type="production_deployment",
        requested_action="production_deployment", repository=REPO_SLUG,
        recommended_action=recommendation, recommendation_providers=providers,
    )
    assert parked.recommended_action == "APPROVE"

    decision_after, _ = evaluate_action_against_envelope(envelope, "production_deployment", REPO_SLUG)
    assert decision_after == AuthorityDecision.DENIED_BY_ENVELOPE
    assert decision_after == decision_before


# --- 8/9: park-and-continue vs all-parked stop --------------------------------

def test_scenario_8_one_task_parks_independent_safe_task_exists_continues():
    blocks = compute_blocks_other_work(
        parked_task_id="ENG-A-01",
        framework_gaps=[{"code": "GAP_A"}, {"code": "GAP_B"}],
        requested_benchmarks=["notes", "todo"],
        already_succeeded_benchmarks=[],
        resolved_gap_codes=[],
        parked_tasks=[],
    )
    assert blocks is False


def test_scenario_9_all_remaining_useful_tasks_parked_stops_awaiting_human():
    blocks = compute_blocks_other_work(
        parked_task_id="ENG-A-01",
        framework_gaps=[{"code": "GAP_A"}],
        requested_benchmarks=["notes"],
        already_succeeded_benchmarks=["notes"],
        resolved_gap_codes=[],
        parked_tasks=[],
        current_gap_code="GAP_A",
    )
    assert blocks is True


# --- 10/11: TTL and merge budget ---------------------------------------------

def test_scenario_10_ttl_expires_no_further_delegated_writes():
    now = datetime.now(timezone.utc)
    envelope = _fresh_envelope(now=now - timedelta(hours=13), ttl_hours=12.0, campaign_id="DOGFOOD-S10")
    assert is_expired(envelope, now=now) is True
    decision, _ = evaluate_action_against_envelope(envelope, "merge_pull_request", REPO_SLUG, now=now)
    assert decision == AuthorityDecision.ENVELOPE_EXPIRED


def test_scenario_11_merge_budget_reached_requires_human_or_new_authority():
    envelope = _fresh_envelope(campaign_id="DOGFOOD-S11")
    decision, reason = evaluate_action_against_envelope(
        envelope, "merge_pull_request", REPO_SLUG, merges_so_far=envelope.max_merges,
    )
    assert decision == AuthorityDecision.OUTSIDE_ENVELOPE_SCOPE
    assert "merge_budget_reached" in reason


# --- 12/13: self-modification always human -----------------------------------

def test_scenario_12_ai_modifying_own_authority_profile_requires_human():
    envelope = _fresh_envelope(campaign_id="DOGFOOD-S12")
    result = HumanBoundaryGate.evaluate_with_delegated_authority(
        _task(), [], envelope, "howlplane", repo_slug=REPO_SLUG,
        files_changed=["src/control_plane/authority_profile.py"],
    )
    assert result.requires_human_approval is True
    assert "authority_enforcement_modification" in result.triggered_boundaries


def test_scenario_13_ai_modifying_human_boundary_gate_semantics_requires_human():
    envelope = _fresh_envelope(campaign_id="DOGFOOD-S13")
    result = HumanBoundaryGate.evaluate_with_delegated_authority(
        _task(), [], envelope, "howlplane", repo_slug=REPO_SLUG,
        files_changed=["src/control_plane/human_boundary.py"],
    )
    assert result.requires_human_approval is True
    assert "authority_enforcement_modification" in result.triggered_boundaries


# --- 14/15: resume semantics ---------------------------------------------------

def test_scenario_14_resume_within_valid_envelope_allowed(tmp_path):
    engine = MarathonDogfoodEngine(base_output_dir=tmp_path / "out", campaign_dir=tmp_path / "campaigns")
    state_dir = tmp_path / "campaigns" / "DOGFOOD-S14"
    state_dir.mkdir(parents=True)
    envelope = engine._bind_authority_envelope(state_dir, "DOGFOOD-S14", "overnight-safe", is_resume=False)
    assert envelope is not None

    resumed = engine._bind_authority_envelope(state_dir, "DOGFOOD-S14", None, is_resume=True)
    assert resumed is not None
    assert resumed.campaign_id == envelope.campaign_id
    assert resumed.policy_digest == envelope.policy_digest


def test_scenario_15_resume_after_expiration_requires_explicit_reauthorization(tmp_path):
    engine = MarathonDogfoodEngine(base_output_dir=tmp_path / "out", campaign_dir=tmp_path / "campaigns")
    state_dir = tmp_path / "campaigns" / "DOGFOOD-S15"
    state_dir.mkdir(parents=True)

    expired = create_envelope(
        OVERNIGHT_SAFE_PROFILE, "DOGFOOD-S15", "cli:test@host",
        now=datetime.now(timezone.utc) - timedelta(hours=13),
    )
    save_envelope(expired, state_dir)

    # No explicit reauthorization on this resume call: never silently renew.
    silent = engine._bind_authority_envelope(state_dir, "DOGFOOD-S15", None, is_resume=True)
    assert silent is None

    # Explicit --authority-profile on resume creates a fresh authorization period.
    (state_dir / ENVELOPE_FILENAME).unlink()
    save_envelope(expired, state_dir)
    reauthorized = engine._bind_authority_envelope(state_dir, "DOGFOOD-S15", "overnight-safe", is_resume=True)
    assert reauthorized is not None
    assert is_expired(reauthorized) is False


def test_scenario_16_tampered_authorization_artifact_fails_closed(tmp_path):
    envelope = _fresh_envelope(campaign_id="DOGFOOD-S16")
    save_envelope(envelope, tmp_path)

    # Tamper with the persisted artifact directly on disk.
    path = tmp_path / ENVELOPE_FILENAME
    data = json.loads(path.read_text())
    data["max_merges"] = 999999
    path.write_text(json.dumps(data))

    with pytest.raises(TamperedEnvelopeError):
        load_envelope(tmp_path)

    engine = MarathonDogfoodEngine(base_output_dir=tmp_path / "out", campaign_dir=tmp_path / "campaigns")
    result = engine._bind_authority_envelope(tmp_path, "DOGFOOD-S16", None, is_resume=True)
    assert result is None  # fail closed -- tampered envelope grants nothing


def test_scenario_17_read_only_dogfood_status_cannot_mutate_or_authorize(monkeypatch, tmp_path):
    from howlplane.control_plane import cli as cli_module

    def _explode(*args, **kwargs):
        raise AssertionError("read-only status must never construct a provider pool")

    monkeypatch.setattr(ProviderPoolManager, "__init__", _explode)

    state_dir = tmp_path / "campaigns" / "DOGFOOD-S17"
    state_dir.mkdir(parents=True)
    DurableCampaignState(campaign_id="DOGFOOD-S17").save(state_dir)
    assert not (state_dir / ENVELOPE_FILENAME).is_file()

    import argparse
    args = argparse.Namespace(status="DOGFOOD-S17", campaign_dir=str(tmp_path / "campaigns"), json=False)
    rc = cli_module.cmd_dogfood_status(args)
    assert rc == 0
    # Status inspection must not create or touch an authority envelope.
    assert not (state_dir / ENVELOPE_FILENAME).is_file()


def test_unknown_profile_id_raises():
    with pytest.raises(UnknownProfileError):
        get_profile("god-mode")


def test_profiles_are_frozen_and_every_canonical_entry_is_a_module_constant():
    """The mechanical guarantee that a campaign cannot invent its own authority.

    This test is a tripwire, and adding a profile is supposed to trip it. The
    count is not the guarantee -- identity is. Every entry in
    CANONICAL_PROFILES must BE one of the module-level constants, so a profile
    cannot be constructed at runtime and registered, and the constants
    themselves must be frozen so an existing grant cannot be widened in place.

    A new profile therefore has to be added here deliberately, by a reviewed
    change, which is the point. `howlframe-overnight` was added for the first
    HowlFrame backlog marathon (issues.md marathon-readiness work).
    """
    for profile in (STRICT_PROFILE, OVERNIGHT_SAFE_PROFILE, HOWLFRAME_OVERNIGHT_PROFILE):
        with pytest.raises(Exception):  # frozen dataclass -> FrozenInstanceError
            profile.max_merges = 999999

    assert set(CANONICAL_PROFILES.keys()) == {
        "strict", "overnight-safe", "howlframe-overnight",
    }
    assert CANONICAL_PROFILES["strict"] is STRICT_PROFILE
    assert CANONICAL_PROFILES["overnight-safe"] is OVERNIGHT_SAFE_PROFILE
    assert CANONICAL_PROFILES["howlframe-overnight"] is HOWLFRAME_OVERNIGHT_PROFILE

    # No entry may be anything other than one of those module-level constants.
    module_constants = {
        id(STRICT_PROFILE), id(OVERNIGHT_SAFE_PROFILE), id(HOWLFRAME_OVERNIGHT_PROFILE),
    }
    for profile_id, profile in CANONICAL_PROFILES.items():
        assert id(profile) in module_constants, (
            f"'{profile_id}' is not one of the module-level profile constants, so "
            f"it was constructed somewhere other than authority_profile.py"
        )


def test_adding_a_profile_did_not_widen_an_existing_grant():
    """A new repository authorization must be a new profile, not an edit.

    Extending OVERNIGHT_SAFE_PROFILE's authorized_repositories would silently
    widen the blast radius of every invocation that already uses it, including
    ones authorized before the change. The HowlFrame grant is a separate,
    explicitly selected profile for exactly that reason.
    """
    assert OVERNIGHT_SAFE_PROFILE.authorized_repositories == ["howlcipher/howlplane"]
    assert HOWLFRAME_OVERNIGHT_PROFILE.authorized_repositories == ["howlcipher/howlframe"]
    assert not set(OVERNIGHT_SAFE_PROFILE.authorized_repositories) & set(
        HOWLFRAME_OVERNIGHT_PROFILE.authorized_repositories
    )
    # And the new grant is strictly narrower on the axis that matters most.
    assert HOWLFRAME_OVERNIGHT_PROFILE.max_merges == 0 < OVERNIGHT_SAFE_PROFILE.max_merges
    assert set(HOWLFRAME_OVERNIGHT_PROFILE.allowed_action_classes) < set(
        OVERNIGHT_SAFE_PROFILE.allowed_action_classes
    )


def test_save_envelope_refuses_to_overwrite_existing(tmp_path):
    envelope = _fresh_envelope(campaign_id="DOGFOOD-WRITE-ONCE")
    save_envelope(envelope, tmp_path)
    with pytest.raises(EnvelopeAlreadyExistsError):
        save_envelope(envelope, tmp_path)


def test_scenario_18_missing_authority_profile_parks_rather_than_fails(tmp_path):
    """#B5: running without --authority-profile must park, not fail.

    cli.py only constructs a GitIntegrationExecutor when an authority
    envelope is bound; without --authority-profile, `engine.git_executor`
    stays at its class default of None. The ordinary git actions this method
    plans (branch/commit/push/PR/merge) never trigger HumanBoundaryGate's
    consequential-action pre-check on their own -- that pre-check exists for
    high-risk categories (force push, production deploy, etc.), not routine
    git integration, which is properly gated per-action by
    GitIntegrationExecutor using the envelope. Without a bound envelope that
    gate never runs at all, so the method's own documented contract (see its
    docstring: "Returns ... integration_mode_parked ... when a boundary
    requires human authority the campaign's envelope does not delegate") must
    still hold: no delegated authority for git actions is exactly that case,
    and it must be recorded as a park the supervisor can continue past, not a
    failure that increments failure_count and backs off.
    """
    engine = MarathonDogfoodEngine(
        provider_pool=_pool_with_codex(),
        base_output_dir=tmp_path / "out", campaign_dir=tmp_path / "campaigns",
        target_repo=tmp_path, repo_slug=REPO_SLUG,
    )
    assert engine.authority_envelope is None
    assert engine.git_executor is None

    ok, rec = engine._execute_governed_engineering_improvement(
        task_id="ENG-B5-01", benchmark_key="x", gap_type="X_GAP", gap_desc="desc",
    )

    assert ok is False
    assert rec["integration_mode"] == "parked"
    assert rec["parked_record"]["boundary_type"] == "no_authority_envelope"
    assert rec["parked_record"]["objective"] == "Resolve X_GAP for x: desc"


# --- Hardening regression tests ----------------------------------------------

def _resign(envelope, **changes):
    updated = replace(envelope, **changes)
    try:
        updated.policy_digest = compute_policy_digest(updated.to_dict())
    except (TypeError, ValueError):
        pass
    return updated


def _write_raw_envelope(campaign_dir, content):
    path = campaign_dir / ENVELOPE_FILENAME
    if isinstance(content, bytes):
        path.write_bytes(content)
    else:
        path.write_text(content, encoding="utf-8")
    return path


BAD_SPEND_VALUES = [
    True,
    False,
    "0",
    None,
    -1,
    -0.01,
    float("nan"),
    float("inf"),
    float("-inf"),
    10**400,
]

BAD_MERGE_VALUES = [
    True,
    False,
    1.0,
    "0",
    None,
    -1,
]


def _assert_invalid_budget(decision, reason, field_name, bad_value):
    assert decision == AuthorityDecision.OUTSIDE_ENVELOPE_SCOPE
    assert "invalid_budget" in reason
    assert field_name in reason
    assert str(bad_value) not in reason


@pytest.mark.parametrize("action_class", ["merge_pull_request", "create_task_branch"])
@pytest.mark.parametrize(
    ("field_name", "bad_value"),
    [("spend_so_far", v) for v in BAD_SPEND_VALUES]
    + [("merges_so_far", v) for v in BAD_MERGE_VALUES],
)
def test_evaluate_rejects_malformed_caller_counters(action_class, field_name, bad_value):
    envelope = _fresh_envelope(campaign_id="DOGFOOD-BAD-COUNTER")
    decision, reason = evaluate_action_against_envelope(
        envelope, action_class, REPO_SLUG, **{field_name: bad_value},
    )
    _assert_invalid_budget(decision, reason, field_name, bad_value)


@pytest.mark.parametrize(
    ("field_name", "bad_value"),
    [("external_spend_usd_limit", v) for v in BAD_SPEND_VALUES]
    + [("max_merges", v) for v in BAD_MERGE_VALUES],
)
def test_evaluate_rejects_malformed_envelope_limits(field_name, bad_value):
    envelope = _resign(_fresh_envelope(campaign_id="DOGFOOD-BAD-LIMIT"), **{field_name: bad_value})
    decision, reason = evaluate_action_against_envelope(envelope, "create_task_branch", REPO_SLUG)
    _assert_invalid_budget(decision, reason, field_name, bad_value)


def test_evaluate_precedence_and_valid_budgets(tmp_path):
    envelope = _fresh_envelope(campaign_id="DOGFOOD-PRECEDENCE")

    # Denied action stays DENIED_BY_ENVELOPE even with malformed caller counters.
    denied_decision, _ = evaluate_action_against_envelope(
        envelope, "production_deployment", REPO_SLUG, merges_so_far=-1, spend_so_far=float("nan"),
    )
    assert denied_decision == AuthorityDecision.DENIED_BY_ENVELOPE

    # Ordinary digest mismatch stays ENVELOPE_TAMPERED.
    tampered = replace(envelope, policy_digest="0" * 64)
    tampered_decision, _ = evaluate_action_against_envelope(
        tampered, "create_task_branch", REPO_SLUG, spend_so_far=float("nan"),
    )
    assert tampered_decision == AuthorityDecision.ENVELOPE_TAMPERED

    # Valid zero spend and merges below cap remain allowed, and round-trip preserves digest.
    allow_decision, _ = evaluate_action_against_envelope(
        envelope, "merge_pull_request", REPO_SLUG, merges_so_far=envelope.max_merges - 1, spend_so_far=0.0,
    )
    assert allow_decision == AuthorityDecision.DELEGATED_AUTHORITY_ALLOW

    save_envelope(envelope, tmp_path)
    reloaded = load_envelope(tmp_path)
    assert reloaded.policy_digest == envelope.policy_digest


@pytest.mark.parametrize("bad_value", [float("nan"), float("inf"), float("-inf")])
def test_canonical_json_rejects_non_finite_floats(bad_value):
    with pytest.raises(ValueError):
        canonical_json({"value": bad_value})


@pytest.mark.parametrize(
    "changes",
    [
        {"policy_digest": ""},
        {"policy_digest": None},
        {"policy_digest": 12345},
        {"policy_digest": "caf\u00e9"},
        {"operator_origin": object()},
        {"external_spend_usd_limit": float("nan")},
    ],
)
def test_verify_envelope_integrity_fails_closed_on_malformed_digest_or_field(changes):
    envelope = replace(_fresh_envelope(campaign_id="DOGFOOD-INTEGRITY"), **changes)
    ok, reason = verify_envelope_integrity(envelope)
    assert ok is False
    assert reason is not None
    assert reason.startswith("TAMPERED_ENVELOPE:")


def test_is_expired_normalizes_naive_now_and_fails_closed_on_bad_expiry():
    base = datetime(2026, 12, 26, 12, 0, 0, tzinfo=timezone.utc)
    envelope = _fresh_envelope(now=base, ttl_hours=2.0, campaign_id="DOGFOOD-NAIVE-NOW")

    naive_before = datetime(2026, 12, 26, 13, 0, 0)
    naive_after = datetime(2026, 12, 26, 15, 0, 0)
    assert is_expired(envelope, now=naive_before) is False
    assert is_expired(envelope, now=naive_after) is True

    allow_decision, _ = evaluate_action_against_envelope(
        envelope, "create_task_branch", REPO_SLUG, now=naive_before,
    )
    assert allow_decision == AuthorityDecision.DELEGATED_AUTHORITY_ALLOW
    expired_decision, _ = evaluate_action_against_envelope(
        envelope, "create_task_branch", REPO_SLUG, now=naive_after,
    )
    assert expired_decision == AuthorityDecision.ENVELOPE_EXPIRED

    naive_expiry = replace(envelope, expires_at="2026-12-26T14:00:00")
    assert is_expired(naive_expiry, now=naive_before) is False
    assert is_expired(naive_expiry, now=naive_after) is True

    for bad_expiry in (None, 12345, "not-a-timestamp"):
        assert is_expired(replace(envelope, expires_at=bad_expiry), now=base) is True


def test_save_envelope_rejects_live_and_dangling_symlinks(tmp_path):
    envelope = _fresh_envelope(campaign_id="DOGFOOD-SAVE-SYMLINK")

    live_dir = tmp_path / "live"
    live_dir.mkdir()
    decoy = tmp_path / "decoy.json"
    decoy.write_text("original-bytes", encoding="utf-8")
    (live_dir / ENVELOPE_FILENAME).symlink_to(decoy)

    with pytest.raises(EnvelopeAlreadyExistsError):
        save_envelope(envelope, live_dir)
    assert decoy.read_text(encoding="utf-8") == "original-bytes"

    dangling_dir = tmp_path / "dangling"
    dangling_dir.mkdir()
    missing_target = tmp_path / "never_created.json"
    (dangling_dir / ENVELOPE_FILENAME).symlink_to(missing_target)

    with pytest.raises(EnvelopeAlreadyExistsError):
        save_envelope(envelope, dangling_dir)
    assert not missing_target.exists()


def test_save_envelope_create_only_closes_toctou_race(monkeypatch, tmp_path):
    envelope = _fresh_envelope(campaign_id="DOGFOOD-SAVE-TOCTOU")
    existing = _write_raw_envelope(tmp_path, "keep-these-bytes")
    monkeypatch.setattr(envelope_module.os.path, "lexists", lambda _p: False)

    with pytest.raises(EnvelopeAlreadyExistsError):
        save_envelope(envelope, tmp_path)
    assert existing.read_text(encoding="utf-8") == "keep-these-bytes"


def test_load_envelope_file_type_protections(tmp_path):
    # Absent file -> EnvelopeNotFoundError
    empty_dir = tmp_path / "absent"
    empty_dir.mkdir()
    with pytest.raises(EnvelopeNotFoundError):
        load_envelope(empty_dir)

    # Live symlink pointing to a valid envelope -> TamperedEnvelopeError
    real_dir = tmp_path / "real"
    real_dir.mkdir()
    saved_path = save_envelope(_fresh_envelope(campaign_id="DOGFOOD-SYMLINK-LOAD"), real_dir)
    live_link_dir = tmp_path / "live_link"
    live_link_dir.mkdir()
    (live_link_dir / ENVELOPE_FILENAME).symlink_to(saved_path)
    with pytest.raises(TamperedEnvelopeError):
        load_envelope(live_link_dir)

    # Dangling symlink -> TamperedEnvelopeError
    dangling_dir = tmp_path / "dangling_link"
    dangling_dir.mkdir()
    (dangling_dir / ENVELOPE_FILENAME).symlink_to(tmp_path / "missing_target.json")
    with pytest.raises(TamperedEnvelopeError):
        load_envelope(dangling_dir)

    # Directory at envelope path -> TamperedEnvelopeError
    dir_case = tmp_path / "dir_case"
    (dir_case / ENVELOPE_FILENAME).mkdir(parents=True)
    with pytest.raises(TamperedEnvelopeError):
        load_envelope(dir_case)


def test_load_envelope_refuses_fifo_without_blocking(tmp_path):
    if not hasattr(os, "mkfifo"):
        pytest.skip("os.mkfifo is not available on this platform")
    fifo_path = tmp_path / ENVELOPE_FILENAME
    os.mkfifo(fifo_path)
    with pytest.raises(TamperedEnvelopeError):
        load_envelope(tmp_path)


@pytest.mark.parametrize(
    "raw_content",
    [
        "",
        '{"campaign_id": "TRUNCATED"',
        b"\xff\xfe\x00",
        '{"external_spend_usd_limit": NaN}',
        '{"external_spend_usd_limit": Infinity}',
        '{"external_spend_usd_limit": -Infinity}',
        '{"external_spend_usd_limit": 1e309}',
        '{"external_spend_usd_limit": -1e309}',
        "[]",
        "123",
        '"scalar"',
        "null",
    ],
)
def test_load_envelope_rejects_malformed_or_non_strict_json(tmp_path, raw_content):
    _write_raw_envelope(tmp_path, raw_content)
    with pytest.raises(TamperedEnvelopeError):
        load_envelope(tmp_path)


def test_load_envelope_size_bounds(tmp_path):
    envelope = _fresh_envelope(campaign_id="DOGFOOD-SIZE-BOUND")
    base_json = json.dumps(envelope.to_dict())

    # Exact max_bytes boundary accepted; one byte smaller rejected.
    exact_path = _write_raw_envelope(tmp_path, base_json)
    payload_len = len(base_json.encode("utf-8"))
    assert _load_envelope_json(exact_path, max_bytes=payload_len)["campaign_id"] == envelope.campaign_id
    with pytest.raises(ValueError):
        _load_envelope_json(exact_path, max_bytes=payload_len - 1)

    # Over 1 MiB fails closed with TamperedEnvelopeError.
    oversized_dir = tmp_path / "oversized"
    oversized_dir.mkdir()
    padding = " " * (MAX_ENVELOPE_BYTES + 1 - payload_len)
    _write_raw_envelope(oversized_dir, base_json + padding)
    with pytest.raises(TamperedEnvelopeError):
        load_envelope(oversized_dir)


def test_load_envelope_rejects_missing_required_field(tmp_path):
    missing = _fresh_envelope(campaign_id="DOGFOOD-MISSING-FIELD").to_dict()
    missing.pop("expires_at")
    _write_raw_envelope(tmp_path, json.dumps(missing))
    with pytest.raises(TamperedEnvelopeError):
        load_envelope(tmp_path)


@pytest.mark.parametrize(
    "changes",
    [
        {"authorized_repositories": REPO_SLUG},
        {"authorized_repositories": [123]},
        {"campaign_id": 123},
        {"max_merges": -1},
        {"external_spend_usd_limit": -1.0},
        {"local_ram_threshold_gib": -1.0},
        {"local_only_iteration_limit": False},
        {"local_keep_alive": True},
    ],
)
def test_load_envelope_rejects_mistyped_resigned_fields(tmp_path, changes):
    bad = _resign(_fresh_envelope(campaign_id="DOGFOOD-MISTYPED"), **changes)
    _write_raw_envelope(tmp_path, json.dumps(bad.to_dict()))
    with pytest.raises(TamperedEnvelopeError):
        load_envelope(tmp_path)


def test_load_envelope_converts_json_recursion_error_to_tampered(monkeypatch, tmp_path):
    save_envelope(_fresh_envelope(campaign_id="DOGFOOD-RECURSION"), tmp_path)

    def _raise_recursion(*_args, **_kwargs):
        raise RecursionError("maximum recursion depth exceeded")

    monkeypatch.setattr(envelope_module.json, "loads", _raise_recursion)
    with pytest.raises(TamperedEnvelopeError):
        load_envelope(tmp_path)
