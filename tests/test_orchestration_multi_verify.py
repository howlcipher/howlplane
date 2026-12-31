"""Repeatable --verify covers multiple CI layers in order."""

import io
import json
import os
import subprocess
import sys
import threading
import time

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


@pytest.mark.parametrize("mode", ["normal", "quiet", "json", "no_progress"])
def test_long_multi_verify_progress_and_report(tmp_path, monkeypatch, capsys, mode):
    repo = repository(tmp_path)
    install_all(tmp_path, monkeypatch, models=("m1",))
    monkeypatch.setattr(module, "execute_assignment", _implement_readme)
    commands = [
        [sys.executable, "-c", "print('first') # " + "x" * 180],
        [sys.executable, "-c", "print('second')"],
    ]
    flags = {} if mode == "normal" else {mode: True}
    assert module.command(arguments(
        repo, input="Pass two long layers", orchestrator="codex", policy="PLAN + EXECUTE",
        verify=commands, **only("codex"), **flags,
    )) == 0
    out, err = capsys.readouterr()
    if mode == "json":
        assert "Running configured validation" not in out
    if mode == "normal":
        lines = [line.split("VERIFY", 1)[1].strip() for line in err.splitlines() if "VERIFY" in line]
        start = next(i for i, line in enumerate(lines) if line.startswith("Running configured validation"))
        assert lines[start:start + 3] == [
            "Running configured validation: 2 commands",
            ("[1/2] " + module.commands_text(commands[:1]))[:159].rstrip() + "…",
            module.SessionProgress._safe("[2/2] " + module.commands_text(commands[1:])),
        ]
        assert all(len(line) <= 160 for line in lines)
    else:
        assert "Running configured validation" not in err

    doc = module.active_sessions(module.state_root(), repo, include_terminal=True)[0]
    assert doc["status"] == "COMPLETE"
    records = [t for t in doc["tests"] if t["command"] in commands]
    assert [(t["command"], t["exit_code"]) for t in records] == [(cmd, 0) for cmd in commands]
    assert [t["output"].strip() for t in records] == ["first", "second"]
    module.report(doc)
    report = capsys.readouterr().out
    assert all(json.dumps(cmd) in report for cmd in commands)


@pytest.mark.parametrize("length", [159, 160, 161])
@pytest.mark.parametrize("single", [False, True])
def test_configured_progress_boundary(length, single):
    prefix = "Running configured validation: "
    suffix = "" if single else " ; second"
    commands = [["x" * (length - len(prefix) - len(suffix))]]
    if not single:
        commands.append(["second"])
    stream = io.StringIO()
    progress = module.SessionProgress({}, stream=stream)
    progress.configured_validation(commands)
    lines = [line.split("VERIFY", 1)[1].strip() for line in stream.getvalue().splitlines()]
    combined = prefix + module.commands_text(commands)
    if not single and length > 160:
        assert lines == [prefix + "2 commands", "[1/2] " + commands[0][0], "[2/2] second"]
    else:
        assert lines == [combined if length <= 160 else combined[:159] + "…"]


def test_configured_progress_measures_redacted_message():
    secret = "a" * 200
    stream = io.StringIO()
    progress = module.SessionProgress({}, stream=stream)
    commands = [["check", "token=" + secret], ["second"]]
    progress.configured_validation(commands)
    assert "Running configured validation: check token=[REDACTED] ; second" in stream.getvalue()
    stream.seek(0)
    stream.truncate()
    commands[0].append("x" * 180)
    progress.configured_validation(commands)
    output = stream.getvalue()
    assert "[1/2] check token=[REDACTED]" in output
    assert "[2/2] second" in output
    assert secret not in output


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


def _implement_readme(doc, role, agent, model, cwd):
    if role == "implementation":
        (cwd / "README").write_text("updated\n")
    return accepted(agent, role)


def _persisted_acceptance_handoff(repo, **extra):
    doc = module.setup(arguments(repo, orchestrator="codex", policy="PLAN + EXECUTE", **only("codex")), repo)
    doc.update({
        "stage": "acceptance",
        "status": "HANDOFF REQUIRED",
        "implementer": "codex",
        "attempts": [{"stage": "implementation", "state": "SUCCEEDED", "agent": "codex", "model": "m1"}],
        **extra,
    })
    persist(doc)
    return doc


def test_advisory_ci_coverage_gap_warns_and_completes(tmp_path, monkeypatch, capsys):
    repo = repository(tmp_path)
    install_all(tmp_path, monkeypatch, models=("m1",))
    _commit_workflow(repo, "make test-fast")
    monkeypatch.setattr(module, "execute_assignment", _implement_readme)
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
    _persisted_acceptance_handoff(repo, ci_coverage_gaps=list(prior_gaps))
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


class _FakeClock:
    def __init__(self, initial: float = 1000.0) -> None:
        self.now = initial

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> float:
        self.now += seconds
        return self.now


def _other_live_pid() -> int:
    ppid = os.getppid()
    return ppid if ppid > 0 and ppid != os.getpid() else 1


def _wait_for_renewal(path, target: float, timeout: float = 2.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        disk = module.safe_load_json(path)
        if isinstance(disk, dict) and disk["lease"]["renewed_at"] >= target:
            return disk
        time.sleep(0.005)
    raise AssertionError(f"Lease renewed_at did not reach {target} within {timeout}s")


def _find_heartbeat_thread(doc) -> threading.Thread:
    name = f"howl-lease-{doc['id'][:8]}"
    matches = [thread for thread in threading.enumerate() if thread.name == name]
    assert len(matches) == 1
    assert matches[0].daemon is True
    return matches[0]


def _persisted_verify_session(tmp_path, monkeypatch, commands, clock):
    repo = repository(tmp_path)
    install_all(tmp_path, monkeypatch, models=("m1",))
    doc = module.setup(
        arguments(repo, orchestrator="codex", policy="PLAN + EXECUTE", verify=commands, **only("codex")),
        repo,
    )
    doc.update({"status": "IMPLEMENTATION", "stage": "implementation"})
    path = persist(doc)
    doc["lease"].update({"pid": _other_live_pid(), "renewed_at": clock()})
    _write_disk_lease(path, token=doc["lease"]["token"], renewed_at=clock())
    return repo, doc, path, doc["lease"]["token"]


def _run_stubbed_verification(tmp_path, monkeypatch, commands, on_cmd, *, patch_time: bool = False):
    clock = _FakeClock(1000.0)
    repo, doc, path, token = _persisted_verify_session(tmp_path, monkeypatch, commands, clock)
    if patch_time:
        monkeypatch.setattr(module.time, "time", clock)
    real_run = subprocess.run

    def stub_run(cmd, *args, **kwargs):
        if cmd and cmd[0] == "git":
            return real_run(cmd, *args, **kwargs)
        return on_cmd(cmd, kwargs, repo, doc, path, clock)

    monkeypatch.setattr(module.subprocess, "run", stub_run)
    record = module.run_verification(
        doc, repo, lease_path=path, lease_token=token, lease_renew_interval=0.01,
        clock=None if patch_time else clock,
    )
    return record, doc, path, token, clock


def test_single_long_verification_keeps_lease_live_and_rejects_resume(tmp_path, monkeypatch):
    assert module.LEASE_TTL_SECONDS == 330
    assert module.LEASE_RENEW_INTERVAL_SECONDS == 60.0

    def on_cmd(cmd, kwargs, repo, doc, path, clock):
        for step in (1100.0, 1200.0, 1300.0, 1400.0):
            clock.now = step
            _wait_for_renewal(path, step)
        assert module.live_lease(module.safe_load_json(path)) is True
        with pytest.raises(module.OrchestrateRequestError, match="live coordinator lease"):
            module.command(arguments(repo, input="resume"))
        return subprocess.CompletedProcess(cmd, 0, "ok\n", "")

    record, doc, _, _, _ = _run_stubbed_verification(
        tmp_path, monkeypatch, [["verify-long"]], on_cmd, patch_time=True,
    )
    assert record["exit_code"] == 0
    assert doc["lease"]["renewed_at"] >= 1400.0


def test_sequential_verifications_spanning_ttl_stay_renewed(tmp_path, monkeypatch):
    commands = [[f"step-{index}"] for index in range(1, 5)]
    ran = []

    def on_cmd(cmd, kwargs, repo, doc, path, clock):
        ran.append(cmd[0])
        _wait_for_renewal(path, clock.advance(100.0))
        if len(ran) == len(commands):
            assert clock() >= 1000.0 + module.LEASE_TTL_SECONDS
            assert module.live_lease(module.safe_load_json(path)) is True
        return subprocess.CompletedProcess(cmd, 0, f"{cmd[0]} ok\n", "")

    last, doc, _, _, _ = _run_stubbed_verification(tmp_path, monkeypatch, commands, on_cmd, patch_time=True)
    assert ran == ["step-1", "step-2", "step-3", "step-4"]
    assert last["exit_code"] == 0
    assert [item["command"] for item in doc["tests"]] == commands
    assert all(item["exit_code"] == 0 for item in doc["tests"])
    assert doc["lease"]["renewed_at"] >= 1400.0


def _write_disk_lease(path, *, token: str, renewed_at: float) -> None:
    with module.locked(path.parent):
        disk = module.safe_load_json(path)
        disk["lease"] = {"token": token, "pid": _other_live_pid(), "renewed_at": renewed_at}
        module.secure_write(path, disk)


def _assert_heartbeat_stopped(thread: threading.Thread, path, clock: _FakeClock, min_renewed: float) -> float:
    assert thread.is_alive() is False
    settled = module.safe_load_json(path)["lease"]["renewed_at"]
    assert settled >= min_renewed
    clock.advance(500.0)
    time.sleep(0.04)
    assert module.safe_load_json(path)["lease"]["renewed_at"] == settled
    return settled


@pytest.mark.parametrize("outcome, expected_exit", [
    ("success", 0),
    ("failure", 1),
    ("timeout", 124),
])
def test_lease_heartbeat_stops_cleanly_on_verification_outcome(tmp_path, monkeypatch, outcome, expected_exit):
    captured = {}

    def on_cmd(cmd, kwargs, repo, doc, path, clock):
        captured["thread"] = _find_heartbeat_thread(doc)
        assert captured["thread"].is_alive() is True
        _wait_for_renewal(path, clock.advance(100.0))
        if outcome == "timeout":
            raise subprocess.TimeoutExpired(cmd, timeout=kwargs["timeout"], output="partial", stderr="")
        return subprocess.CompletedProcess(cmd, expected_exit, "out\n", "" if expected_exit == 0 else "err\n")

    record, _, path, _, clock = _run_stubbed_verification(tmp_path, monkeypatch, [["check"]], on_cmd)
    assert record["exit_code"] == expected_exit
    _assert_heartbeat_stopped(captured["thread"], path, clock, 1100.0)


def test_lease_heartbeat_stops_cleanly_on_exception_and_validates_interval(tmp_path, monkeypatch):
    clock = _FakeClock(1000.0)
    _, doc, path, token = _persisted_verify_session(tmp_path, monkeypatch, [["check"]], clock)
    captured = {}
    with pytest.raises(RuntimeError, match="boom"):
        with module.lease_heartbeat(doc, path, token, interval=0.01, clock=clock) as thread:
            captured["thread"] = thread
            assert thread.daemon is True and thread.is_alive() is True
            _wait_for_renewal(path, clock.advance(100.0))
            raise RuntimeError("boom")

    assert _assert_heartbeat_stopped(captured["thread"], path, clock, 1100.0) == 1100.0
    assert doc["lease"]["renewed_at"] == 1100.0
    with pytest.raises(ValueError, match="positive"):
        with module.lease_heartbeat(doc, path, token, interval=0.0, clock=clock):
            pass


def test_heartbeat_renews_aged_lease_before_verification(tmp_path, monkeypatch):
    clock = _FakeClock(1000.0)
    _, doc, path, token = _persisted_verify_session(tmp_path, monkeypatch, [["check"]], clock)
    monkeypatch.setattr(module.time, "time", clock)
    clock.advance(300.0)
    with module.lease_heartbeat(doc, path, token, interval=60.0, clock=clock):
        clock.advance(31.0)
        assert module.live_lease(module.safe_load_json(path))
    assert doc["lease"]["renewed_at"] == 1300.0


@pytest.mark.parametrize("failure", ["stale", "write"])
def test_heartbeat_refuses_unrenewed_lease_before_verification(tmp_path, monkeypatch, failure):
    clock = _FakeClock()
    _, doc, path, token = _persisted_verify_session(tmp_path, monkeypatch, [["check"]], clock)
    if failure == "stale":
        _write_disk_lease(path, token="replacement", renewed_at=clock())
    else:
        def refuse_write(*args):
            raise OSError("unwritable lease")
        monkeypatch.setattr(module, "save", refuse_write)
    with pytest.raises(ValueError, match="lease changed or could not be renewed"):
        with module.lease_heartbeat(doc, path, token, interval=60.0, clock=clock):
            pytest.fail("unrenewed coordinator entered verification")
    name = f"howl-lease-{doc['id'][:8]}"
    assert not any(thread.name == name for thread in threading.enumerate())


def test_lease_heartbeat_never_overwrites_changed_token(tmp_path, monkeypatch):
    def on_cmd(cmd, kwargs, repo, doc, path, clock):
        thread = _find_heartbeat_thread(doc)
        _wait_for_renewal(path, clock.advance(100.0))
        _write_disk_lease(path, token="takeover-token", renewed_at=1500.0)
        clock.now = 1600.0
        thread.join(timeout=2.0)
        assert thread.is_alive() is False
        return subprocess.CompletedProcess(cmd, 0, "ok\n", "")

    record, doc, path, token, clock = _run_stubbed_verification(tmp_path, monkeypatch, [["check"]], on_cmd)
    assert record["exit_code"] == 0
    on_disk = module.safe_load_json(path)
    assert on_disk["lease"]["token"] == "takeover-token"
    assert on_disk["lease"]["renewed_at"] == 1500.0
    assert doc["lease"]["token"] == token
    assert doc["lease"]["renewed_at"] < 1500.0

    # Even if in-memory doc["lease"]["token"] changes while disk still holds the old token, exit will not clobber it.
    _write_disk_lease(path, token=token, renewed_at=1000.0)
    clock.now = 1200.0
    with module.lease_heartbeat(doc, path, token, interval=0.01, clock=clock):
        _wait_for_renewal(path, 1200.0)
        doc["lease"] = {"token": "in-memory-other", "pid": _other_live_pid(), "renewed_at": 900.0}
    assert doc["lease"] == {"token": "in-memory-other", "pid": _other_live_pid(), "renewed_at": 900.0}


def test_run_wires_lease_path_and_token_to_run_verification(tmp_path, monkeypatch):
    repo = repository(tmp_path)
    install_all(tmp_path, monkeypatch, models=("m1",))
    seen = []
    real_run_verification = module.run_verification

    def spy_run_verification(doc, cwd, **kwargs):
        seen.append((doc["id"], kwargs.get("lease_path"), kwargs.get("lease_token")))
        return real_run_verification(doc, cwd, **kwargs)

    monkeypatch.setattr(module, "run_verification", spy_run_verification)
    monkeypatch.setattr(module, "execute_assignment", _implement_readme)
    verify_cmd = [sys.executable, "-c", "pass"]
    assert module.command(arguments(
        repo, input="Standard run", orchestrator="codex", policy="PLAN + EXECUTE",
        verify=[verify_cmd], **only("codex"),
    )) == 0
    first_id, first_path, first_token = seen[-1]
    assert len(seen) == 1
    assert first_path == module.path_for(module.state_root(), first_id) and first_token

    resumed = _persisted_acceptance_handoff(repo)
    assert module.command(arguments(
        repo, input="resume", verification_only=True, orchestrator="codex",
        verify=[verify_cmd], **only("codex"),
    )) == 0
    second_id, second_path, second_token = seen[-1]
    assert len(seen) == 2 and second_id == resumed["id"]
    assert second_path == module.path_for(module.state_root(), second_id)
    assert second_token and second_token != resumed["lease"]["token"]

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

    def interrupted(doc, cwd, **kwargs):
        run_verify(doc, cwd, **kwargs)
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


@pytest.mark.parametrize("cli_args, expected_goal, expected_verify, tty", [
    (["Build the feature", "--verify", "pytest"], "Build the feature", [["pytest"]], False),
    (["--verify", "pytest", "--goal", "Build the feature"], "Build the feature", [["pytest"]], True),
    (["--verify", "pytest", "--verify", "flake8 src", "--goal", "Build the feature"],
     "Build the feature", [["pytest"], ["flake8", "src"]], False),
    (["--goal", "resume"], "resume", [], False),
    (["--goal", "inspect"], "inspect", [], False),
    (["--goal", "discard"], "discard", [], False),
    (["--verify", "pytest", "--", "Build the feature"], "Build the feature", [["pytest"]], False),
])
def test_explicit_goal_and_double_dash_start_sessions(
        tmp_path, monkeypatch, cli_args, expected_goal, expected_verify, tty):
    repo = repository(tmp_path)
    install_all(tmp_path, monkeypatch, models=("m1",))
    if tty:
        monkeypatch.setattr(module.sys, "stdin", type("TTY", (), {"isatty": lambda self: True})())
        monkeypatch.setattr("builtins.input", lambda *a: pytest.fail("explicit --goal must not prompt"))
    captured = []
    monkeypatch.setattr(module, "run", lambda doc, path, cwd, progress: captured.append(doc) or 0)

    args = build_parser().parse_args(["orchestrate", "--repo", str(repo), *cli_args])
    assert module.command(args) == 0
    assert len(captured) == 1
    assert captured[0]["goal"] == expected_goal
    assert captured[0]["verify_command"] == (expected_verify[0] if expected_verify else None)
    assert captured[0]["verify_commands"] == expected_verify


@pytest.mark.parametrize("cli_args, tty, match", [
    (["Other goal", "--goal", "Build the feature"], False, "cannot be combined"),
    (["", "--goal", "Build the feature"], False, "cannot be combined"),
    (["resume", "--goal", "Build the feature"], False, "cannot be combined"),
    (["inspect", "--goal", "Build the feature"], False, "cannot be combined"),
    (["discard", "--goal", "Build the feature"], False, "cannot be combined"),
    (["--goal", ""], True, "must not be blank"),
    (["--goal", "   "], True, "must not be blank"),
    (["--goal", "\t\n"], True, "must not be blank"),
])
def test_explicit_goal_rejects_invalid_combinations_and_blanks_before_lock(
        tmp_path, monkeypatch, cli_args, tty, match):
    repo = repository(tmp_path)
    if tty:
        monkeypatch.setattr(module.sys, "stdin", type("TTY", (), {"isatty": lambda self: True})())
        monkeypatch.setattr("builtins.input", lambda *a: pytest.fail("blank --goal must not prompt"))
    monkeypatch.setattr(module, "locked", lambda *a: pytest.fail("must reject before acquiring session lock"))

    args = build_parser().parse_args(["orchestrate", "--repo", str(repo), *cli_args])
    with pytest.raises(module.OrchestrateRequestError, match=match):
        module.command(args)


@pytest.mark.parametrize("cli_args", [
    ["--verify", "pytest", "Build the feature"],
    ["--verify", "Build the user's feature"],
    ["--verify", "pytest", "--verify", "Build the user's feature"],
    ["--verify", "   "],
    ["--verify", "pytest", "Build the feature", "--verify-timeout", "0"],
])
def test_missing_goal_hint_names_all_remedies_before_verify_normalization(tmp_path, monkeypatch, cli_args):
    import re
    from howlplane.control_plane.presentation.errors import explain

    repo = repository(tmp_path)
    install_all(tmp_path, monkeypatch, models=("m1",))
    monkeypatch.setattr(module.sys, "stdin", type("NoTTY", (), {"isatty": lambda self: False})())

    parsed = build_parser().parse_args(["orchestrate", "--repo", str(repo), *cli_args])
    assert parsed.input is None
    with pytest.raises(module.OrchestrateRequestError, match="A goal is required") as caught:
        module.command(parsed)
    hint = caught.value.next_action or ""
    assert "--verify" in hint
    assert "goal first before --verify" in hint
    assert "with --goal" in hint
    assert re.search(r"(?<!\S)--(?!\S)", hint)
    assert "place -- before the positional goal" in hint
    assert explain(caught.value).next_action == hint


def test_missing_goal_without_verify_or_interactive_omits_hint_and_malformed_verify_still_fails(
        tmp_path, monkeypatch):
    repo = repository(tmp_path)
    install_all(tmp_path, monkeypatch, models=("m1",))
    monkeypatch.setattr(module.sys, "stdin", type("NoTTY", (), {"isatty": lambda self: False})())

    plain = build_parser().parse_args(["orchestrate", "--repo", str(repo)])
    with pytest.raises(module.OrchestrateRequestError, match="A goal is required") as plain_caught:
        module.command(plain)
    assert plain_caught.value.next_action is None

    # Direct setup() callers that omit args.goal still get the swallowed-goal hint.
    with pytest.raises(module.OrchestrateRequestError, match="A goal is required") as direct_caught:
        module.setup(arguments(repo, input=None, verify=[["Build the user's feature"]]), repo)
    assert "place -- before the positional goal" in (direct_caught.value.next_action or "")

    # When a goal is explicitly supplied, malformed --verify still raises INVALID_VERIFICATION_COMMAND.
    malformed = build_parser().parse_args([
        "orchestrate", "--repo", str(repo), "--goal", "Build the feature",
        "--verify", "Build the user's feature",
    ])
    with pytest.raises(module.OperatorFailure, match="No closing quotation"):
        module.command(malformed)

    # Interactive missing goal does not emit the non-interactive --verify hint.
    monkeypatch.setattr(module.sys, "stdin", type("TTY", (), {"isatty": lambda self: True})())
    monkeypatch.setattr("builtins.input", lambda *a: "")
    interactive = build_parser().parse_args(["orchestrate", "--repo", str(repo), "--verify", "pytest"])
    with pytest.raises(module.OrchestrateRequestError, match="A goal is required") as tty_caught:
        module.command(interactive)
    assert tty_caught.value.next_action is None
