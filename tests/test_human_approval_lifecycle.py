"""
test_human_approval_lifecycle.py

Deterministic tests proving the human authority lifecycle:
1. awaiting_human -> approve -> resume -> complete (simulated safe executor)
2. awaiting_human -> reject -> terminal non-complete
3. duplicate approval is idempotent
4. contradictory decision fails closed
5. missing task fails clearly
6. approve on non-awaiting task fails appropriately
7. resume without approval does not bypass boundary
8. repository drift invalidates approval
9. evidence records human decision
10. status shows correct next action
11. CLI commands work with --json and stdout formats
"""

import json
from pathlib import Path
import shlex
import subprocess
from types import SimpleNamespace
import pytest

from howlplane.control_plane import cli, human_boundary
from howlplane.control_plane.evidence_ledger import EvidenceEntry, EvidenceLedger
from howlplane.control_plane.human_boundary import (
    HumanDecisionRecord,
    HumanLifecycleManager,
    RepositoryStateFingerprint,
    compute_repository_fingerprint,
    TaskRunNotFoundError,
    InvalidTaskStateError,
    ContradictoryDecisionError,
    RepositoryDriftError,
    StaleApprovalError,
    ApprovalRequiredError,
)
from howlplane.control_plane.launcher import cmd_approve, cmd_reject, cmd_resume, cmd_status, build_parser
from howlplane.control_plane.task_spec import TaskSpec
from howlplane.control_plane.git_baseline import capture_baseline
from howlplane.control_plane.git_env import run_git_in_repo, sanitized_git_env
from tests._git_test_helpers import git_in_repo, init_git_repo
from tests._tia_helpers import record_valid_tia


def _init_git_repo(repo_path: Path) -> None:
    """Initializes a clean git repository."""
    init_git_repo(repo_path, files={"README.md": "# Test Repo\n"})


def _create_awaiting_human_task_run(
    repo_path: Path,
    task_id: str = "TASK-100",
    boundaries: list = None,
    diff_content: str = None,
) -> Path:
    """Creates a simulated awaiting_human task run directory."""
    run_dir = repo_path / ".task_runs" / task_id
    run_dir.mkdir(parents=True, exist_ok=True)

    spec = TaskSpec(
        task_id=task_id,
        repository=repo_path.name,
        objective="Accept temporary debt tombstone for refactoring",
        task_class="refactor",
        risk_level="medium",
        human_approval_requirements=boundaries or ["slop_debt_acceptance"],
        current_state="awaiting_human",
    )
    spec.save_to_file(str(run_dir / "task.yaml"))

    if diff_content is None:
        (repo_path / "app.py").write_text("print('hello')\n", encoding="utf-8")
        fp = compute_repository_fingerprint(repo_path, run_dir)
        res_diff = run_git_in_repo(repo_path, ["diff", "HEAD"])
        diff_text = res_diff.stdout
        for f_name in fp.files_modified:
            f_path = repo_path / f_name
            if f_path.is_file():
                try:
                    diff_text += f"\n--- {f_name} ---\n" + f_path.read_text(encoding="utf-8", errors="replace")
                except Exception:
                    pass
        (run_dir / "diff.patch").write_text(diff_text, encoding="utf-8")
    else:
        (run_dir / "diff.patch").write_text(diff_content, encoding="utf-8")

    trigger_name = (boundaries or ["slop_debt_acceptance"])[0]
    (run_dir / "decision_packet.md").write_text(
        f"# 🛑 Human Authority Decision Packet: Task `{task_id}`\n\n"
        f"## Objective\nAccept temporary debt tombstone for refactoring\n\n"
        f"## Boundary Triggers\n- ⚠️ **{trigger_name}**: Human authority boundary\n",
        encoding="utf-8",
    )
    (run_dir / "verification_result.json").write_text(
        json.dumps({"overall_status": "verified", "steps": []}),
        encoding="utf-8",
    )
    return run_dir


def test_scenario_1_approve_and_resume_to_complete(tmp_path: Path):
    """Scenario 1: awaiting_human -> approve -> resume -> complete."""
    _init_git_repo(tmp_path)
    ledger_file = tmp_path / "ledger.jsonl"
    ledger = EvidenceLedger(str(ledger_file))

    run_dir = _create_awaiting_human_task_run(tmp_path, "TASK-101")
    record_valid_tia(ledger, "TASK-101")

    # 1. Approve task
    record = HumanLifecycleManager.approve(
        target_repo=tmp_path,
        task_id="TASK-101",
        reason="Operator approved deployment plan",
        operator_source="cli",
        ledger=ledger,
    )
    assert record.decision == "approved"
    assert record.task_id == "TASK-101"
    assert record.reason == "Operator approved deployment plan"
    assert (run_dir / "human_decision.json").is_file()

    # 2. Resume task
    res = HumanLifecycleManager.resume(
        target_repo=tmp_path,
        task_id="TASK-101",
        ledger=ledger,
    )
    assert res.final_state == "complete"
    assert res.exit_code == 0

    # Verify task spec transitioned to complete
    spec = TaskSpec.load_from_file(str(run_dir / "task.yaml"))
    assert spec.current_state == "complete"

    # Verify evidence ledger events
    entries = ledger.get_task_entries("TASK-101")
    actions = [e.action for e in entries]
    assert "human_approval" in actions
    assert "task_resumed" in actions
    assert "task_completed" in actions


def test_scenario_2_reject_transitions_to_failed(tmp_path: Path):
    """Scenario 2: awaiting_human -> reject -> terminal non-complete (failed)."""
    _init_git_repo(tmp_path)
    ledger_file = tmp_path / "ledger.jsonl"
    ledger = EvidenceLedger(str(ledger_file))

    run_dir = _create_awaiting_human_task_run(tmp_path, "TASK-102")

    record = HumanLifecycleManager.reject(
        target_repo=tmp_path,
        task_id="TASK-102",
        reason="Blocked by security policy review",
        operator_source="cli",
        ledger=ledger,
    )
    assert record.decision == "rejected"
    assert record.reason == "Blocked by security policy review"

    spec = TaskSpec.load_from_file(str(run_dir / "task.yaml"))
    assert spec.current_state == "failed"

    # Attempting to resume a rejected task fails
    with pytest.raises(InvalidTaskStateError, match="rejected"):
        HumanLifecycleManager.resume(
            target_repo=tmp_path,
            task_id="TASK-102",
            ledger=ledger,
        )

    # Evidence ledger records rejection
    entries = ledger.get_task_entries("TASK-102")
    actions = [e.action for e in entries]
    assert "human_rejection" in actions


def test_scenario_3_duplicate_approval_is_idempotent(tmp_path: Path):
    """Scenario 3: Repeated approval on the same task is a safe idempotent no-op."""
    _init_git_repo(tmp_path)
    _create_awaiting_human_task_run(tmp_path, "TASK-103")

    rec1 = HumanLifecycleManager.approve(tmp_path, "TASK-103", reason="First approval")
    rec2 = HumanLifecycleManager.approve(tmp_path, "TASK-103", reason="First approval")

    assert rec1.decision == "approved"
    assert rec2.decision == "approved"
    assert rec1.timestamp == rec2.timestamp


def test_scenario_4_contradictory_decision_fails_closed(tmp_path: Path):
    """Scenario 4: Contradictory decisions (approve then reject, or reject then approve) fail closed."""
    _init_git_repo(tmp_path)
    _create_awaiting_human_task_run(tmp_path, "TASK-104A")
    _create_awaiting_human_task_run(tmp_path, "TASK-104B")

    # Approve then reject -> fails closed
    HumanLifecycleManager.approve(tmp_path, "TASK-104A", reason="Approved first")
    with pytest.raises(ContradictoryDecisionError, match="previously APPROVED"):
        HumanLifecycleManager.reject(tmp_path, "TASK-104A", reason="Attempting contradictory reject")

    # Reject then approve -> fails closed
    HumanLifecycleManager.reject(tmp_path, "TASK-104B", reason="Rejected first")
    with pytest.raises(ContradictoryDecisionError, match="previously REJECTED"):
        HumanLifecycleManager.approve(tmp_path, "TASK-104B", reason="Attempting contradictory approve")


def test_scenario_5_missing_task_fails_clearly(tmp_path: Path):
    """Scenario 5: Operating on a non-existent task fails clearly with TaskRunNotFoundError."""
    _init_git_repo(tmp_path)

    with pytest.raises(TaskRunNotFoundError):
        HumanLifecycleManager.approve(tmp_path, "NONEXISTENT-TASK")

    with pytest.raises(TaskRunNotFoundError):
        HumanLifecycleManager.reject(tmp_path, "NONEXISTENT-TASK")

    with pytest.raises(TaskRunNotFoundError):
        HumanLifecycleManager.resume(tmp_path, "NONEXISTENT-TASK")


def test_scenario_6_approve_on_non_awaiting_task_fails(tmp_path: Path):
    """Scenario 6: Approve on completed, failed, or discovered task fails appropriately."""
    _init_git_repo(tmp_path)
    run_dir = tmp_path / ".task_runs" / "TASK-106"
    run_dir.mkdir(parents=True)

    spec = TaskSpec(task_id="TASK-106", repository=tmp_path.name, objective="Test", current_state="discovered")
    spec.save_to_file(str(run_dir / "task.yaml"))

    with pytest.raises(InvalidTaskStateError, match="discovered"):
        HumanLifecycleManager.approve(tmp_path, "TASK-106")

    spec_complete = TaskSpec(task_id="TASK-106", repository=tmp_path.name, objective="Test", current_state="complete")
    spec_complete.save_to_file(str(run_dir / "task.yaml"))
    with pytest.raises(InvalidTaskStateError, match="already COMPLETE"):
        HumanLifecycleManager.approve(tmp_path, "TASK-106")


def test_scenario_7_resume_without_approval_fails(tmp_path: Path):
    """Scenario 7: Resume on awaiting_human task without approval refuses to bypass boundary."""
    _init_git_repo(tmp_path)
    _create_awaiting_human_task_run(tmp_path, "TASK-107")

    with pytest.raises(ApprovalRequiredError, match="requires explicit human approval"):
        HumanLifecycleManager.resume(tmp_path, "TASK-107")


def test_scenario_8_repository_drift_invalidates_approval(tmp_path: Path):
    """Scenario 8: Repository changes after review/approval invalidate approval as STALE."""
    _init_git_repo(tmp_path)
    ledger_file = tmp_path / "ledger.jsonl"
    ledger = EvidenceLedger(str(ledger_file))

    _create_awaiting_human_task_run(tmp_path, "TASK-108")

    # Approve under current repo state
    HumanLifecycleManager.approve(tmp_path, "TASK-108", ledger=ledger)

    # Introduce repository drift by committing new code
    (tmp_path / "extra_file.py").write_text("print('drift')\n", encoding="utf-8")
    git_in_repo(tmp_path, ["add", "extra_file.py"])
    git_in_repo(tmp_path, ["commit", "-m", "drift commit"])

    # Attempting to resume with drifted repo must raise StaleApprovalError and record event
    with pytest.raises(StaleApprovalError, match="STALE"):
        HumanLifecycleManager.resume(tmp_path, "TASK-108", ledger=ledger)

    entries = ledger.get_task_entries("TASK-108")
    actions = [e.action for e in entries]
    assert "stale_approval_detected" in actions


def test_scenario_9_evidence_ledger_lifecycle_events(tmp_path: Path):
    """Scenario 9: Evidence ledger records all required lifecycle events."""
    _init_git_repo(tmp_path)
    ledger_file = tmp_path / "ledger.jsonl"
    ledger = EvidenceLedger(str(ledger_file))

    _create_awaiting_human_task_run(tmp_path, "TASK-109")
    record_valid_tia(ledger, "TASK-109")

    # Record human decision requested
    ledger.append_entry(
        EvidenceEntry(
            task_id="TASK-109",
            agent_id="control_plane",
            action="human_decision_requested",
            artifact="decision_packet.md",
        )
    )

    HumanLifecycleManager.approve(tmp_path, "TASK-109", reason="Approved", ledger=ledger)
    HumanLifecycleManager.resume(tmp_path, "TASK-109", ledger=ledger)

    entries = ledger.get_task_entries("TASK-109")
    actions = [e.action for e in entries]
    assert "human_decision_requested" in actions
    assert "human_approval" in actions
    assert "task_resumed" in actions
    assert "task_completed" in actions


def test_scenario_10_status_ux_and_cli_dispatch(tmp_path: Path, capsys):
    """Scenario 10: Status UX surfaces pending, approved, and next actions accurately."""
    _init_git_repo(tmp_path)
    _create_awaiting_human_task_run(tmp_path, "TASK-110")
    ledger_file = tmp_path / "cli-ledger.jsonl"
    record_valid_tia(EvidenceLedger(str(ledger_file)), "TASK-110")

    parser = build_parser()

    # Test status before approval
    opts = parser.parse_args(["status", "--repo", str(tmp_path)])
    ret = cmd_status(opts)
    assert ret == 0
    out = capsys.readouterr().out
    assert "AWAITING_HUMAN" in out
    assert "howlplane approve TASK-110" in out
    assert "howlplane reject TASK-110" in out

    # Test CLI approve command
    opts_appr = parser.parse_args(
        ["approve", "TASK-110", "--repo", str(tmp_path), "--reason", "LGTM", "--ledger-file", str(ledger_file)]
    )
    ret_appr = cmd_approve(opts_appr)
    assert ret_appr == 0
    out_appr = capsys.readouterr().out
    assert "TASK AUTHORIZED: TASK-110" in out_appr
    assert "howlplane resume TASK-110" in out_appr

    # Test status after approval
    opts_status2 = parser.parse_args(["status", "--repo", str(tmp_path)])
    cmd_status(opts_status2)
    out_status2 = capsys.readouterr().out
    assert "APPROVED" in out_status2
    assert "howlplane resume TASK-110" in out_status2

    # Test CLI resume command
    opts_resume = parser.parse_args(["resume", "TASK-110", "--repo", str(tmp_path), "--ledger-file", str(ledger_file), "--json"])
    ret_resume = cmd_resume(opts_resume)
    assert ret_resume == 0
    out_resume = capsys.readouterr().out
    res_dict = json.loads(out_resume)
    assert res_dict["final_state"] == "complete"


def test_drift_before_approval_blocked(tmp_path: Path):
    """Proves that code modifications before approval block approval with RepositoryDriftError."""
    _init_git_repo(tmp_path)
    _create_awaiting_human_task_run(tmp_path, "TASK-111")

    # Change the local working tree code after review
    (tmp_path / "app.py").write_text("print('different content')\n", encoding="utf-8")

    with pytest.raises(RepositoryDriftError, match="code has changed"):
        HumanLifecycleManager.approve(tmp_path, "TASK-111")


def test_human_decision_record_serialization_roundtrip():
    """Proves HumanDecisionRecord serialization and deserialization integrity."""
    fp = RepositoryStateFingerprint(
        commit_sha="abcdef123456",
        dirty=True,
        diff_sha256="1234567890abcdef",
        files_modified=["src/app.py"],
    )
    rec = HumanDecisionRecord(
        task_id="TASK-112",
        decision="approved",
        boundary_triggers=["infrastructure_apply"],
        operator_source="cli",
        reason="Verified manually",
        repository="test-repo",
        repository_state=fp,
        decision_packet_sha256="packetsha",
    )

    d = rec.to_dict()
    assert d["schema"] == "howlplane.human_decision/v1"
    assert d["repository_state"]["commit_sha"] == "abcdef123456"

    loaded = HumanDecisionRecord.from_dict(d)
    assert loaded.task_id == "TASK-112"
    assert loaded.decision == "approved"
    assert loaded.repository_state.commit_sha == "abcdef123456"
    assert loaded.repository_state.files_modified == ["src/app.py"]


def test_cli_reject_command(tmp_path: Path, capsys):
    """Proves CLI reject command execution and json output."""
    _init_git_repo(tmp_path)
    _create_awaiting_human_task_run(tmp_path, "TASK-113")

    parser = build_parser()
    opts_rej = parser.parse_args(
        ["reject", "TASK-113", "--repo", str(tmp_path), "--reason", "Not ready", "--json",
         "--ledger-file", str(tmp_path / "ledger.jsonl")]
    )
    ret = cmd_reject(opts_rej)
    assert ret == 0

    out = capsys.readouterr().out
    data = json.loads(out)
    assert data["decision"] == "rejected"
    assert data["reason"] == "Not ready"
    assert data["task_id"] == "TASK-113"


# --- reject lists the changes the task left in the working tree (issues.md #26) ---

_LEFTOVER_BASE_FILES = {
    "README.md": "# Test Repo\n", "mod.txt": "m\n", "gone.txt": "g\n", "ren_old.txt": "r\n",
    "sp ace.txt": "s\n", "g*b.txt": "glob\n", "gxb.txt": "decoy\n",
}
_HEADING = "Changes left in the working tree (not discarded):"
_DISCARD = "To discard exactly these changes (printed, not run):"
_RESTORE = "  {git} restore --staged --worktree -- "
_UNDETERMINED = ["The changes this task left in the working tree could not be determined."]
_NOT_LISTED = ["The leftover changes could not be listed."]


def _listing(rows, commands):
    return ["", _HEADING, *rows, _DISCARD, *commands]


def _tree_state(repo: Path):
    """Porcelain status plus every path (files with bytes, directories as None) outside .git/.task_runs."""
    files = {
        p.relative_to(repo).as_posix(): (p.read_bytes() if p.is_file() else None)
        for p in sorted(repo.rglob("*"))
        if not {".git", ".task_runs"} & set(p.relative_to(repo).parts)
    }
    return run_git_in_repo(repo, ["status", "--porcelain"]).stdout, files


def _apply_ops(repo: Path, ops) -> None:
    for op, *rest in ops:
        if op == "write":
            (repo / rest[0]).parent.mkdir(parents=True, exist_ok=True)
            (repo / rest[0]).write_text(rest[1], encoding="utf-8")
        elif op == "rm":
            (repo / rest[0]).unlink()
        elif op == "git":
            git_in_repo(repo, rest)
        else:  # a real broken repository: git status fails on a corrupt index
            (repo / ".git" / "index").write_bytes(b"not an index")


def _reject_scenario(tmp_path: Path, capsys, pre, ops, baseline, as_json: bool) -> SimpleNamespace:
    """Real repo, real baseline.json (or a broken one), task changes, then the real reject CLI."""
    repo = tmp_path / "repo"
    init_git_repo(repo, files=_LEFTOVER_BASE_FILES)
    run_dir = _create_awaiting_human_task_run(repo, "TASK-LEFT", diff_content="")
    _apply_ops(repo, pre)
    baseline_file = run_dir / "baseline.json"
    if baseline == "dir":
        baseline_file.mkdir()
    elif baseline is None:
        baseline_file.write_text(json.dumps(capture_baseline(repo).to_dict()), encoding="utf-8")
    elif isinstance(baseline, bytes):
        baseline_file.write_bytes(baseline)
    elif baseline != "missing":
        baseline_file.write_text(baseline, encoding="utf-8")
    pre_task = _tree_state(repo)
    _apply_ops(repo, ops)
    before = _tree_state(repo)
    argv = ["reject", "TASK-LEFT", "--repo", str(repo), "--reason", "No", "--ledger-file", str(tmp_path / "l.jsonl")]
    assert cmd_reject(build_parser().parse_args(argv + (["--json"] if as_json else []))) == 0
    out = capsys.readouterr().out
    assert _tree_state(repo) == before
    persisted = json.loads((run_dir / "human_decision.json").read_text(encoding="utf-8"))
    assert persisted["decision"] == "rejected" and "leftover_changes" not in persisted
    assert TaskSpec.load_from_file(str(run_dir / "task.yaml")).current_state == "failed"
    assert "human_rejection" in [e.action for e in EvidenceLedger(str(tmp_path / "l.jsonl")).get_task_entries("TASK-LEFT")]
    return SimpleNamespace(repo=repo, run_dir=run_dir, out=out, pre_task=pre_task)


_MOD = ("write", "mod.txt", "changed\n")
_NEW = ("write", "new.txt", "n\n")
_NEWDIR = ("write", "newdir/a.txt", "a\n")
_GONE = ("rm", "gone.txt")
_LEFTOVER_CASES = pytest.mark.parametrize("pre, ops, baseline, tail, leftover", [
    pytest.param([], [_MOD], None,
                 _listing(["  modified:  mod.txt"], [_RESTORE + "mod.txt"]),
                 ([], ["mod.txt"], []), id="modified_only"),
    pytest.param([], [_NEW], None,
                 _listing(["  untracked: new.txt"], ["  {git} clean -f -- new.txt"]),
                 (["new.txt"], [], []), id="untracked_file_only"),
    pytest.param([], [_GONE], None,
                 _listing(["  deleted:   gone.txt"], [_RESTORE + "gone.txt"]),
                 ([], [], ["gone.txt"]), id="deleted_only"),
    pytest.param([], [_MOD, _NEW, _GONE], None,
                 _listing(["  untracked: new.txt", "  modified:  mod.txt", "  deleted:   gone.txt"],
                          [_RESTORE + "mod.txt gone.txt", "  {git} clean -f -- new.txt"]),
                 (["new.txt"], ["mod.txt"], ["gone.txt"]), id="modified_untracked_deleted"),
    pytest.param([], [_NEWDIR], None,
                 _listing(["  untracked: newdir/"], ["  {git} clean -fd -- newdir/"]),
                 (["newdir/"], [], []), id="untracked_directory_only"),
    pytest.param([], [_NEW, _NEWDIR], None,
                 _listing(["  untracked: new.txt", "  untracked: newdir/"], ["  {git} clean -fd -- new.txt newdir/"]),
                 (["new.txt", "newdir/"], [], []), id="untracked_file_and_directory"),
    pytest.param([], [("write", "staged.txt", "s\n"), ("git", "add", "staged.txt"), ("git", "rm", "gone.txt"),
                      ("git", "mv", "ren_old.txt", "ren_new.txt")], None,
                 _listing(["  added:     ren_new.txt", "  added:     staged.txt",
                           "  deleted:   gone.txt", "  deleted:   ren_old.txt"],
                          [_RESTORE + "gone.txt ren_old.txt ren_new.txt staged.txt"]),
                 (["ren_new.txt", "staged.txt"], [], ["gone.txt", "ren_old.txt"]), id="staged_add_delete_rename"),
    pytest.param([("write", "gxb.txt", "dirt\n")],
                 [("write", "g*b.txt", "x\n"), ("write", "sp ace.txt", "x\n"), ("write", "new file.txt", "n\n")], None,
                 _listing(["  untracked: 'new file.txt'", "  modified:  'g*b.txt'", "  modified:  'sp ace.txt'"],
                          [_RESTORE + "'g*b.txt' 'sp ace.txt'", "  {git} clean -f -- 'new file.txt'"]),
                 (["new file.txt"], ["g*b.txt", "sp ace.txt"], []), id="glob_and_space_names"),
    pytest.param([("write", "README.md", "dirt\n"), ("write", "pre.txt", "p\n")], [_MOD, _NEW], None,
                 _listing(["  untracked: new.txt", "  modified:  mod.txt"],
                          [_RESTORE + "mod.txt", "  {git} clean -f -- new.txt"]),
                 (["new.txt"], ["mod.txt"], []), id="pre_existing_dirt_is_not_listed"),
    pytest.param([], [], None, ["No changes left in the working tree."], ([], [], []), id="clean_tree"),
    pytest.param([("write", "README.md", "dirt\n")], [], None, ["No changes left in the working tree."],
                 ([], [], []), id="clean_tree_with_pre_existing_dirt"),
    pytest.param([], [_MOD], "missing", _UNDETERMINED, None, id="baseline_missing"),
    pytest.param([], [_MOD], "{not json", _UNDETERMINED, None, id="baseline_corrupt"),
    pytest.param([], [_MOD], "", _UNDETERMINED, None, id="baseline_empty"),
    pytest.param([], [_MOD], b'{"head": "\xff\xfe"}', _UNDETERMINED, None, id="baseline_not_utf8"),
    pytest.param([], [_MOD, ("corrupt_index",)], None, _UNDETERMINED, None, id="git_status_fails"),
    pytest.param([], [_MOD], "dir", _NOT_LISTED, None, id="listing_fails_baseline_is_a_directory"),
])


@_LEFTOVER_CASES
def test_reject_text_lists_leftover_changes_and_prints_working_discard_commands(
    tmp_path: Path, capsys, pre, ops, baseline, tail, leftover
):
    """Exact layout after the Terminal state line; the printed commands, run as printed, undo exactly the task."""
    s = _reject_scenario(tmp_path, capsys, pre, ops, baseline, as_json=False)
    lines = s.out.splitlines()
    terminal = lines.index("Terminal state:     FAILED (Rejected)")
    assert lines[terminal + 1] == "=" * 60
    git = f"git -C {shlex.quote(str(s.repo.resolve()))} --literal-pathspecs"
    assert lines[terminal + 2:] == [t.format(git=git) for t in tail]
    commands = [shlex.split(line) for line in lines if line.startswith("  git ")]
    for argv in commands:
        subprocess.run(argv, check=True, capture_output=True, env=sanitized_git_env())
    if commands:
        assert _tree_state(s.repo) == s.pre_task


@_LEFTOVER_CASES
def test_reject_json_keeps_existing_output_and_adds_leftover_changes(
    tmp_path: Path, capsys, pre, ops, baseline, tail, leftover
):
    """The recorded decision prints byte-for-byte as before; one trailing key carries the listing."""
    s = _reject_scenario(tmp_path, capsys, pre, ops, baseline, as_json=True)
    recorded = HumanDecisionRecord.load_from_file(str(s.run_dir / "human_decision.json")).to_json()
    assert s.out.startswith(recorded[:-2] + ',\n  "leftover_changes": ')
    added, modified, deleted = leftover or ([], [], [])
    assert json.loads(s.out)["leftover_changes"] == {
        "files_added": added, "files_modified": modified, "files_deleted": deleted,
        "determined": leftover is not None,
    }


def _setup_closed_task(tmp_path: Path, state: str, prior_decision: str | None):
    _init_git_repo(tmp_path)
    ledger = EvidenceLedger(str(tmp_path / "ledger.jsonl"))
    task_id = "TASK-COMPLETE" if state == "complete" else "TASK-CLOSED"
    run_dir = _create_awaiting_human_task_run(tmp_path, task_id)
    existing = None
    if prior_decision == "rejected" and state != "complete":
        existing = HumanLifecycleManager.reject(tmp_path, task_id, reason="Original reason", ledger=ledger)
    elif prior_decision == "approved":
        existing = HumanLifecycleManager.approve(tmp_path, task_id, reason="Approved earlier", ledger=ledger)

    spec = TaskSpec.load_from_file(run_dir / "task.yaml")
    if spec.current_state != state:
        spec.transition_to(state, f"Task {state}")
        spec.save_to_file(run_dir / "task.yaml")
    if prior_decision == "rejected" and state == "complete":
        existing = HumanDecisionRecord(task_id=task_id, decision="rejected", reason="Original reason")
        existing.save_to_file(run_dir / "human_decision.json")
    assert (run_dir / "human_decision.json").exists() == (prior_decision is not None)
    return run_dir, ledger, existing


def _decision_snapshot(run_dir: Path, ledger: EvidenceLedger):
    """Include absent files, checkpoint updates, and the ledger bytes and entry count."""
    files = {p.relative_to(run_dir): p.read_bytes() for p in run_dir.rglob("*") if p.is_file()}
    ledger_bytes = ledger.ledger_file.read_bytes() if ledger.ledger_file.is_file() else None
    return files, ledger_bytes, len(ledger.get_task_entries(run_dir.name))


def _reject_argv(
    tmp_path: Path, run_dir: Path, ledger: EvidenceLedger, reason: str, as_json: bool
) -> list[str]:
    argv = [
        "reject",
        run_dir.name,
        "--repo",
        str(tmp_path),
        "--ledger-file",
        str(ledger.ledger_file),
        "--reason",
        reason,
    ]
    if as_json:
        argv.append("--json")
    return argv


@pytest.mark.parametrize("state, prior_decision, reason", [
    ("failed", "rejected", "Different reason"),
    ("failed", "rejected", "Original reason"),
    ("failed", "rejected", None),
    ("failed", None, "New reason"),
    ("cancelled", None, "New reason"),
    ("cancelled", "rejected", "Different reason"),
])
def test_reject_on_closed_task_is_noop(tmp_path: Path, state, prior_decision, reason):
    run_dir, ledger, existing = _setup_closed_task(tmp_path, state, prior_decision)
    before = _decision_snapshot(run_dir, ledger)

    with pytest.raises(human_boundary.HumanLifecycleError) as exc:
        HumanLifecycleManager.reject(tmp_path, run_dir.name, reason=reason, ledger=ledger)

    assert isinstance(exc.value, human_boundary.TaskAlreadyClosedError)
    assert exc.value.task_id == run_dir.name
    assert exc.value.state == state
    assert exc.value.existing == existing
    assert _decision_snapshot(run_dir, ledger) == before


@pytest.mark.parametrize("state", ["failed", "cancelled"])
@pytest.mark.parametrize("prior_decision", [None, "rejected"])
@pytest.mark.parametrize("as_json", [False, True], ids=["text", "json"])
def test_cli_reject_on_closed_task_reports_already_closed(tmp_path: Path, capsys, state, prior_decision, as_json):
    run_dir, ledger, existing = _setup_closed_task(tmp_path, state, prior_decision)
    before = _decision_snapshot(run_dir, ledger)
    argv = _reject_argv(tmp_path, run_dir, ledger, "Different reason", as_json)

    assert cmd_reject(build_parser().parse_args(argv)) == 0

    out, err = capsys.readouterr()
    assert err == ""
    assert "INTERNAL_ERROR" not in out
    assert _decision_snapshot(run_dir, ledger) == before
    if as_json:
        recorded = existing.to_dict() if existing else {}
        assert json.loads(out) == {**recorded, "task_id": run_dir.name, "already_closed": True, "state": state}
    else:
        assert f"HOWLPLANE — TASK ALREADY CLOSED: {run_dir.name}" in out
        assert f"State:              {state.upper()}" in out
        assert "Nothing was changed." in out
        assert "Terminal state:" not in out
        assert "working tree" not in out
        if existing:
            assert "Recorded decision:  REJECTED" in out
            assert f"Timestamp:          {existing.timestamp}" in out
        else:
            assert "Recorded decision:  none recorded" in out


@pytest.mark.parametrize("state", ["failed", "cancelled", "complete"])
def test_reject_on_approved_then_closed_task_still_fails_closed(tmp_path: Path, state):
    run_dir, ledger, _ = _setup_closed_task(tmp_path, state, "approved")
    before = _decision_snapshot(run_dir, ledger)

    with pytest.raises(ContradictoryDecisionError, match="previously APPROVED"):
        HumanLifecycleManager.reject(tmp_path, run_dir.name, reason="Late reject", ledger=ledger)

    assert _decision_snapshot(run_dir, ledger) == before


@pytest.mark.parametrize("prior_decision, reason", [
    (None, "Late reject"),
    ("rejected", None),
    ("rejected", "Original reason"),
    ("rejected", "Different reason"),
])
def test_reject_on_complete_task_raises_invalid_state_without_writes(tmp_path: Path, prior_decision, reason):
    run_dir, ledger, _ = _setup_closed_task(tmp_path, "complete", prior_decision)
    before = _decision_snapshot(run_dir, ledger)

    with pytest.raises(InvalidTaskStateError, match="already COMPLETE and cannot be rejected"):
        HumanLifecycleManager.reject(tmp_path, run_dir.name, reason=reason, ledger=ledger)

    assert (run_dir / "human_decision.json").exists() == (prior_decision is not None)
    assert _decision_snapshot(run_dir, ledger) == before


@pytest.mark.parametrize("as_json", [False, True], ids=["text", "json"])
def test_cli_reject_on_complete_task_returns_invalid_task_state(tmp_path: Path, monkeypatch, capsys, as_json):
    monkeypatch.delenv("HOWLPLANE_WORKSPACE_TRUST", raising=False)
    run_dir, ledger, _ = _setup_closed_task(tmp_path, "complete", None)
    before = _decision_snapshot(run_dir, ledger)
    argv = _reject_argv(tmp_path, run_dir, ledger, "Late reject", as_json)

    assert cli.main(argv) == 1

    out, err = capsys.readouterr()
    assert out == ""
    assert "INTERNAL_ERROR" not in err
    assert not (run_dir / "human_decision.json").exists()
    assert _decision_snapshot(run_dir, ledger) == before
    expected_msg = f"Task '{run_dir.name}' is already COMPLETE and cannot be rejected."
    if as_json:
        payload = json.loads(err)
        assert payload["schema"] == "howlplane.error/v1"
        assert payload["code"] == "INVALID_TASK_STATE"
        assert expected_msg in payload["message"]
        assert payload["retry_safe"] == "NEVER_AUTO_RETRY"
        assert "diagnostic_id" not in payload
    else:
        assert "Code: INVALID_TASK_STATE" in err
        assert expected_msg in err

@pytest.mark.parametrize("outcome", ["success", "refused", "unavailable", "exception", "unconfirmed", "interrupted"])
def test_required_approval_relay(tmp_path, monkeypatch, capsys, outcome):
    from howlplane.control_plane.executor import HowlChangeOpsExecutor

    _init_git_repo(tmp_path)
    run_dir = _create_awaiting_human_task_run(tmp_path, "TASK-F3")
    with (run_dir / "decision_packet.md").open("a") as packet:
        packet.write("ChangeOps Decision ID: `decision-f3`\n")
    ledger = EvidenceLedger(str(tmp_path / "ledger.jsonl"))
    calls = []

    def relay(*args, **kwargs):
        calls.append(kwargs)
        if outcome == "exception":
            raise RuntimeError("private credential")
        if outcome == "interrupted":
            raise KeyboardInterrupt
        return outcome == "success", ("APPROVAL_KEY_MISSING: approval key unavailable"
                                      if outcome == "refused" else "private credential")

    monkeypatch.setattr(HowlChangeOpsExecutor, "is_available", lambda self: outcome != "unavailable")
    monkeypatch.setattr(HowlChangeOpsExecutor, "approve", relay)
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)
    args = ["approve", "TASK-F3", "--repo", str(tmp_path), "--ledger-file", str(ledger.ledger_file)]
    if outcome != "unconfirmed":
        args.append("--owner-confirmed")
    opts = build_parser().parse_args(args)
    if outcome == "interrupted":
        with pytest.raises(KeyboardInterrupt):
            cmd_approve(opts)
    else:
        assert cmd_approve(opts) == (0 if outcome == "success" else 1)
    output = capsys.readouterr().out
    record = HumanLifecycleManager.load_decision(run_dir)
    assert record.authorization_guarantee == "cooperative_confirmation_only"
    assert (record.decision == "approved") == (outcome == "success")
    assert ("TASK AUTHORIZED" in output) == (outcome == "success")
    assert "private credential" not in output + record.to_json()
    assert bool(calls) == (outcome not in ("unconfirmed", "unavailable"))
    entries = ledger.get_task_entries("TASK-F3")
    relay_entries = [entry for entry in entries if entry.action == "human_decision"]
    assert relay_entries[-1].metadata["relay_status"] == record.relay_status
    assert relay_entries[-1].metadata["relay_error"] == record.relay_error
    assert any(entry.action == "human_approval" for entry in entries) == (outcome == "success")
    assert "private credential" not in ledger.ledger_file.read_text()
    if outcome == "success":
        assert cmd_approve(opts) == 0
        assert len(calls) == 1
    else:
        with pytest.raises(ApprovalRequiredError):
            HumanLifecycleManager.resume(tmp_path, "TASK-F3", ledger=ledger)
        monkeypatch.setattr(HowlChangeOpsExecutor, "is_available", lambda self: True)
        monkeypatch.setattr(HowlChangeOpsExecutor, "approve", lambda *a, **kw: (True, "confirmed"))
        opts.owner_confirmed = True
        if outcome in ("interrupted", "exception"):
            with pytest.raises(ApprovalRequiredError, match="reconciliation required"):
                HumanLifecycleManager.approve(tmp_path, "TASK-F3", owner_confirmed=True, ledger=ledger)
        else:
            assert cmd_approve(opts) == 0
            assert HumanLifecycleManager.load_decision(run_dir).decision == "approved"


def test_terminal_without_affirmative_confirmation_does_not_approve(tmp_path, monkeypatch, capsys):
    _init_git_repo(tmp_path)
    run_dir = _create_awaiting_human_task_run(tmp_path, "TASK-TTY")
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda _: "no")
    opts = build_parser().parse_args(["approve", "TASK-TTY", "--repo", str(tmp_path),
                                     "--ledger-file", str(tmp_path / "ledger.jsonl")])
    assert cmd_approve(opts) == 1
    assert HumanLifecycleManager.load_decision(run_dir) is None
    assert "TASK AUTHORIZED" not in capsys.readouterr().out

@pytest.mark.parametrize("failure_at", ["before_relay", "after_relay"])
def test_relay_audit_failure_keeps_approval_pending(tmp_path, monkeypatch, failure_at):
    from howlplane.control_plane.executor import HowlChangeOpsExecutor

    _init_git_repo(tmp_path)
    run_dir = _create_awaiting_human_task_run(tmp_path, "TASK-AUDIT")
    with (run_dir / "decision_packet.md").open("a") as packet:
        packet.write("ChangeOps Decision ID: `decision-audit`\n")
    ledger = EvidenceLedger(str(tmp_path / "ledger.jsonl"))
    append = ledger.append_entry
    calls = []
    monkeypatch.setattr(HowlChangeOpsExecutor, "is_available", lambda self: True)

    def relay(*args, **kwargs):
        calls.append(True)
        return True, "confirmed"

    def fail_audit(entry):
        if entry.action == "human_decision" and (
            (failure_at == "before_relay" and entry.result == "pending")
            or (failure_at == "after_relay" and entry.result == "succeeded")
        ):
            raise OSError("audit unavailable")
        append(entry)

    monkeypatch.setattr(HowlChangeOpsExecutor, "approve", relay)
    monkeypatch.setattr(ledger, "append_entry", fail_audit)
    with pytest.raises(OSError, match="audit unavailable"):
        HumanLifecycleManager.approve(tmp_path, "TASK-AUDIT", ledger=ledger, owner_confirmed=True)
    assert len(calls) == (failure_at == "after_relay")
    assert HumanLifecycleManager.load_decision(run_dir).decision == "pending"
    with pytest.raises(ApprovalRequiredError):
        HumanLifecycleManager.resume(tmp_path, "TASK-AUDIT")
    monkeypatch.setattr(ledger, "append_entry", append)
    if failure_at == "after_relay":
        with pytest.raises(ApprovalRequiredError, match="reconciliation required"):
            HumanLifecycleManager.approve(tmp_path, "TASK-AUDIT", ledger=ledger, owner_confirmed=True)
        assert calls == [True]
    else:
        assert HumanLifecycleManager.approve(
            tmp_path, "TASK-AUDIT", ledger=ledger, owner_confirmed=True
        ).decision == "approved"


def test_relay_cannot_authorize_replaced_packet(tmp_path, monkeypatch):
    from howlplane.control_plane.executor import HowlChangeOpsExecutor

    _init_git_repo(tmp_path)
    run_dir = _create_awaiting_human_task_run(tmp_path, "TASK-DRIFT-RELAY")
    packet = run_dir / "decision_packet.md"
    with packet.open("a") as stream:
        stream.write("ChangeOps Decision ID: `decision-drift`\n")

    def relay(*args, **kwargs):
        packet.write_text("ChangeOps Decision ID: `other-decision`\n")
        return True, "confirmed"

    monkeypatch.setattr(HowlChangeOpsExecutor, "is_available", lambda self: True)
    monkeypatch.setattr(HowlChangeOpsExecutor, "approve", relay)
    ledger = EvidenceLedger(str(tmp_path / "ledger.jsonl"))
    record = HumanLifecycleManager.approve(
        tmp_path, "TASK-DRIFT-RELAY", ledger=ledger, owner_confirmed=True
    )
    assert record.decision == "pending" and record.relay_status == "stale"
    with pytest.raises(ApprovalRequiredError, match="reconciliation required"):
        HumanLifecycleManager.approve(
            tmp_path, "TASK-DRIFT-RELAY", ledger=ledger, owner_confirmed=True
        )

def test_required_relay_cannot_run_without_audit_ledger(tmp_path, monkeypatch):
    from howlplane.control_plane.executor import HowlChangeOpsExecutor

    _init_git_repo(tmp_path)
    run_dir = _create_awaiting_human_task_run(tmp_path, "TASK-NO-LEDGER")
    with (run_dir / "decision_packet.md").open("a") as packet:
        packet.write("ChangeOps Decision ID: `decision-audit`\n")

    def forbidden(*args, **kwargs):
        pytest.fail("relay must not run without an audit ledger")

    monkeypatch.setattr(HowlChangeOpsExecutor, "approve", forbidden)
    record = HumanLifecycleManager.approve(tmp_path, "TASK-NO-LEDGER", owner_confirmed=True)
    assert record.relay_status == "audit_unavailable" and record.decision == "pending"
    with pytest.raises(ApprovalRequiredError):
        HumanLifecycleManager.resume(tmp_path, "TASK-NO-LEDGER")

@pytest.mark.parametrize("mutation", ["delete", "replace"])
def test_required_packet_binding_prevents_missing_or_changed_first_relay(tmp_path, monkeypatch, mutation):
    from howlplane.control_plane.human_boundary import HumanDecisionPacket
    from howlplane.control_plane.executor import HowlChangeOpsExecutor

    _init_git_repo(tmp_path)
    run_dir = _create_awaiting_human_task_run(tmp_path, "TASK-BINDING")
    spec = HumanLifecycleManager.load_task_spec(run_dir)
    packet = HumanDecisionPacket(
        task_id=spec.task_id, objective=spec.objective, change_summary="Fixture",
        boundary_triggers=spec.human_approval_requirements, evidence=[], risks=[],
        review_findings_summary={}, verification_status="unverified", recommended_action="review",
        executor_id="howlchangeops", changeops_decision_id="decision-linked",
    )
    packet.persist(run_dir, spec)
    artifact = run_dir / "decision_packet.md"
    if mutation == "delete":
        artifact.unlink()
    else:
        artifact.write_text(artifact.read_text().replace("decision-linked", "decision-other"))
    monkeypatch.setattr(HowlChangeOpsExecutor, "approve", lambda *a, **kw: pytest.fail("must not relay"))
    with pytest.raises(StaleApprovalError, match="packet"):
        HumanLifecycleManager.approve(tmp_path, spec.task_id, owner_confirmed=True,
                                      ledger=EvidenceLedger(str(tmp_path / "ledger.jsonl")))
    assert HumanLifecycleManager.load_decision(run_dir) is None


def test_unconfirmed_relay_can_be_rejected_without_a_reason(tmp_path):
    _init_git_repo(tmp_path)
    run_dir = _create_awaiting_human_task_run(tmp_path, "TASK-REFUSAL")
    with (run_dir / "decision_packet.md").open("a") as packet:
        packet.write("ChangeOps Decision ID: `decision-f3`\n")
    ledger = EvidenceLedger(str(tmp_path / "ledger.jsonl"))
    pending = HumanLifecycleManager.approve(tmp_path, "TASK-REFUSAL", ledger=ledger)
    assert pending.relay_status == "unconfirmed"
    rejected = HumanLifecycleManager.reject(tmp_path, "TASK-REFUSAL", ledger=ledger)
    assert rejected.decision == "rejected"
    assert HumanLifecycleManager.load_task_spec(run_dir).current_state == "failed"
    with pytest.raises(ContradictoryDecisionError):
        HumanLifecycleManager.approve(tmp_path, "TASK-REFUSAL", owner_confirmed=True, ledger=ledger)


def test_interrupted_native_approval_cannot_be_replayed_if_artifact_exists(tmp_path, monkeypatch):
    from howlplane.control_plane.executor import HowlChangeOpsExecutor

    _init_git_repo(tmp_path)
    run_dir = _create_awaiting_human_task_run(tmp_path, "TASK-AMBIGUOUS")
    with (run_dir / "decision_packet.md").open("a") as packet:
        packet.write("ChangeOps Decision ID: `decision-ambiguous`\n")
    artifact = tmp_path / ".howlchangeops" / "approvals" / "decision-ambiguous.json"
    calls = []
    def relay(*args, **kwargs):
        calls.append(True)
        artifact.parent.mkdir(parents=True, exist_ok=True)
        artifact.write_text("{}")
        raise KeyboardInterrupt
    monkeypatch.setattr(HowlChangeOpsExecutor, "is_available", lambda self: True)
    monkeypatch.setattr(HowlChangeOpsExecutor, "approve", relay)
    ledger = EvidenceLedger(str(tmp_path / "ledger.jsonl"))
    with pytest.raises(KeyboardInterrupt):
        HumanLifecycleManager.approve(tmp_path, "TASK-AMBIGUOUS", owner_confirmed=True, ledger=ledger)
    original = (run_dir / "human_decision.json").read_bytes()
    for confirmed in (False, True, False, True):
        with pytest.raises(ApprovalRequiredError, match="reconciliation required"):
            HumanLifecycleManager.approve(tmp_path, "TASK-AMBIGUOUS", owner_confirmed=confirmed, ledger=ledger)
        with pytest.raises(ApprovalRequiredError, match="reconciliation required"):
            HumanLifecycleManager.reject(tmp_path, "TASK-AMBIGUOUS", ledger=ledger)
        assert (run_dir / "human_decision.json").read_bytes() == original
    assert calls == [True]
    artifact.unlink()
    with pytest.raises(ApprovalRequiredError, match="reconciliation required"):
        HumanLifecycleManager.approve(tmp_path, "TASK-AMBIGUOUS", owner_confirmed=True, ledger=ledger)


@pytest.mark.parametrize("status,ambiguous", [
    ("unconfirmed", False), ("unavailable", False), ("audit_unavailable", False),
    ("failed", False), ("error", True), ("interrupted", True), ("pending", True),
])
def test_persisted_pending_rejection_semantics(tmp_path, status, ambiguous):
    _init_git_repo(tmp_path)
    run_dir = _create_awaiting_human_task_run(tmp_path, "TASK-PENDING")
    record = HumanDecisionRecord(task_id="TASK-PENDING", decision="pending",
                                 relay_status=status, relay_required=True,
                                 changeops_decision_id="decision-pending")
    record.save_to_file(run_dir / "human_decision.json")
    original = (run_dir / "human_decision.json").read_bytes()
    ledger = EvidenceLedger(str(tmp_path / "ledger.jsonl"))
    if ambiguous:
        for _ in range(2):
            with pytest.raises(ApprovalRequiredError, match="reconciliation required"):
                HumanLifecycleManager.reject(tmp_path, "TASK-PENDING", ledger=ledger)
            assert (run_dir / "human_decision.json").read_bytes() == original
    else:
        rejected = HumanLifecycleManager.reject(tmp_path, "TASK-PENDING", ledger=ledger)
        assert rejected.decision == "rejected"
        assert rejected.relay_status == status
        assert not HumanLifecycleManager.approval_effective(rejected)
        assert TaskSpec.load_from_file(str(run_dir / "task.yaml")).current_state == "failed"
        assert any(entry.action == "human_rejection" for entry in ledger.get_task_entries(run_dir.name))
        with pytest.raises(ContradictoryDecisionError):
            HumanLifecycleManager.approve(tmp_path, run_dir.name)


def test_repeated_approval_is_stale_after_repository_change(tmp_path):
    _init_git_repo(tmp_path)
    _create_awaiting_human_task_run(tmp_path, "TASK-REPEAT-DRIFT")
    HumanLifecycleManager.approve(tmp_path, "TASK-REPEAT-DRIFT")
    (tmp_path / "app.py").write_text("new code")
    with pytest.raises(StaleApprovalError, match="no longer matches"):
        HumanLifecycleManager.approve(tmp_path, "TASK-REPEAT-DRIFT")
    with pytest.raises(StaleApprovalError, match="no longer matches"):
        HumanLifecycleManager.approve(tmp_path, "TASK-REPEAT-DRIFT", reason="different reason")


def test_interactive_json_approval_keeps_confirmation_prompt_off_stdout(tmp_path, monkeypatch, capsys):
    _init_git_repo(tmp_path)
    _create_awaiting_human_task_run(tmp_path, "TASK-JSON-TTY")
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda _: "yes")
    opts = build_parser().parse_args([
        "approve", "TASK-JSON-TTY", "--repo", str(tmp_path), "--json",
        "--ledger-file", str(tmp_path / "ledger.jsonl"),
    ])
    assert cmd_approve(opts) == 0
    captured = capsys.readouterr()
    assert json.loads(captured.out)["decision"] == "approved"
    assert "Confirm approval" in captured.err


@pytest.mark.parametrize("message", [
    "HowlChangeOps approve printed no howl.result/v1 envelope (exit 0)",
    "HowlChangeOps approval artifact unavailable",
    "HowlChangeOps did not confirm approval",
])
def test_indeterminate_native_failure_remains_ambiguous(tmp_path, monkeypatch, message):
    from howlplane.control_plane.executor import HowlChangeOpsExecutor

    _init_git_repo(tmp_path)
    run_dir = _create_awaiting_human_task_run(tmp_path, "TASK-UNKNOWN-RELAY")
    with (run_dir / "decision_packet.md").open("a") as packet:
        packet.write("ChangeOps Decision ID: `decision-unknown`\n")
    ledger = EvidenceLedger(str(tmp_path / "ledger.jsonl"))
    monkeypatch.setattr(HowlChangeOpsExecutor, "is_available", lambda self: True)
    monkeypatch.setattr(HowlChangeOpsExecutor, "approve", lambda *a, **kw: (False, message))
    HumanLifecycleManager.approve(tmp_path, run_dir.name, owner_confirmed=True, ledger=ledger)
    assert HumanLifecycleManager.load_decision(run_dir).reconciliation_required
    for operation in (HumanLifecycleManager.approve, HumanLifecycleManager.reject):
        with pytest.raises(ApprovalRequiredError, match="reconciliation required"):
            operation(tmp_path, run_dir.name, ledger=ledger)


@pytest.mark.parametrize("failure", ["state", "audit"])
def test_rejection_retry_repairs_persisted_state_and_audit(tmp_path, monkeypatch, failure):
    _init_git_repo(tmp_path)
    run_dir = _create_awaiting_human_task_run(tmp_path, "TASK-REJECT-RECOVERY")
    ledger = EvidenceLedger(str(tmp_path / "ledger.jsonl"))
    def fail_save(self, path):
        raise OSError("state write failed")
    def fail_append(entry):
        raise OSError("audit write failed")
    with monkeypatch.context() as patch:
        if failure == "state":
            patch.setattr(TaskSpec, "save_to_file", fail_save)
        else:
            patch.setattr(ledger, "append_entry", fail_append)
        with pytest.raises(OSError):
            HumanLifecycleManager.reject(tmp_path, run_dir.name, ledger=ledger, reason="original refusal")
    assert HumanLifecycleManager.load_decision(run_dir).decision == "rejected"
    with pytest.raises(ContradictoryDecisionError):
        HumanLifecycleManager.approve(tmp_path, run_dir.name)
    record = HumanLifecycleManager.reject(tmp_path, run_dir.name, ledger=ledger, reason="replacement")
    assert record.reason == "original refusal"
    assert not record.rejection_audit_pending
    assert TaskSpec.load_from_file(str(run_dir / "task.yaml")).current_state == "failed"
    assert len([entry for entry in ledger.get_task_entries(run_dir.name) if entry.action == "human_rejection"]) == 1


def test_inaccessible_native_approval_cannot_be_treated_as_absent(tmp_path, monkeypatch):
    from howlplane.control_plane.executor import HowlChangeOpsExecutor

    _init_git_repo(tmp_path)
    run_dir = _create_awaiting_human_task_run(tmp_path, "TASK-UNREADABLE-APPROVAL")
    with (run_dir / "decision_packet.md").open("a") as packet:
        packet.write("ChangeOps Decision ID: `decision-unreadable`\n")
    ledger = EvidenceLedger(str(tmp_path / "ledger.jsonl"))
    native = tmp_path / ".howlchangeops" / "approvals" / "decision-unreadable.json"
    lstat = Path.lstat
    def denied(path, *args, **kwargs):
        if path == native:
            raise PermissionError("private filesystem detail")
        return lstat(path, *args, **kwargs)
    monkeypatch.setattr(HowlChangeOpsExecutor, "is_available", lambda self: True)
    monkeypatch.setattr(HowlChangeOpsExecutor, "approve",
                        lambda *a, **kw: (False, "APPROVAL_KEY_MISSING: approval key unavailable"))
    with monkeypatch.context() as patch:
        patch.setattr(Path, "lstat", denied)
        pending = HumanLifecycleManager.approve(tmp_path, run_dir.name, owner_confirmed=True, ledger=ledger)
        assert pending.reconciliation_required
    for action in (HumanLifecycleManager.approve, HumanLifecycleManager.reject):
        with pytest.raises(ApprovalRequiredError, match="reconciliation required"):
            action(tmp_path, run_dir.name, ledger=ledger)


def test_rejection_audit_retry_requires_successful_sync(tmp_path, monkeypatch):
    import os

    _init_git_repo(tmp_path)
    run_dir = _create_awaiting_human_task_run(tmp_path, "TASK-REJECT-SYNC")
    ledger = EvidenceLedger(str(tmp_path / "ledger.jsonl"))
    fsync = os.fsync
    def fail_ledger_sync(fd):
        target = Path(os.readlink(f"/proc/self/fd/{fd}"))
        if target == ledger.ledger_file:
            raise OSError("audit sync failed")
        return fsync(fd)
    if not Path("/proc/self/fd").is_dir():
        pytest.skip("requires Linux file descriptor inspection")
    with monkeypatch.context() as patch:
        patch.setattr(os, "fsync", fail_ledger_sync)
        for _ in range(2):
            with pytest.raises(OSError, match="audit sync failed"):
                HumanLifecycleManager.reject(tmp_path, run_dir.name, ledger=ledger)
            assert HumanLifecycleManager.load_decision(run_dir).rejection_audit_pending
    record = HumanLifecycleManager.reject(tmp_path, run_dir.name, ledger=ledger)
    assert not record.rejection_audit_pending
    assert len([entry for entry in ledger.get_task_entries(run_dir.name) if entry.action == "human_rejection"]) == 1
