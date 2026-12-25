"""Repeatable --verify covers multiple CI layers in order."""

import subprocess
import sys

import pytest

from howlplane.control_plane.cli import build_parser
from tests.test_orchestration import arguments
from tests.test_orchestration_capability_recovery import (
    accepted, install_all, module, persist, repository,
)
from tests.test_orchestration_handoff_recovery import only
from tests.test_orchestration_verification_rework import parsed_verify


pytestmark = pytest.mark.contract


def _marker_cmd(marker, tag, code=0):
    script = f"open({str(marker)!r}, 'a').write('{tag}\\n'); raise SystemExit({code})"
    return [sys.executable, "-c", script]


def test_repeated_verify_parses_and_setup_stores_first_and_all(tmp_path, monkeypatch):
    repo = repository(tmp_path)
    install_all(tmp_path, monkeypatch, models=("m1",))
    raw = parsed_verify("--verify", "python3 -m pytest -q", "--verify", "go test ./...")
    assert raw == [["python3 -m pytest -q"], ["go test ./..."]]

    doc = module.setup(arguments(repo, verify=raw), repo)
    assert doc["verify_command"] == ["python3", "-m", "pytest", "-q"]
    assert doc["verify_commands"] == [["python3", "-m", "pytest", "-q"], ["go", "test", "./..."]]
    assert module.verify_commands(doc) == doc["verify_commands"]
    assert module.verification_commands(parsed_verify("--verify", "bash -c 'a && b'")) == [
        ["bash", "-c", "a && b"],
    ]
    with pytest.raises(module.OperatorFailure, match="No closing quotation"):
        module.verification_commands([["pytest"], ["python3 -m 'unclosed"]])


def test_resume_stores_repeated_verify_commands(tmp_path, monkeypatch):
    repo = repository(tmp_path)
    install_all(tmp_path, monkeypatch, models=("m1",))
    doc = module.setup(arguments(repo, orchestrator="codex", policy="PLAN + EXECUTE"), repo)
    doc["verify_command"], doc["verify_source"] = ["make", "test-fast"], "derived from the project's discovered test command"
    doc["ci_coverage_gaps"] = ["stale gap"]
    persist(doc)
    _commit_workflow(repo, "make test-fast")
    captured = []
    monkeypatch.setattr(module, "run", lambda doc, path, cwd, progress: captured.append(doc) or 0)

    args = build_parser().parse_args([
        "orchestrate", "resume", "--repo", str(repo),
        "--verify=python3 -m pytest -q", "--verify=bash scripts/slopslint.sh",
    ])
    assert module.command(args) == 0
    assert captured[0]["verify_command"] == ["python3", "-m", "pytest", "-q"]
    assert captured[0]["verify_commands"] == [
        ["python3", "-m", "pytest", "-q"], ["bash", "scripts/slopslint.sh"],
    ]
    assert "verify_source" not in captured[0]  # explicit commands must not keep the derived label
    assert captured[0]["ci_coverage_gaps"] == ["make test-fast"]  # refreshed for the new commands, not stale


@pytest.mark.parametrize("codes, expected_log, expected_count, expected_exit", [
    ((0, 0), ["first", "second"], 2, 0),
    ((1, 0), ["first"], 1, 1),
    ((0, 2), ["first", "second"], 2, 2),
])
def test_run_verification_runs_in_order_and_stops_on_first_failure(
        tmp_path, codes, expected_log, expected_count, expected_exit):
    marker = tmp_path / "order.log"
    cmds = [_marker_cmd(marker, "first", codes[0]), _marker_cmd(marker, "second", codes[1])]
    doc = {"id": "sess-multi", "verify_command": cmds[0], "verify_commands": cmds, "tests": []}

    last = module.run_verification(doc, tmp_path)
    assert marker.read_text().splitlines() == expected_log
    assert len(doc["tests"]) == expected_count
    assert last is doc["tests"][-1]
    assert last["exit_code"] == expected_exit
    assert last["command"] == cmds[expected_count - 1]


def test_old_session_with_only_verify_command_still_verifies(tmp_path):
    marker = tmp_path / "legacy.log"
    cmd = _marker_cmd(marker, "legacy", 0)
    doc = {"id": "sess-legacy", "verify_command": cmd}

    assert module.verify_commands(doc) == [cmd]
    record = module.run_verification(doc, tmp_path)
    assert record["exit_code"] == 0
    assert marker.read_text().splitlines() == ["legacy"]
    assert doc["tests"] == [record]


@pytest.mark.parametrize("role, expected_snippets", [
    ("implementation", (
        "The session's verification commands are `python3 -m pytest -q` ; `bash scripts/slopslint.sh`, run in order; all must pass.",
        "Run only those commands, each exactly as written",
    )),
    ("review", (
        "The session's verification commands are `python3 -m pytest -q` ; `bash scripts/slopslint.sh`, set explicitly by the user",
        "was superseded by that list",
    )),
    ("acceptance", (
        "configured verification commands are `python3 -m pytest -q` and `bash scripts/slopslint.sh`; all must pass.",
        "was superseded by that list",
    )),
])
def test_prompts_and_metadata_name_every_verify_command(tmp_path, monkeypatch, role, expected_snippets):
    repo = repository(tmp_path)
    install_all(tmp_path, monkeypatch, models=("m1",))
    seen = {}

    class Backend:
        def execute(self, task, cwd, role="implementation", prompt_override="", **kwargs):
            seen["prompt"] = prompt_override
            seen["meta"] = task.metadata.get("verification_commands")
            return accepted("codex", role)

    monkeypatch.setattr(module.AgentBackendRegistry, "get_backend", staticmethod(lambda agent: Backend()))
    doc = module.setup(arguments(
        repo, orchestrator="codex",
        verify=[["python3 -m pytest -q"], ["bash scripts/slopslint.sh"]],
        **only("codex"),
    ), repo)
    doc["plan_excerpt"] = "Plan.\nVERIFY_COMMAND: python3 -m pytest -q"
    doc["planned_verify_command"] = ["python3", "-m", "pytest", "-q"]
    doc["tests"] = [
        {"command": ["python3", "-m", "pytest", "-q"], "exit_code": 0, "output": "ok\n"},
        {"command": ["bash", "scripts/slopslint.sh"], "exit_code": 0, "output": "clean\n"},
    ]

    module.execute_assignment(doc, role, "codex", "m1", repo)
    for snippet in expected_snippets:
        assert snippet in seen["prompt"]
    if role == "implementation":
        assert seen["meta"] == [["python3", "-m", "pytest", "-q"], ["bash", "scripts/slopslint.sh"]]
    else:
        assert seen["meta"] is None


def test_progress_report_and_rework_name_multi_verify_commands_without_duplicates(tmp_path, monkeypatch, capsys):
    repo = repository(tmp_path)
    install_all(tmp_path, monkeypatch, models=("m1",))
    script = repo / "layer2.sh"
    script.write_text("#!/bin/sh\ngrep -q LAYER2 README\n")
    script.chmod(0o755)
    # Relative, so progress lines stay under SessionProgress's 160-character cap wherever tmp_path lives.
    second = "./layer2.sh"
    attempts = []

    def execute(doc, role, agent, model, cwd):
        if role == "implementation":
            attempts.append(dict(doc.get("rework") or {}))
            (cwd / "README").write_text("LAYER2\n" if len(attempts) >= 2 else "LAYER1\n")
        return accepted(agent, role)

    monkeypatch.setattr(module, "execute_assignment", execute)
    args = arguments(
        repo, input="Pass two layers", orchestrator="codex", policy="PLAN + EXECUTE",
        verify=[["sh -c 'grep -q LAYER README'"], [second]], **only("codex"),
    )
    assert module.command(args) == 0
    out, err = capsys.readouterr()
    assert "Status: COMPLETE" in out
    assert f"Running configured validation: sh -c 'grep -q LAYER README' ; {second}" in err
    assert f"Configured validation failed: `{second}` exited 1" in err
    assert f"`{second}` on the implemented tree and it exited 1" in attempts[1]["findings"]

    # Report summary joins multiple verify_commands with " ; " when verify_source is present.
    doc = module.active_sessions(module.state_root(), repo, include_terminal=True)[0]
    verify_records = [t for t in doc["tests"] if t["command"] != "git diff --check"]
    first = ["sh", "-c", "grep -q LAYER README"]
    assert [(t["command"], t["exit_code"], t["rework_round"]) for t in verify_records] == [
        (first, 0, 0), ([second], 1, 0), (first, 0, 1), ([second], 0, 1),
    ]
    doc["verify_source"] = "explicit"
    module.report(doc)
    assert f"Verification command: sh -c 'grep -q LAYER README' ; {second} (explicit)" in capsys.readouterr().out


def test_review_evidence_keeps_argv_lists_that_join_to_the_same_text():
    one, two = ["./check", "a b"], ["./check", "a", "b"]
    doc = {"stage": "review", "tests": [{"command": one, "exit_code": 0, "output": "one ran"},
                                        {"command": two, "exit_code": 1, "output": "two ran"}]}
    evidence = module.verification_evidence_for_review(doc)
    assert "one ran" in evidence and "two ran" in evidence


def _commit_workflow(repo, run_script):
    workflow = repo / ".github" / "workflows" / "ci.yml"
    workflow.parent.mkdir(parents=True, exist_ok=True)
    workflow.write_text(f"jobs:\n  test:\n    steps:\n      - run: {run_script}\n")
    subprocess.run(["git", "-C", str(repo), "add", ".github/workflows/ci.yml"], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-qm", "add ci"], check=True)


def test_advisory_ci_coverage_gap_warns_and_completes(tmp_path, monkeypatch, capsys):
    repo = repository(tmp_path)
    install_all(tmp_path, monkeypatch, models=("m1",))
    _commit_workflow(repo, "make test-fast")

    def execute(doc, role, agent, model, cwd):
        if role == "implementation":
            (cwd / "README").write_text("updated\n")
        return accepted(agent, role)

    monkeypatch.setattr(module, "execute_assignment", execute)
    args = arguments(
        repo, input="Update README", orchestrator="codex", policy="PLAN + EXECUTE",
        verify=[["sh -c 'test -f README'"]], **only("codex"),
    )
    assert module.command(args) == 0
    out, err = capsys.readouterr()
    assert "Status: COMPLETE" in out
    assert "CI checks not covered by verification: make test-fast" in out
    verify_lines = [line for line in err.splitlines() if "VERIFY" in line and "make test-fast" in line]
    assert len(verify_lines) == 1
    doc = module.active_sessions(module.state_root(), repo, include_terminal=True)[0]
    assert doc["status"] == "COMPLETE"  # advisory only: never "COMPLETE WITH WARNINGS" or blocked
    assert doc["ci_coverage_gaps"] == ["make test-fast"]
    assert not doc.get("rework_rounds")


def test_advisory_ci_coverage_warning_suppressed_across_rework(tmp_path, monkeypatch, capsys):
    repo = repository(tmp_path)
    install_all(tmp_path, monkeypatch, models=("m1",))
    _commit_workflow(repo, "make test-fast")
    rounds = []

    def execute(doc, role, agent, model, cwd):
        if role == "implementation":
            rounds.append(doc.get("rework_rounds", 0))
            (cwd / "README").write_text("READY\n" if len(rounds) >= 2 else "DRAFT\n")
        return accepted(agent, role)

    monkeypatch.setattr(module, "execute_assignment", execute)
    args = arguments(
        repo, input="Pass after rework", orchestrator="codex", policy="PLAN + EXECUTE",
        verify=[["sh -c 'grep -q READY README'"]], **only("codex"),
    )
    assert module.command(args) == 0
    out, err = capsys.readouterr()
    assert "CI checks not covered by verification: make test-fast" in out
    assert len([line for line in err.splitlines() if "VERIFY" in line and "make test-fast" in line]) == 1
    doc = module.active_sessions(module.state_root(), repo, include_terminal=True)[0]
    assert doc["status"] == "COMPLETE"
    assert doc["rework_rounds"] == 1
    assert doc["ci_coverage_gaps"] == ["make test-fast"]


@pytest.mark.parametrize("prior_gaps, verify_cmd, expected_gaps, expect_warning", [
    (["make test-fast"], "sh -c 'test -f README || make test-fast'", [], False),
    ([], "sh -c 'test -f README'", ["make test-fast"], True),
])
def test_verification_only_resume_refreshes_ci_coverage_gaps(
        tmp_path, monkeypatch, capsys, prior_gaps, verify_cmd, expected_gaps, expect_warning):
    repo = repository(tmp_path)
    install_all(tmp_path, monkeypatch, models=("m1",))
    _commit_workflow(repo, "make test-fast")
    doc = module.setup(arguments(repo, orchestrator="codex", policy="PLAN + EXECUTE", **only("codex")), repo)
    doc.update({
        "stage": "acceptance",
        "status": "HANDOFF REQUIRED",
        "implementer": "codex",
        "attempts": [{"stage": "implementation", "state": "SUCCEEDED", "agent": "codex", "model": "m1"}],
        "ci_coverage_gaps": list(prior_gaps),
    })
    persist(doc)
    monkeypatch.setattr(module, "execute_assignment", lambda d, role, agent, model, cwd: accepted(agent, role))

    args = arguments(
        repo, input="resume", verification_only=True, orchestrator="codex",
        verify=[[verify_cmd]], **only("codex"),
    )
    assert module.command(args) == 0
    out, err = capsys.readouterr()
    assert "Status: COMPLETE" in out
    assert ("CI checks not covered by verification: make test-fast" in out) is bool(expected_gaps)
    verify_lines = [line for line in err.splitlines() if "VERIFY" in line and "make test-fast" in line]
    assert len(verify_lines) == (1 if expect_warning else 0)
    saved = module.active_sessions(module.state_root(), repo, include_terminal=True)[0]
    assert saved["status"] == "COMPLETE"
    assert saved["ci_coverage_gaps"] == expected_gaps


def test_ci_coverage_warning_is_shown_once_per_list_and_only_when_visible(tmp_path):
    import io
    _workflow_repo = tmp_path / "repo"
    _workflow_repo.mkdir()
    workflow = _workflow_repo / ".github" / "workflows" / "ci.yml"
    workflow.parent.mkdir(parents=True)
    workflow.write_text("jobs:\n  ci:\n    steps:\n      - run: make test\n      - run: make lint\n")
    doc = {"id": "warn", "repository_evidence": {"root": str(_workflow_repo)}}
    hidden = module.SessionProgress(doc, stream=io.StringIO(), enabled=False)
    shown_stream = io.StringIO()
    shown = module.SessionProgress(doc, stream=shown_stream)
    test_only, lint_only = [["make", "test"]], [["make", "lint"]]

    # A disabled stream must not mark the warning as shown (finding: --quiet then a visible retry).
    module.record_ci_coverage_gaps(doc, tmp_path, test_only, hidden)
    assert "ci_coverage_warned" not in doc
    # Every distinct list is warned once, even when lists alternate (test, lint, test).
    for commands in (test_only, lint_only, test_only, lint_only):
        module.record_ci_coverage_gaps(doc, tmp_path, commands, shown)
    lines = [line for line in shown_stream.getvalue().splitlines() if "may not cover CI checks" in line]
    assert len(lines) == 2 and "make lint" in lines[0] and "make test" in lines[1]
    # Workflows are read from the recorded Git root, not the directory passed in (tmp_path has no .github).
    assert doc["ci_coverage_gaps"] == ["make test"]


def test_every_verification_run_refreshes_the_gaps(tmp_path):
    workflow = tmp_path / ".github" / "workflows" / "ci.yml"
    workflow.parent.mkdir(parents=True)
    workflow.write_text("jobs:\n  ci:\n    steps:\n      - run: make lint\n")
    doc = {"id": "pre", "verify_commands": [[sys.executable, "-c", "pass"]], "ci_coverage_gaps": ["stale"]}
    module.run_verification(doc, tmp_path, record_tests=False)  # a pre-check path that skips the main hook
    assert doc["ci_coverage_gaps"] == ["make lint"]


def _checkpoint_session(tmp_path, monkeypatch, stage, verify, *, rework_rounds=0):
    """Persist an unfinished session stopped at an unchanged review or acceptance checkpoint."""
    repo = repository(tmp_path)
    install_all(tmp_path, monkeypatch, models=("m1",))
    (repo / "README").write_text("IMPL\n")
    doc = module.setup(arguments(
        repo, orchestrator="codex", policy="PLAN + EXECUTE + INDEPENDENT AUDIT",
        verify=[verify] if verify else None, **only("codex", "claude_code"),
    ), repo)
    attempts = [
        {"stage": "planning", "state": "SUCCEEDED", "agent": "codex", "model": "m1"},
        {"stage": "implementation", "state": "SUCCEEDED", "agent": "codex", "model": "m1"},
    ]
    if stage == "acceptance":
        attempts.append({"stage": "review", "state": "SUCCEEDED", "agent": "claude_code", "model": "m1"})
        doc["audit"] = "CLEAN"
    doc.update({
        "stage": stage,
        "status": "INTERRUPTED",
        "implementer": "codex",
        "attempts": attempts,
        "rework_rounds": rework_rounds,
    })
    persist(doc)
    return repo


@pytest.mark.parametrize("stage", ["review", "acceptance"])
@pytest.mark.parametrize("changed", [True, False])
def test_resume_at_checkpoint_runs_only_changed_passing_verify(tmp_path, monkeypatch, stage, changed):
    marker = tmp_path / "events.log"
    old_cmd = _marker_cmd(marker, "old", 0)
    resume_cmd = _marker_cmd(marker, "new", 0) if changed else old_cmd
    repo = _checkpoint_session(tmp_path, monkeypatch, stage, old_cmd)

    def execute(doc, role, agent, model, cwd):
        assert "pending_resume_verification" not in doc
        with marker.open("a") as handle:
            handle.write(f"role:{role}\n")
        return accepted(agent, role)

    monkeypatch.setattr(module, "execute_assignment", execute)
    assert module.command(arguments(repo, input="resume", orchestrator=None, verify=[resume_cmd])) == 0
    roles = ["role:review", "role:acceptance"] if stage == "review" else ["role:acceptance"]
    assert marker.read_text().splitlines() == (["new", *roles] if changed else roles)
    saved = module.active_sessions(module.state_root(), repo, include_terminal=True)[0]
    assert saved["status"] == "COMPLETE"
    assert "pending_resume_verification" not in saved
    assert any(t["command"] == resume_cmd and t["exit_code"] == 0 for t in saved["tests"]) is changed
    assert all(t["command"] != old_cmd for t in saved["tests"])


def _capture_dispatched_roles(monkeypatch):
    dispatched = []
    monkeypatch.setattr(
        module, "execute_assignment",
        lambda d, role, agent, model, cwd: dispatched.append(role) or accepted(agent, role),
    )
    return dispatched


@pytest.mark.parametrize("stage", ["review", "acceptance"])
@pytest.mark.parametrize("first_exit", [0, 1, "interrupted"])
def test_resume_verification_mutation_requires_fresh_review(tmp_path, monkeypatch, stage, first_exit):
    repo = _checkpoint_session(
        tmp_path, monkeypatch, stage, [sys.executable, "-c", "pass"], rework_rounds=1,
    )
    exit_code = 1 if first_exit == 1 else 0
    new_cmd = [
        sys.executable, "-c",
        "from pathlib import Path; p=Path('README'); same=p.read_text()=='UPDATED\\n'; "
        f"p.write_text('UPDATED\\n'); raise SystemExit(0 if same else {exit_code})",
    ]
    dispatched = _capture_dispatched_roles(monkeypatch)
    run_verify = module.run_verification

    def interrupted(doc, cwd):
        run_verify(doc, cwd)
        raise KeyboardInterrupt

    with monkeypatch.context() as scoped:
        if first_exit == "interrupted":
            scoped.setattr(module, "run_verification", interrupted)
        result = module.command(arguments(repo, input="resume", orchestrator=None, verify=[new_cmd]))

    assert result == (130 if first_exit == "interrupted" else 2)
    assert dispatched == []
    saved = module.active_sessions(module.state_root(), repo, include_terminal=True)[0]
    assert saved["status"] == ("INTERRUPTED" if first_exit == "interrupted" else "HANDOFF REQUIRED")
    assert saved["stage"] == "implementation"
    assert saved["reconciliation"]["needs_validation"] is True
    if first_exit != "interrupted":
        assert saved["reconciliation"]["verification"]["exit_code"] == first_exit
    assert "audit" not in saved
    assert saved["rework_rounds"] == 1

    assert module.command(arguments(repo, input="resume", orchestrator=None)) == 0
    assert dispatched == ["review", "acceptance"]


@pytest.mark.parametrize("stage", ["review", "acceptance"])
def test_resume_at_checkpoint_failing_new_verify_triggers_rework(tmp_path, monkeypatch, stage):
    old_cmd = [sys.executable, "-c", "pass"]
    new_cmd = [
        sys.executable, "-c",
        "import pathlib; raise SystemExit(0 if 'FIXED' in pathlib.Path('README').read_text() else 1)",
    ]
    repo = _checkpoint_session(tmp_path, monkeypatch, stage, old_cmd)
    dispatched, rework_seen = [], []

    def execute(doc, role, agent, model, cwd):
        dispatched.append(role)
        if role == "implementation":
            rework_seen.append(dict(doc.get("rework") or {}))
            (cwd / "README").write_text("FIXED\n")
        return accepted(agent, role)

    monkeypatch.setattr(module, "execute_assignment", execute)
    assert module.command(arguments(repo, input="resume", orchestrator=None, verify=[new_cmd])) == 0
    assert dispatched == ["implementation", "review", "acceptance"]
    assert len(rework_seen) == 1 and rework_seen[0]["source"] == "verification"
    saved = module.active_sessions(module.state_root(), repo, include_terminal=True)[0]
    assert saved["status"] == "COMPLETE"
    assert saved["rework_rounds"] == 1
    assert "pending_resume_verification" not in saved


@pytest.mark.parametrize("stage", ["review", "acceptance"])
@pytest.mark.parametrize("rework_rounds, bad_kind", [
    (module.MAX_REWORK_ROUNDS, "failing"),
    (0, "not_runnable"),
])
def test_resume_at_checkpoint_failing_new_verify_hands_off_when_rework_unavailable(
        tmp_path, monkeypatch, capsys, stage, rework_rounds, bad_kind):
    old_cmd = [sys.executable, "-c", "pass"]
    repo = _checkpoint_session(tmp_path, monkeypatch, stage, old_cmd, rework_rounds=rework_rounds)
    bad_cmd = (
        [sys.executable, "-c", "raise SystemExit(1)"]
        if bad_kind == "failing"
        else [str(repo / "no-such-runner")]
    )
    dispatched = _capture_dispatched_roles(monkeypatch)

    assert module.command(arguments(repo, input="resume", orchestrator=None, verify=[bad_cmd])) == 2
    assert "Status: HANDOFF REQUIRED" in capsys.readouterr().out
    assert dispatched == []
    saved = module.active_sessions(module.state_root(), repo, include_terminal=True)[0]
    assert saved["status"] == "HANDOFF REQUIRED"
    assert saved["stage"] == stage
    assert saved.get("pending_resume_verification") is True
    failure = saved["validation_failure"]
    assert failure["command"] == bad_cmd
    assert failure["rework_rounds"] == rework_rounds
    assert failure["not_runnable"] is (bad_kind == "not_runnable")
    assert failure["exit_code"] == (127 if bad_kind == "not_runnable" else 1)

    # A subsequent unchanged resume without a fix still fails closed rather than skipping ahead.
    assert module.command(arguments(repo, input="resume", orchestrator=None)) == 2
    assert "Status: HANDOFF REQUIRED" in capsys.readouterr().out
    assert dispatched == []
