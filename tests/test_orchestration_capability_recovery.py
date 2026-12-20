"""Regression contracts for capability recovery, hard-failure routing, and manifest migration.

The observed failure: a session created before per-agent ``capabilities``
existed was resumed; budget and engineering failures were not recorded, AGY
was reassigned straight after EXECUTION_BUDGET_EXCEEDED under a REROUTE that
named another agent, and the next capability write raised ``KeyError:
'capabilities'``.
"""

import json

import pytest

from howlplane.control_plane import orchestration as module
from howlplane.control_plane.agent_execution import (
    TIMEOUT_SOURCE_HARNESS, TIMEOUT_SOURCE_KEY, TOOL_PERMISSION_DENIED, TOOL_PERMISSION_KEY,
)
from tests.test_orchestration import arguments, repository, result


pytestmark = pytest.mark.contract


def budget_exceeded(agent, role):
    outcome = result(agent, role, False, "")
    outcome.timed_out = True
    outcome.metadata = {TIMEOUT_SOURCE_KEY: TIMEOUT_SOURCE_HARNESS}
    return outcome


def accepted(agent, role):
    outcome = result(agent, role)
    outcome.stdout = {"review": "AUDIT_STATUS: CLEAN", "acceptance": "ACCEPTANCE_STATUS: ACCEPTED"}.get(role, "plan")
    return outcome


def install_all(tmp_path, monkeypatch, models=("m1", "m2")):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setattr(module.shutil, "which", lambda name: "/fake/" + name)
    monkeypatch.setattr(module, "discover_models", lambda agent: list(models))


def persist(doc):
    doc["retain_report"] = True
    doc["lease"]["pid"] = 999999
    doc["lease"]["renewed_at"] = 0
    root = module.state_root()
    with module.locked(root):
        path = module.path_for(root, doc["id"])
        module.secure_write(path, doc)
    return path


def downgrade_to_v1(doc):
    """Reshape a current manifest into the pre-capability (v1) layout seen on disk."""
    for key in ("schema_version", "requested_orchestrator", "selected_orchestrator", "capability_notices"):
        doc.pop(key, None)
    doc["agents"] = {agent: {key: state[key] for key in ("installed", "models", "state")} for agent, state in doc["agents"].items()}
    return doc


def attempt(stage, agent, model, state, failure=None):
    return {"task_id": "t", "stage": stage, "agent": agent, "model": model, "state": state,
            "failure": failure, "started_at": module.now(), "finished_at": module.now()}


def observed_v1_session(repo, **overrides):
    """The resumed session from the incident, as a v1 manifest stopped mid-implementation."""
    doc = module.setup(arguments(repo, orchestrator="codex", policy="PLAN + EXECUTE", verify=["git", "diff", "--check"], **overrides), repo)
    doc["stage"], doc["status"] = "implementation", "IMPLEMENTATION"
    doc["attempts"] = [
        attempt("planning", "claude_code", "UNKNOWN", "REVOKED", "EXECUTION_PERMISSION_REQUIRED"),
        attempt("planning", "codex", "UNKNOWN", "SUCCEEDED"),
        attempt("implementation", "codex", "UNKNOWN", "REVOKED", "NO_REPOSITORY_CHANGE"),
        attempt("implementation", "claude_code", "UNKNOWN", "REVOKED", "EXECUTION_BUDGET_EXCEEDED"),
        attempt("implementation", "cursor", "m1", "REVOKED", "ENGINEERING_FAILURE"),
        attempt("implementation", "cursor", "m2", "REVOKED", "ENGINEERING_FAILURE"),
        attempt("implementation", "agy", "m1", "REVOKED", "EXECUTION_BUDGET_EXCEEDED"),
        attempt("implementation", "agy", "m2", "ASSIGNED"),
    ]
    doc["reroutes"] = [{"from": f"{a['agent']}:{a['model']}", "stage": a["stage"], "reason": a["failure"]}
                       for a in doc["attempts"] if a["failure"]]
    return downgrade_to_v1(doc)


def events(stderr, label):
    return [line for line in stderr.splitlines() if f"] {label}" in line]


def assert_reroutes_match_assignments(stderr):
    lines = stderr.splitlines()
    for index, line in enumerate(lines):
        if "] REROUTE" in line and "→" in line:
            target = line.split("→")[-1].split()[0]
            following = next(later for later in lines[index + 1:] if "] ASSIGN" in later)
            assert following.split("ASSIGN")[-1].split()[0] == target, (line, following)


# Schema and normalization


def test_new_session_has_normalized_capability_structure(tmp_path, monkeypatch):
    repo = repository(tmp_path)
    install_all(tmp_path, monkeypatch)
    doc = module.setup(arguments(repo), repo)
    assert doc["schema_version"] == module.SCHEMA_VERSION
    for agent in module.AGENTS:
        state = doc["agents"][agent]
        assert state["capabilities"]["unattended_execution"] is None
        assert state["capacity"] == {}
    assert module.normalize_session(doc) == []


def test_manifest_missing_capabilities_normalizes_to_unknown_not_available(tmp_path, monkeypatch):
    repo = repository(tmp_path)
    install_all(tmp_path, monkeypatch)
    doc = downgrade_to_v1(module.setup(arguments(repo), repo))
    del doc["agents"]["devin_cli"]
    doc["agents"]["cursor"]["capabilities"] = ["not", "a", "mapping"]

    notes = module.normalize_session(doc)

    assert notes == [f"Session manifest normalized from schema v1 → v{module.SCHEMA_VERSION}"]
    assert doc["schema_version"] == module.SCHEMA_VERSION
    for agent in module.AGENTS:
        assert doc["agents"][agent]["capabilities"]["unattended_execution"] is None
        assert doc["agents"][agent]["capacity"] == {}
    # An agent the old manifest never recorded gains no positive availability.
    assert doc["agents"]["devin_cli"]["state"] == "UNAVAILABLE"
    assert all(agent != "devin_cli" for agent, _ in module.candidates(doc, "planning"))


def test_capability_access_on_unnormalized_record_never_raises_key_error(tmp_path, monkeypatch):
    repo = repository(tmp_path)
    install_all(tmp_path, monkeypatch)
    doc = downgrade_to_v1(module.setup(arguments(repo, orchestrator="AUTO"), repo))

    assert module.capability_skip_reason(doc, "agy", "implementation") is None
    module.record_capability_success(doc, "codex")
    module.record_capability_failure(doc, "claude_code", "EXECUTION_PERMISSION_REQUIRED")
    module.record_failure(doc, "agy", "implementation", "m1", "ENGINEERING_FAILURE")
    assert doc["agents"]["codex"]["capabilities"]["unattended_execution"] is True
    assert doc["agents"]["claude_code"]["capabilities"]["unattended_execution"] is False
    assert doc["agents"]["agy"]["capacity"]["implementation"]["state"] == "FAILED"


@pytest.mark.parametrize("corrupt", [
    lambda doc: doc["agents"].__setitem__("agy", "broken"),
    lambda doc: doc["agents"]["agy"].__setitem__("state", "MAYBE"),
    lambda doc: doc.pop("attempts"),
    lambda doc: doc["attempts"].append({"stage": "implementation"}),
    lambda doc: doc.__setitem__("schema_version", 99),
])
def test_unrecoverable_manifest_returns_structured_session_state_invalid(tmp_path, monkeypatch, capsys, corrupt):
    repo = repository(tmp_path)
    install_all(tmp_path, monkeypatch)
    doc = module.setup(arguments(repo), repo)
    corrupt(doc)
    path = persist(doc)
    before = path.read_bytes()
    monkeypatch.setattr(module, "execute_assignment", lambda *args: pytest.fail("invalid state must not dispatch"))

    assert module.command(arguments(repo, input="resume", orchestrator=None)) == 1

    output = capsys.readouterr().out
    assert "Status: SESSION_STATE_INVALID" in output
    assert "Reason: " in output and "KeyError" not in output
    assert path.read_bytes() == before


# Hard-failure routing


@pytest.mark.parametrize("agent", module.AGENTS)
def test_execution_budget_exceeded_times_out_the_attempt_and_falls_back_to_another_worker(tmp_path, monkeypatch, capsys, agent):
    """A deadline stop is attempt evidence: another worker takes over and capacity is untouched."""
    repo = repository(tmp_path)
    install_all(tmp_path, monkeypatch)
    calls = []

    def execute(document, role, name, model, cwd):
        calls.append((name, model))
        return budget_exceeded(name, role) if name == agent else accepted(name, role)

    monkeypatch.setattr(module, "execute_assignment", execute)
    assert module.command(arguments(repo, orchestrator=agent)) == 0

    assert calls[0] == (agent, "m1")
    assert [name for name, _ in calls].count(agent) == 1
    doc = module.active_sessions(module.state_root(), repo, include_terminal=True)[0]
    assert doc["agents"][agent]["capacity"] == {}
    assert doc["model_states"] == {}
    timed_out = doc["attempts"][0]
    assert (timed_out["state"], timed_out["failure"], timed_out["timeout_source"]) == (
        "TIMED_OUT", "EXECUTION_BUDGET_EXCEEDED", "harness")
    assert [(item["stage"], item["agent"], item["model"], item["execution_budget_seconds"])
            for item in doc["timed_out_assignments"]] == [("planning", agent, "m1", 300)]
    stderr = capsys.readouterr().err
    assert f"{module.AGENT_NAMES[agent]} planning stopped at the 300s execution budget (attempt only; capacity unchanged)" in stderr
    assert "capacity marked exhausted" not in stderr
    assert_reroutes_match_assignments(stderr)


def test_candidates_are_recomputed_after_hard_failure_including_configured_fallbacks(tmp_path, monkeypatch):
    repo = repository(tmp_path)
    install_all(tmp_path, monkeypatch)
    doc = module.setup(arguments(repo, orchestrator="AUTO", fallbacks="implementation:agy:m1,implementation:codex:m1"), repo)
    assert ("agy", "m1") in module.candidates(doc, "implementation")

    module.record_failure(doc, "agy", "implementation", "m1", "ENGINEERING_FAILURE")

    options = module.candidates(doc, "implementation")
    assert all(agent != "agy" for agent, _ in options)
    assert options[0] == ("codex", "m1")
    # Capacity is role-scoped: AGY stays eligible for its other roles. It never reviews, because
    # its CLI does not enforce read-only operation (DOG-037), not because of this failure.
    assert any(agent == "agy" for agent, _ in module.candidates(doc, "remediation"))
    assert module.capability_skip_reason(doc, "agy", "review") == "its CLI does not enforce read-only operation"


def test_session_limit_exhausts_role_and_model(tmp_path, monkeypatch):
    repo = repository(tmp_path)
    install_all(tmp_path, monkeypatch)
    doc = module.setup(arguments(repo, orchestrator="AUTO"), repo)
    module.record_failure(doc, "claude_code", "implementation", "m1", "SESSION_LIMIT")
    assert doc["model_states"]["claude_code:m1"] == "EXHAUSTED"
    assert doc["agents"]["claude_code"]["capacity"]["implementation"]["state"] == "EXHAUSTED"
    assert module.capability_skip_reason(doc, "claude_code", "implementation") == "session limit reached"


def test_transient_failure_keeps_bounded_retry(tmp_path, monkeypatch):
    repo = repository(tmp_path)
    install_all(tmp_path, monkeypatch, models=("m1",))
    calls = []

    def execute(document, role, agent, model, cwd):
        calls.append((agent, model))
        if agent == "agy":
            return result(agent, role, False, "connection refused")
        return accepted(agent, role)

    monkeypatch.setattr(module, "execute_assignment", execute)
    assert module.command(arguments(repo, orchestrator="agy")) == 0
    assert calls.count(("agy", "m1")) == 2
    assert calls[2][0] != "agy"


# The observed incident


def test_observed_sequence_resumes_old_manifest_without_retrying_exhausted_workers(tmp_path, monkeypatch, capsys):
    repo = repository(tmp_path)
    install_all(tmp_path, monkeypatch)
    # Claude is reserved: since DOG-004 its planning denial no longer bars it from implementation,
    # and this test is about not retrying the workers that already stopped.
    doc = observed_v1_session(repo, claude_code="RESERVED")
    goal, prior_attempts, prior_reroutes = doc["goal"], list(doc["attempts"]), list(doc["reroutes"])
    persist(doc)
    calls = []

    def execute(document, role, agent, model, cwd):
        calls.append((role, agent))
        if role == "implementation":
            assert agent == "devin_cli", f"{agent} was already excluded from implementation"
            (cwd / "README").write_text("changed\n")
        return accepted(agent, role)

    monkeypatch.setattr(module, "execute_assignment", execute)
    assert module.command(arguments(repo, input="resume", orchestrator=None)) == 0

    assert calls == [("implementation", "devin_cli"), ("acceptance", "codex")]
    captured = capsys.readouterr()
    assert "capabilities" not in captured.out + captured.err
    assert "MIGRATE" in captured.err and f"schema v1 → v{module.SCHEMA_VERSION}" in captured.err
    resumed = module.active_sessions(module.state_root(), repo, include_terminal=True)[0]
    assert resumed["status"] == "COMPLETE"
    assert resumed["goal"] == goal
    assert resumed["attempts"][:len(prior_attempts) - 1] == prior_attempts[:-1]
    assert resumed["attempts"][len(prior_attempts) - 1]["failure"] == "INTERRUPTED_OR_STALE_LEASE"
    assert resumed["reroutes"][:len(prior_reroutes)] == prior_reroutes
    agents = resumed["agents"]
    # The old budget stops replay as attempt evidence, never as role capacity.
    assert "implementation" not in agents["agy"]["capacity"]
    assert "implementation" not in agents["claude_code"]["capacity"]
    assert {(item["agent"], item["model"]) for item in resumed["timed_out_assignments"]} == {
        ("claude_code", "UNKNOWN"), ("agy", "m1")}
    assert agents["cursor"]["capacity"]["implementation"]["reason"] == "ENGINEERING_FAILURE"
    assert agents["codex"]["capacity"]["implementation"]["reason"] == "NO_REPOSITORY_CHANGE"
    # Replayed history carries negatives only; Codex's recorded planning success
    # is not promoted to confirmed unattended capability by the migration.
    assert resumed["migrations"][0]["from"] == 1
    # A read-only planning denial proves nothing about unattended mutation (DOG-004).
    assert agents["claude_code"]["capabilities"]["unattended_execution"] is None


def test_observed_sequence_live_run_reroutes_truthfully_and_never_repeats_agy(tmp_path, monkeypatch, capsys):
    repo = repository(tmp_path)
    install_all(tmp_path, monkeypatch)
    calls = []

    def execute(document, role, agent, model, cwd):
        calls.append((role, agent, model))
        if role != "implementation":
            return accepted(agent, role)
        if agent == "codex":
            return result(agent, role)
        if agent in {"claude_code", "agy"}:
            return budget_exceeded(agent, role)
        if agent == "cursor":
            return result(agent, role, False, "engine failure token=supersecret")
        (cwd / "README").write_text("changed\n")
        return result(agent, role)

    monkeypatch.setattr(module, "execute_assignment", execute)
    assert module.command(arguments(repo, orchestrator="codex", policy="PLAN + EXECUTE", verify=["git", "diff", "--check"])) == 0

    implementation = [(agent, model) for role, agent, model in calls if role == "implementation"]
    assert implementation == [("codex", "m1"), ("claude_code", "m1"), ("cursor", "m1"), ("agy", "m1"), ("devin_cli", "m1")]
    stderr = capsys.readouterr().err
    assert_reroutes_match_assignments(stderr)
    assert "] REROUTE     " in stderr and "AGY → Devin (EXECUTION_BUDGET_EXCEEDED)" in stderr
    assert "AGY implementation stopped at the 600s execution budget (attempt only; capacity unchanged)" in stderr
    assert "capacity marked exhausted" not in stderr
    assert "supersecret" not in stderr
    retained = module.state_root().glob("*.json")
    assert all("supersecret" not in path.read_text() for path in retained)


def test_all_workers_exhausted_hands_off_with_exclusions_instead_of_cycling(tmp_path, monkeypatch, capsys):
    repo = repository(tmp_path)
    # One advertised model each, so the timed-out AGY assignment has no untried variant.
    install_all(tmp_path, monkeypatch, models=("m1",))
    persist(observed_v1_session(repo, devin_cli="RESERVED", claude_code="RESERVED"))
    monkeypatch.setattr(module, "execute_assignment", lambda *args: pytest.fail("no eligible worker may be dispatched"))

    assert module.command(arguments(repo, input="resume", orchestrator=None)) == 2

    captured = capsys.readouterr()
    assert "Status: HANDOFF REQUIRED" in captured.out
    assert "Excluded implementation workers" in captured.out
    excluded = "\n".join(events(captured.err, "EXCLUDED"))
    assert "AGY: timed out at the 300s execution budget; a retry needs a changed budget, model, or scope" in excluded
    assert "Claude: reserved" in excluded
    assert "Cursor: failed earlier this session (ENGINEERING_FAILURE)" in excluded
    assert "Codex: failed earlier this session (NO_REPOSITORY_CHANGE)" in excluded
    assert "Devin: reserved" in excluded
    assert "No eligible implementation workers remain" in captured.err
    assert "--execution-budget implementation=<seconds>" in captured.err
    assert "Timeout guidance:" in captured.out
    assert not events(captured.err, "ASSIGN")
    doc = module.active_sessions(module.state_root(), repo, include_terminal=True)[0]
    assert doc["agents"]["devin_cli"]["state"] == "RESERVED"


def test_hard_failure_evidence_survives_resume_of_current_schema(tmp_path, monkeypatch):
    repo = repository(tmp_path)
    install_all(tmp_path, monkeypatch)
    doc = module.setup(arguments(repo, orchestrator="agy", policy="PLAN ONLY"), repo)
    module.record_failure(doc, "agy", "planning", "m1", "ENGINEERING_FAILURE")
    doc["attempts"].append(attempt("planning", "agy", "m1", "REVOKED", "ENGINEERING_FAILURE"))
    path = persist(doc)
    assert json.loads(path.read_text())["agents"]["agy"]["capacity"]["planning"]["state"] == "FAILED"
    calls = []
    monkeypatch.setattr(module, "execute_assignment",
                        lambda document, role, agent, model, cwd: calls.append(agent) or accepted(agent, role))

    assert module.command(arguments(repo, input="resume", orchestrator=None, policy="PLAN ONLY")) == 0
    assert calls and "agy" not in calls


def test_redacting_a_secret_bearing_failure_keeps_the_manifest_valid(tmp_path, monkeypatch):
    """Redacting serialized JSON must not swallow the closing quote of an already-redacted value."""
    repo = repository(tmp_path)
    install_all(tmp_path, monkeypatch)
    doc = module.setup(arguments(repo), repo)
    doc["attempts"].append(dict(attempt("planning", "codex", "m1", "REVOKED", "ENGINEERING_FAILURE"),
                                error=module.redact("engine failure token=supersecret"), next="kept"))
    path = persist(doc)
    module.save(path, doc, doc["lease"]["token"])
    stored = json.loads(path.read_text())
    assert stored["attempts"][-1]["error"] == "engine failure token=[REDACTED]"
    assert stored["attempts"][-1]["next"] == "kept"


def test_explicit_override_warning_is_announced_once_per_session(tmp_path, monkeypatch, capsys):
    repo = repository(tmp_path)
    install_all(tmp_path, monkeypatch, models=())
    doc = module.setup(arguments(repo, orchestrator="claude_code", policy="PLAN + EXECUTE + INDEPENDENT AUDIT"), repo)
    module.record_capability_failure(doc, "claude_code", "EXECUTION_PERMISSION_REQUIRED")
    persist(doc)

    def execute(document, role, agent, model, cwd):
        if role == "planning" and agent == "claude_code":
            return result(agent, role, False, "execution permission required")
        if role == "implementation":
            (cwd / "README").write_text("changed\n")
        return accepted(agent, role)

    monkeypatch.setattr(module, "execute_assignment", execute)
    assert module.command(arguments(repo, input="resume", orchestrator=None, verify=["git", "diff", "--check"])) == 0
    stderr = capsys.readouterr().err
    # Claude stays overridden through planning and implementation, then audits.
    assert "] ASSIGN      Claude assigned task" in stderr.split("] AUDIT")[-1]
    assert len(events(stderr, "WARNING")) == 1


# DOG-004: permission denials are evidence only for the role that proves them


@pytest.mark.parametrize("role, interactive_only", [("planning", False), ("review", False), ("implementation", True)])
def test_permission_denial_marks_unattended_capability_only_for_mutating_roles(role, interactive_only):
    doc = {"agents": {"claude_code": {"state": "AVAILABLE", "capabilities": {"unattended_execution": None}, "capacity": {}}},
           "model_states": {}, "timed_out_assignments": []}
    module.record_failure(doc, "claude_code", role, "UNKNOWN", "EXECUTION_PERMISSION_REQUIRED")
    unattended = doc["agents"]["claude_code"]["capabilities"]["unattended_execution"]
    assert (unattended is False) is interactive_only


# DOG-018: a denial of an ungranted command after real edits is HowlPlane's grant gap, not the agent's


def denied_after_edit(name, role, repo, commands=("python3 -m unittest",), tools=("Bash",)):
    (repo / "app.py").write_text("print('hi')\n")
    outcome = result(name, role, False, "Required tool permissions were unavailable")
    outcome.metadata = {TOOL_PERMISSION_KEY: TOOL_PERMISSION_DENIED, "denied_tools": list(tools),
                        "denied_commands": list(commands)}
    return outcome


@pytest.mark.parametrize("stage, tools, commands, unnamed, expected", [
    ("implementation", ["Bash"], ["python3 -m unittest"], 0, ["python3 -m unittest"]),
    ("remediation", ["Bash"], ["python3 -m pytest -q"], 0, ["python3 -m pytest -q"]),
    ("implementation", ["Bash", "Edit"], ["python3 -m unittest"], 0, []),  # an edit tool was refused
    ("implementation", ["Write"], ["app.py"], 0, []),
    ("implementation", ["Bash"], [], 1, []),  # unnamed denial stays a capability failure
    ("implementation", ["Bash"], ["python3 -m pytest -q"], 1, []),  # mixed named and unnamed denials
    ("review", ["Bash"], ["python3 -m unittest"], 0, []),
])
def test_permission_grant_gap_is_only_ungranted_bash_in_a_mutating_role(stage, tools, commands, unnamed, expected):
    """DOG-018, revised by DOG-040: edits are no longer required; edit-tool refusals still count."""
    outcome = result("claude_code", stage, False)
    outcome.metadata = {"denied_tools": tools, "denied_commands": commands, "unnamed_denials": unnamed}
    assert module.permission_grant_gap(outcome, stage) == expected


def test_grant_gap_excludes_the_role_for_the_session_without_marking_interactive_only():
    doc = {"agents": {"claude_code": {"state": "AVAILABLE", "capabilities": {"unattended_execution": None}, "capacity": {}}},
           "model_states": {}, "timed_out_assignments": []}
    exclusion = module.record_failure(doc, "claude_code", "implementation", "UNKNOWN", "EXECUTION_PERMISSION_REQUIRED",
                                      grant_gap=True)
    assert doc["agents"]["claude_code"]["capabilities"]["unattended_execution"] is None
    assert exclusion["state"] == "FAILED"
    assert doc["agents"]["claude_code"]["capacity"]["implementation"]["reason"] == "EXECUTION_PERMISSION_REQUIRED"


def run_with_claude_implementer(tmp_path, monkeypatch, claude_attempt):
    """Run a session whose Claude implementation returns `claude_attempt`; others succeed.

    Returns the (role, agent) calls, the session document, and the readiness outcomes recorded.
    """
    repo = repository(tmp_path)
    install_all(tmp_path, monkeypatch, models=("m1",))
    calls, outcomes = [], []

    def execute(document, role, name, model, cwd):
        calls.append((role, name))
        if role == "implementation" and name == "claude_code":
            return claude_attempt(name, role, repo)
        if role == "implementation":
            (repo / "app.py").write_text("print('done')\n")
        return accepted(name, role)

    record = module.agent_readiness.record_session_outcome
    monkeypatch.setattr(module.agent_readiness, "record_session_outcome",
                        lambda agent, model, failure, **kw: (outcomes.append((agent, failure)),
                                                             record(agent, model, failure, **kw)))
    monkeypatch.setattr(module, "execute_assignment", execute)
    assert module.command(arguments(repo, orchestrator="claude_code", policy="PLAN + EXECUTE",
                                    verify=["git", "diff", "--check"])) == 0
    doc = module.active_sessions(module.state_root(), repo, include_terminal=True)[0]
    return calls, doc, outcomes


def test_greenfield_test_run_denial_reroutes_and_keeps_claude_ready_across_sessions(tmp_path, monkeypatch, capsys):
    calls, doc, outcomes = run_with_claude_implementer(tmp_path, monkeypatch, denied_after_edit)

    assert ("claude_code", "EXECUTION_PERMISSION_REQUIRED") not in outcomes
    implementers = [name for role, name in calls if role == "implementation"]
    assert implementers[0] == "claude_code" and implementers[1] != "claude_code"
    denied = next(item for item in doc["attempts"] if item["agent"] == "claude_code" and item["stage"] == "implementation")
    assert denied["denied_commands"] == ["python3 -m unittest"]
    stderr = capsys.readouterr().err
    assert "Claude refused (not granted): python3 -m unittest" in stderr
    assert "marked interactive-only" not in stderr
    assert_reroutes_match_assignments(stderr)


def test_edit_tool_denial_still_marks_interactive_only(tmp_path, monkeypatch, capsys):
    def edit_denied(name, role, repo):
        outcome = result(name, role, False, "requires approval")
        outcome.metadata = {TOOL_PERMISSION_KEY: TOOL_PERMISSION_DENIED, "denied_tools": ["Edit"],
                            "denied_commands": []}
        return outcome

    _, _, outcomes = run_with_claude_implementer(tmp_path, monkeypatch, edit_denied)
    assert ("claude_code", "EXECUTION_PERMISSION_REQUIRED") in outcomes
    assert "marked interactive-only for this session" in capsys.readouterr().err


@pytest.mark.parametrize("plan, expected", [
    ("Plan...\nVERIFY_COMMAND: python3 -m unittest discover -s tests\n", ["python3", "-m", "unittest", "discover", "-s", "tests"]),
    ("VERIFY_COMMAND: `go test ./...`", ["go", "test", "./..."]),
    ("VERIFY_COMMAND: pytest\nrevised\nVERIFY_COMMAND: python3 -m pytest -q", ["python3", "-m", "pytest", "-q"]),
    ("VERIFY_COMMAND: NONE", None),
    ("no command line here", None),
    ("VERIFY_COMMAND: python3 -m unittest 2>&1 | tail", None),
    ("VERIFY_COMMAND: rm -rf build", None),
    ("VERIFY_COMMAND: python3 -c 'unterminated", None),
])
def test_planned_verify_command_is_parsed_and_held_to_the_deny_floor(plan, expected):
    assert module.planned_verify_command(plan) == expected


@pytest.mark.parametrize("planned", ["python3 -m unittest discover -s tests",
                                     # run-020: `-t .` + the sentence's full stop was run as `-t ..` (DOG-020)
                                     "python3 -m unittest discover -s tests -t ."])
def test_plan_test_command_reaches_claude_implementer_as_grant_and_instruction(tmp_path, monkeypatch, planned):
    repo = repository(tmp_path)
    install_all(tmp_path, monkeypatch, models=("m1",))
    seen = {}
    real_execute = module.execute_assignment

    class Backend:
        def execute(self, task, cwd, role, prompt_override, **kwargs):
            seen[role] = (task.metadata.get("verification_commands"), prompt_override)
            if role == "implementation":
                (repo / "tests").mkdir(exist_ok=True)
                (repo / "tests" / "__init__.py").write_text("")
                (repo / "tests" / "test_app.py").write_text("import unittest\n\n\nclass T(unittest.TestCase):\n"
                                                           "    def test_ok(self):\n        pass\n")
            return accepted("claude_code", role) if role != "planning" else result_with(
                "Plan.\nVERIFY_COMMAND: " + planned)

    def result_with(stdout):
        outcome = result("claude_code", "planning")
        outcome.stdout = stdout
        return outcome

    monkeypatch.setattr(module.AgentBackendRegistry, "get_backend", lambda agent: Backend())
    monkeypatch.setattr(module, "execute_assignment", real_execute)
    assert module.command(arguments(repo, orchestrator="claude_code", policy="PLAN + EXECUTE")) == 0

    planning_grant, planning_prompt = seen["planning"]
    assert planning_grant is None and "VERIFY_COMMAND:" in planning_prompt
    grant, prompt = seen["implementation"]
    assert grant == [planned.split()]
    assert f"test command is `{planned}`." in prompt
    assert "only with the Edit and Write tools" in prompt and "one command per call" in prompt
    doc = module.active_sessions(module.state_root(), repo, include_terminal=True)[0]
    assert doc["planned_verify_command"] == planned.split()
    assert doc["verify_source"] == "named by the plan (VERIFY_COMMAND)"
    assert doc["plan_excerpt"].endswith("VERIFY_COMMAND: " + planned)  # kept for later roles (DOG-025)


# DOG-023: with no orchestrator chosen, AUTO prefers Codex to implement; explicit choices and ECONOMY are unchanged


@pytest.mark.parametrize("requested, strategy, role, first", [
    ("AUTO", "BALANCED", "implementation", "codex"),
    ("AUTO", "QUALITY", "implementation", "codex"),
    ("AUTO", "BALANCED", "planning", "claude_code"),
    ("AUTO", "ECONOMY", "implementation", "cursor"),
    ("claude_code", "BALANCED", "implementation", "claude_code"),
])
def test_auto_prefers_codex_for_implementation_only_when_no_orchestrator_was_chosen(
        tmp_path, monkeypatch, requested, strategy, role, first):
    repo = repository(tmp_path)
    install_all(tmp_path, monkeypatch, models=("m1",))
    doc = module.setup(arguments(repo, orchestrator=requested, strategy=strategy), repo)
    if requested == "AUTO":
        doc["orchestrator"] = doc["selected_orchestrator"] = "claude_code"  # Claude planned, so it leads
    assert module.candidates(doc, role)[0][0] == first


def test_preferred_implementer_falls_back_when_unavailable(tmp_path, monkeypatch):
    repo = repository(tmp_path)
    install_all(tmp_path, monkeypatch, models=("m1",))
    doc = module.setup(arguments(repo, orchestrator="AUTO"), repo)
    doc["orchestrator"] = "claude_code"
    module.record_failure(doc, "codex", "implementation", "m1", "ENGINEERING_FAILURE")
    assert module.candidates(doc, "implementation")[0][0] == "claude_code"


def test_refused_test_command_without_edits_keeps_claude_ready_across_sessions(tmp_path, monkeypatch, capsys):
    """DOG-040: a validation run refused only `python3 -m pytest` and Claude was marked interactive-only everywhere."""
    install_all(tmp_path, monkeypatch, models=("m1",))
    module.agent_readiness.record_session_outcome("claude_code", "UNKNOWN", None)  # earlier proven unattended run

    def denied_without_edit(name, role, repo):
        outcome = result(name, role, False, "Required tool permissions were unavailable")
        outcome.metadata = {TOOL_PERMISSION_KEY: TOOL_PERMISSION_DENIED, "denied_tools": ["Bash"],
                            "denied_commands": ["python3 -m pytest tests/test_x.py"]}
        return outcome

    calls, doc, outcomes = run_with_claude_implementer(tmp_path, monkeypatch, denied_without_edit)
    assert ("claude_code", "EXECUTION_PERMISSION_REQUIRED") not in outcomes
    assert doc["agents"]["claude_code"]["capacity"]["implementation"]["reason"] == "EXECUTION_PERMISSION_REQUIRED"
    stderr = capsys.readouterr().err
    assert "Claude refused (not granted): python3 -m pytest tests/test_x.py" in stderr
    assert "marked interactive-only" not in stderr
    assert module.agent_readiness.load_cache()["claude_code"]["unattended"]["value"] is True


_VERIFY = ["python3", "-m", "pytest", "tests/test_x.py", "-q"]
_VERIFY_SCOPE_PHRASES = (
    "`python3 -m pytest tests/test_x.py -q`.",
    "run only that command",
    "only the tests directly affected by your change",
    "do not run the full test suite",
    "Do not start long-running background jobs",
    "HowlPlane runs the verification command itself after you finish",
    "without pipes or redirections",
)


def _implementation_prompt(tmp_path, monkeypatch, *, verify=None, planned=None, goal=None, rework=None, attempts=None):
    """Return the one prompt an implementation assignment sends for the given session state."""
    repo = repository(tmp_path)
    install_all(tmp_path, monkeypatch, models=("m1",))
    args = arguments(repo, input=goal) if goal else arguments(repo)
    doc = module.setup(args, repo)
    doc["verify_command"], doc["planned_verify_command"] = verify, planned
    if rework:
        doc["rework"] = rework
    if attempts:
        doc["attempts"].extend(attempts)
    seen = []

    class Backend:
        def execute(self, task, cwd, role, prompt_override, **kwargs):
            seen.append(prompt_override)
            return accepted("codex", role)

    monkeypatch.setattr(module.AgentBackendRegistry, "get_backend", lambda agent: Backend())
    module.execute_assignment(doc, "implementation", "codex", "UNKNOWN", repo)
    assert len(seen) == 1
    return seen[0]


def test_implementation_instructions_scope_test_runs_to_the_verify_command(tmp_path, monkeypatch):
    prompt = _implementation_prompt(tmp_path, monkeypatch, planned=_VERIFY)
    assert "run relevant local tests" not in prompt
    for phrase in _VERIFY_SCOPE_PHRASES:
        assert phrase in prompt


def test_implementation_instructions_without_a_verify_command_still_limit_tests(tmp_path, monkeypatch):
    prompt = _implementation_prompt(tmp_path, monkeypatch)
    assert "run relevant local tests" not in prompt
    assert "Run only the tests directly affected by your change" in prompt
    assert "do not run the full test suite" in prompt
    assert "Do not start long-running background jobs" in prompt
    assert "HowlPlane runs the verification command itself" not in prompt
    assert "test command is" not in prompt


def test_rework_instructions_keep_the_verify_scope(tmp_path, monkeypatch):
    prompt = _implementation_prompt(tmp_path, monkeypatch, planned=_VERIFY,
                                    rework={"source": "verification", "round": 1, "findings": "x"})
    assert "keeping to the test scope above" in prompt
    assert "Treat each valid finding as an example of a defect class" in prompt
    for phrase in _VERIFY_SCOPE_PHRASES:
        assert phrase in prompt


def test_existing_wip_instructions_keep_the_test_scope(tmp_path, monkeypatch):
    prompt = _implementation_prompt(tmp_path, monkeypatch, verify=_VERIFY, goal="Validate existing WIP changes")
    assert "verify them against the tests in the scope above" in prompt
    assert "verify them against local tests" not in prompt
    assert _VERIFY_SCOPE_PHRASES[0] in prompt


def test_timed_out_partial_changes_note_keeps_the_test_scope(tmp_path, monkeypatch):
    timed_out = dict(attempt("implementation", "claude_code", "m1", "TIMED_OUT", "EXECUTION_BUDGET_EXCEEDED"),
                     partial_changes=True)
    prompt = _implementation_prompt(tmp_path, monkeypatch, planned=_VERIFY, attempts=[timed_out])
    assert "reached its execution budget" in prompt
    assert "inspect and continue them rather than starting over." in prompt
    assert "likely ran out of time" in prompt
    assert "keep to the test scope above" in prompt
    for phrase in _VERIFY_SCOPE_PHRASES:
        assert phrase in prompt
