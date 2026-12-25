"""Resume routing contracts; no provider completion or acceptance is simulated."""

import pytest

from howlplane.control_plane import orchestration as module
from howlplane.control_plane.cli import build_parser
from howlplane.control_plane.presentation.errors import OperatorFailure
from tests.test_orchestration import arguments, repository
from tests.test_orchestration_capability_recovery import install_all, persist


def session(tmp_path, monkeypatch):
    repo = repository(tmp_path)
    install_all(tmp_path, monkeypatch)
    monkeypatch.setattr(module.agent_readiness, "cached_summaries", lambda: {})
    doc = module.setup(arguments(repo, claude_code="UNAVAILABLE"), repo)
    doc["status"] = "INTERRUPTED"
    path = persist(doc)
    return repo, doc, path


def resume_args(repo, *flags):
    return build_parser().parse_args(["orchestrate", "resume", "--repo", str(repo), *flags])


def test_resume_literal_provider_options_precede_orchestrator_selection(tmp_path, monkeypatch):
    repo, _, path = session(tmp_path, monkeypatch)
    routes = []
    discovered = []
    def models(agent):
        discovered.append(agent)
        return ["m1", "m2"]
    monkeypatch.setattr(module, "discover_models", models)

    def intercept_dispatch(document, role, agent, _model, _repo):
        routes.append((role, agent))
        assert document["orchestrator"] == "claude_code"
        assert document["agents"]["codex"]["state"] == "UNAVAILABLE"
        raise KeyboardInterrupt

    monkeypatch.setattr(module, "execute_assignment", intercept_dispatch)
    assert module.command(resume_args(repo, "--orchestrator", "claude_code",
                                     "--codex", "UNAVAILABLE", "--claude-code", "AUTO")) == 130
    assert routes == [("planning", "claude_code")]
    assert discovered == ["claude_code"]
    assert path.exists()


def test_resume_without_options_preserves_unavailable_provider(tmp_path, monkeypatch):
    repo, _, _ = session(tmp_path, monkeypatch)
    def checkpoint(document, *_args):
        assert document["agents"]["claude_code"]["state"] == "UNAVAILABLE"
        assert document["orchestrator"] == "codex"
        return 2
    monkeypatch.setattr(module, "run", checkpoint)
    assert module.command(resume_args(repo)) == 2


@pytest.mark.parametrize("negative", ["capability", "authentication", "quota", "trust"])
def test_resume_auto_cannot_revive_fresh_negative_readiness(tmp_path, monkeypatch, negative):
    repo, _, path = session(tmp_path, monkeypatch)
    before = path.read_bytes()
    record = {
        "unattended_execution": False if negative == "capability" else True,
        "unattended_source": "negative cache", "last_verified_at": module.now(),
        "authenticated": negative != "authentication",
        "capacity": {"state": "QUOTA_EXHAUSTED" if negative == "quota" else "UNKNOWN", "limits": []},
        "live_smoke": {"status": "PASS", "verified_at": module.now()},
    }
    monkeypatch.setattr(module.agent_readiness, "cached_summaries", lambda: {"claude_code": record})
    if negative == "trust":
        monkeypatch.setattr(module.workspace_trust, "check", lambda *_args: {
            "state": module.workspace_trust.TRUST_REQUIRED, "workspace": str(repo),
            "checked_at": module.now(),
        })
        monkeypatch.setattr(module.workspace_trust, "effective", lambda *_args: {
            "effective_state": module.workspace_trust.TRUST_REQUIRED, "mechanism": "strict",
        })
    monkeypatch.setattr(module, "run", lambda *_args: pytest.fail("negative readiness must not dispatch"))
    with pytest.raises((OperatorFailure, module.OrchestrateRequestError)):
        module.command(resume_args(repo, "--orchestrator", "claude_code", "--claude-code", "AUTO"))
    assert path.read_bytes() == before


def test_resume_auto_retains_session_hard_failures_and_capacity(tmp_path, monkeypatch):
    repo, doc, _ = session(tmp_path, monkeypatch)
    module.record_failure(doc, "claude_code", "implementation", "m1", "EXECUTION_PERMISSION_REQUIRED")
    module.record_failure(doc, "codex", "planning", "m1", "AUTHENTICATION_REQUIRED")
    module.record_failure(doc, "agy", "implementation", "m1", "SESSION_LIMIT")
    module.record_failure(doc, "agy", "implementation", "m2", "QUOTA_EXHAUSTED")
    module.record_failure(doc, "cursor", "implementation", "UNKNOWN", "QUOTA_EXHAUSTED")
    doc["attempts"].append({"stage": "planning", "agent": "codex", "model": "m1",
                            "state": "REVOKED", "failure": "AUTHENTICATION_REQUIRED"})
    persist(doc)
    def checkpoint(document, *_args):
        assert document["agents"]["claude_code"]["capabilities"]["unattended_execution"] is False
        assert document["agents"]["codex"]["state"] == "UNAVAILABLE"
        assert document["agents"]["cursor"]["state"] == "UNAVAILABLE"
        assert document["agents"]["agy"]["capacity"]["implementation"]["reason"] == "SESSION_LIMIT"
        assert document["model_states"]["agy:m2"] == "EXHAUSTED"
        assert not any(agent in {"claude_code", "codex", "agy", "cursor"}
                       for agent, _ in module.candidates(document, "implementation"))
        return 2
    monkeypatch.setattr(module, "run", checkpoint)
    assert module.command(resume_args(repo, "--claude-code", "AUTO", "--codex", "AUTO",
                                     "--agy", "AUTO", "--cursor", "AUTO", "--orchestrator", "AUTO")) == 2


def test_resume_explicit_unavailable_orchestrator_fails_without_state_write(tmp_path, monkeypatch):
    repo, _, path = session(tmp_path, monkeypatch)
    before = path.read_bytes()
    monkeypatch.setattr(module, "run", lambda *_args: pytest.fail("invalid lead must not dispatch"))
    with pytest.raises(OperatorFailure):
        module.command(resume_args(repo, "--orchestrator", "codex", "--codex", "UNAVAILABLE"))
    assert path.read_bytes() == before


@pytest.mark.parametrize("failure", ["AUTHENTICATION_REQUIRED", "QUOTA_EXHAUSTED"])
def test_reservation_cannot_mask_retained_unavailable_failure(tmp_path, monkeypatch, failure):
    repo, doc, _ = session(tmp_path, monkeypatch)
    module.record_failure(doc, "claude_code", "planning", "UNKNOWN", failure)
    doc["attempts"].append({"stage": "planning", "agent": "claude_code", "model": "UNKNOWN",
                            "state": "REVOKED", "failure": failure})
    persist(doc)
    monkeypatch.setattr(module, "run", lambda *_args: 2)
    assert module.command(resume_args(repo, "--claude-code", "RESERVED")) == 2
    monkeypatch.setattr(module, "run", lambda *_args: pytest.fail("reservation cannot clear hard failures"))
    with pytest.raises(OperatorFailure):
        module.command(resume_args(repo, "--claude-code", "AUTO", "--orchestrator", "claude_code"))


def test_resume_auto_acceptance_retains_usable_lead_past_unavailable_first_provider(tmp_path, monkeypatch):
    repo, doc, _ = session(tmp_path, monkeypatch)
    doc.update({"policy": "PLAN + EXECUTE", "stage": "acceptance", "implementer": "external"})
    persist(doc)
    calls = []
    def intercept_dispatch(document, role, agent, _model, _repo):
        calls.append((role, agent))
        assert document["requested_orchestrator"] == "AUTO"
        raise KeyboardInterrupt
    monkeypatch.setattr(module, "execute_assignment", intercept_dispatch)
    assert module.command(resume_args(repo, "--orchestrator", "AUTO", "--claude-code", "UNAVAILABLE",
                                     "--codex", "AUTO")) == 130
    assert calls == [("acceptance", "codex")]


def test_resume_auto_cannot_shop_recorded_acceptance_rejection(tmp_path, monkeypatch):
    repo, doc, _ = session(tmp_path, monkeypatch)
    doc.update({"policy": "PLAN + EXECUTE", "stage": "acceptance", "implementer": "external"})
    module.record_failure(doc, "codex", "acceptance", "m1", "ACCEPTANCE_REJECTED_OR_UNCONFIRMED")
    persist(doc)
    monkeypatch.setattr(module, "execute_assignment", lambda *_args: pytest.fail("rejection must not be shopped"))
    assert module.command(resume_args(repo, "--orchestrator", "AUTO", "--codex", "AUTO",
                                     "--claude-code", "AUTO")) == 2


@pytest.mark.parametrize("moment,eligible", [
    ("2026-12-25T02:09:59+00:00", False),
    ("2026-12-25T02:10:00+00:00", True),
    ("2026-12-25T02:10:01+00:00", True),
])
@pytest.mark.parametrize("failure,model", [
    ("ENGINEERING_FAILURE", "UNKNOWN"),
    ("SESSION_LIMIT", "UNKNOWN"),
    ("SESSION_LIMIT", "m1"),
])
def test_explicit_claude_resume_window(tmp_path, monkeypatch, moment, eligible, failure, model):
    repo, doc, _ = session(tmp_path, monkeypatch)
    finish = "2026-12-24T23:37:15.752288+00:00"
    attempt = {"agent": "claude_code", "stage": "planning", "model": model,
               "state": "REVOKED", "exit_code": 1, "failure": failure,
               "finished_at": finish, "repo_before": "same", "repo_after": "same",
               "error": "You've hit your 5-hour limit · resets 9:10pm (America/Detroit)"}
    doc["attempts"].append(attempt)
    entry = module.record_failure(doc, "claude_code", "planning", model, failure,
                                  "2026-12-24T23:37:15.752747+00:00")
    if failure == "SESSION_LIMIT":
        attempt["reset_at"] = entry["reset_at"] = "2026-12-25T02:10:00+00:00"
    monkeypatch.setattr(module, "now", lambda: moment)
    before = attempt.copy()
    options = arguments(repo, claude_code="AUTO")
    module.resume_provider_options(doc, options, repo)
    assert any(agent == "claude_code" for agent, _ in module.candidates(doc, "planning")) is eligible
    if failure == "SESSION_LIMIT":
        assert (doc["model_states"].get(f"claude_code:{model}") != "EXHAUSTED") is eligible
    assert attempt == before
    module.resume_provider_options(doc, options, repo)
    assert any(agent == "claude_code" for agent, _ in module.candidates(doc, "planning")) is eligible


@pytest.mark.parametrize("override", [
    {"exit_code": 0}, {"repo_after": "changed"}, {"error": "ordinary failure"},
    {"error": "You've hit your 5-hour limit · resets 9:10pm (America/Detroit) in prose"},
    {"state": "SUCCEEDED"}, {"finished_at": "2026-12-23T23:37:15+00:00"},
])
def test_legacy_claude_resume_keeps_unattributed_failure(tmp_path, monkeypatch, override):
    repo, doc, _ = session(tmp_path, monkeypatch)
    finish = "2026-12-24T23:37:15+00:00"
    attempt = {"agent": "claude_code", "stage": "planning", "model": "UNKNOWN",
               "state": "REVOKED", "exit_code": 1, "failure": "ENGINEERING_FAILURE",
               "finished_at": finish, "repo_before": "same", "repo_after": "same",
               "error": "You've hit your 5-hour limit · resets 9:10pm (America/Detroit)"}
    attempt.update(override)
    doc["attempts"].append(attempt)
    module.record_failure(doc, "claude_code", "planning", "UNKNOWN", "ENGINEERING_FAILURE", finish)
    monkeypatch.setattr(module, "now", lambda: "2026-12-25T03:00:00+00:00")
    module.resume_provider_options(doc, arguments(repo, claude_code="AUTO"), repo)
    assert not any(agent == "claude_code" for agent, _ in module.candidates(doc, "planning"))


def test_actual_resume_dispatches_elapsed_legacy_claude(tmp_path, monkeypatch):
    repo, doc, _ = session(tmp_path, monkeypatch)
    finish = "2026-12-24T23:37:15+00:00"
    doc["attempts"].append({"agent": "claude_code", "stage": "planning", "model": "UNKNOWN",
                            "state": "REVOKED", "exit_code": 1, "failure": "ENGINEERING_FAILURE",
                            "finished_at": finish, "repo_before": "same", "repo_after": "same",
                            "error": "You've hit your 5-hour limit · resets 9:10pm (America/Detroit)"})
    module.record_failure(doc, "claude_code", "planning", "UNKNOWN", "ENGINEERING_FAILURE", finish)
    persist(doc)
    monkeypatch.setattr(module, "now", lambda: "2026-12-25T03:00:00+00:00")
    calls = []
    def dispatch(document, role, agent, model, _repo):
        calls.append((role, agent))
        assert document["attempts"][0]["failure"] == "ENGINEERING_FAILURE"
        raise KeyboardInterrupt
    monkeypatch.setattr(module, "execute_assignment", dispatch)
    assert module.command(resume_args(repo, "--claude-code", "AUTO", "--orchestrator", "claude_code")) == 130
    assert calls == [("planning", "claude_code")]


def test_claude_new_window_records_reset_in_session_and_readiness(tmp_path, monkeypatch, capsys):
    from tests.test_orchestration import result
    repo = repository(tmp_path)
    install_all(tmp_path, monkeypatch)
    monkeypatch.setattr(module.agent_readiness, "cached_summaries", lambda: {})
    monkeypatch.setattr(module, "now", lambda: "2026-12-24T23:37:15+00:00")
    monkeypatch.setattr(module.agent_readiness, "now",
                        lambda: module.agent_readiness.parse_time(module.now()))
    monkeypatch.setattr(module, "discover_models", lambda agent: [])
    monkeypatch.setattr(module, "execute_assignment", lambda document, role, agent, model, cwd:
                        result(agent, role, False, "You've hit your 5-hour limit · resets 9:10pm (America/Detroit)"))
    args = arguments(repo, orchestrator="claude_code", claude_code="AUTO", failover="OFF",
                     codex="RESERVED", agy="RESERVED", cursor="RESERVED", devin_cli="RESERVED")
    assert module.command(args) == 2
    matching = [doc for doc in module.active_sessions(module.state_root(), repo, include_terminal=True)
                if doc["attempts"]]
    doc = matching[0]
    reset = "2026-12-25T02:10:00+00:00"
    assert doc["attempts"][0]["failure"] == "SESSION_LIMIT"
    assert doc["attempts"][0]["reset_at"] == reset
    assert doc["agents"]["claude_code"]["capacity"]["planning"]["reset_at"] == reset
    assert module.agent_readiness.load_cache()["claude_code"]["limits"][0]["expires_at"] == reset
    assert reset in capsys.readouterr().out


@pytest.mark.parametrize("block", ["omitted_auto", "newer_attempt", "competing_quota", "fresh_model_limit"])
def test_legacy_resume_preserves_competing_evidence(tmp_path, monkeypatch, block):
    repo, doc, _ = session(tmp_path, monkeypatch)
    finish = "2026-12-24T23:37:15+00:00"
    attempt = {"agent": "claude_code", "stage": "planning", "model": "m1",
               "state": "REVOKED", "exit_code": 1, "failure": "ENGINEERING_FAILURE",
               "finished_at": finish, "repo_before": "same", "repo_after": "same",
               "error": "You've hit your 5-hour limit · resets 9:10pm (America/Detroit)"}
    doc["attempts"].append(attempt)
    module.record_failure(doc, "claude_code", "planning", "m1", "ENGINEERING_FAILURE", finish)
    if block == "newer_attempt":
        doc["attempts"].append({**attempt, "failure": "ENGINEERING_FAILURE", "error": "newer failure"})
    elif block == "competing_quota":
        module.record_failure(doc, "claude_code", "review", "m1", "QUOTA_EXHAUSTED", finish)
    elif block == "fresh_model_limit":
        monkeypatch.setattr(module.agent_readiness, "cached_summaries", lambda: {"claude_code": {
            "unattended_execution": True, "unattended_source": "test", "last_verified_at": finish,
            "authenticated": True, "capacity": {"state": "UNKNOWN", "limits": [
                {"model": "m1", "state": "QUOTA_EXHAUSTED"}]},
            "live_smoke": {"status": "PASS", "verified_at": finish},
        }})
    monkeypatch.setattr(module, "now", lambda: "2026-12-25T03:00:00+00:00")
    module.resume_provider_options(doc, arguments(repo, claude_code=None if block == "omitted_auto" else "AUTO"), repo)
    assert doc["agents"]["claude_code"]["capacity"]["planning"]["reason"] == "ENGINEERING_FAILURE"
    assert not any(agent == "claude_code" for agent, _ in module.candidates(doc, "planning"))


def test_repeated_claude_limit_at_reset_can_resume_on_next_minute(tmp_path, monkeypatch):
    from tests.test_orchestration import result
    repo = repository(tmp_path)
    install_all(tmp_path, monkeypatch, models=())
    clock = ["2026-12-24T23:37:15+00:00"]
    monkeypatch.setattr(module, "now", lambda: clock[0])
    monkeypatch.setattr(module.agent_readiness, "now", lambda: module.agent_readiness.parse_time(clock[0]))
    calls = []
    line = "You've hit your 5-hour limit · resets 9:10pm (America/Detroit)"
    def dispatch(document, role, agent, model, cwd):
        calls.append((role, agent))
        if len(calls) == 3:
            raise KeyboardInterrupt
        return result(agent, role, False, line)
    monkeypatch.setattr(module, "execute_assignment", dispatch)
    args = arguments(repo, orchestrator="claude_code", claude_code="AUTO", failover="OFF",
                     codex="RESERVED", agy="RESERVED", cursor="RESERVED", devin_cli="RESERVED")
    assert module.command(args) == 2
    clock[0] = "2026-12-25T02:10:05+00:00"
    assert module.command(resume_args(repo, "--claude-code", "AUTO")) == 2
    doc = module.active_sessions(module.state_root(), repo, include_terminal=True)[0]
    assert doc["attempts"][-1]["reset_at"] == "2026-12-25T02:11:00+00:00"
    assert len(calls) == 2
    clock[0] = "2026-12-25T02:10:59+00:00"
    assert module.command(resume_args(repo, "--claude-code", "AUTO")) == 2
    assert len(calls) == 2
    clock[0] = "2026-12-25T02:11:00+00:00"
    assert module.command(resume_args(repo, "--claude-code", "AUTO")) == 130
    assert len(calls) == 3


@pytest.mark.parametrize("line", [
    "You've hit your weekly limit · resets Sep 16 at 2pm (America/Detroit)",
    "You've hit your daily limit · resets Sep 16, 2026 at 2pm (America/Detroit)",
])
def test_window_without_concrete_five_hour_reset_remains_excluded(tmp_path, monkeypatch, line):
    repo, doc, _ = session(tmp_path, monkeypatch)
    finish = "2026-12-24T23:37:15+00:00"
    doc["attempts"].append({"agent": "claude_code", "stage": "planning", "model": "m1",
                            "state": "REVOKED", "exit_code": 1, "failure": "SESSION_LIMIT",
                            "finished_at": finish, "repo_before": "same", "repo_after": "same", "error": line})
    module.record_failure(doc, "claude_code", "planning", "m1", "SESSION_LIMIT", finish)
    monkeypatch.setattr(module, "now", lambda: "2026-12-25T03:00:00+00:00")
    module.resume_provider_options(doc, arguments(repo, claude_code="AUTO"), repo)
    assert doc["agents"]["claude_code"]["capacity"]["planning"]["reason"] == "SESSION_LIMIT"
    assert doc["model_states"]["claude_code:m1"] == "EXHAUSTED"
