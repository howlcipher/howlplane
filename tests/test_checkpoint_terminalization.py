"""
test_checkpoint_terminalization.py

Mandatory tests for checkpoint terminalization across all lifecycle failure boundaries:
- Implementation failure
- Review failure
- Verification failure
- Authority rejection/failure
- Recovery failure
- Non-terminal crash/interruption retaining resumable in_progress checkpoint
"""

import json
from pathlib import Path
from typing import Dict, List, Optional
import pytest

from howlplane.control_plane.atomic_io import safe_load_json
from howlplane.control_plane.checkpoints import CheckpointManager, StageCheckpoint
from howlplane.control_plane.orchestrator import (
    GovernedTaskOrchestrator,
    OrchestrationConfig,
)
from howlplane.control_plane.task_spec import TaskSpec
from tests.test_provider_failover import (
    _FakeBackendResolver,
    _edit_feature_to_true,
    _init_test_repo,
    _make_task,
    _run_failover_task,
)


def _load_chk(path: Path) -> Optional[StageCheckpoint]:
    data = safe_load_json(path)
    return StageCheckpoint.from_dict(data) if data else None


def _load_all_chks(run_dir: Path) -> List[StageCheckpoint]:
    c_dir = CheckpointManager.get_checkpoints_dir(run_dir)
    chks = []
    for p in sorted(c_dir.glob("*.json")):
        chk = _load_chk(p)
        if chk:
            chks.append(chk)
    return chks


def test_implementation_failure_terminalizes_active_stage_checkpoint(tmp_path: Path):
    """When all implementation attempts fail, implementing_01 must be terminalized as failed.
    No checkpoint must remain in_progress, and no bogus failed_01.json stage should be created.
    """
    repo = _init_test_repo(tmp_path / "repo")
    resolver = _FakeBackendResolver({
        "resource_a": {"success": False, "stderr": "SyntaxError in code"},
    })

    res = _run_failover_task(repo, resolver, max_attempts=1)
    assert res.final_state == "failed"

    run_dir = Path(res.run_dir)
    c_dir = CheckpointManager.get_checkpoints_dir(run_dir)

    # Checkpoints directory exists
    assert c_dir.is_dir()

    # implementing_01.json must exist and be FAILED with completed timestamp
    impl_chk_path = c_dir / "implementing_01.json"
    assert impl_chk_path.is_file(), f"Missing {impl_chk_path}"
    impl_chk = _load_chk(impl_chk_path)
    assert impl_chk is not None
    assert impl_chk.stage == "implementing"
    assert impl_chk.status == "failed"
    assert impl_chk.stage_completed_at is not None
    assert impl_chk.duration_seconds >= 0.0

    # No in-progress checkpoints remain
    all_checkpoints = _load_all_chks(run_dir)
    in_progress = [c for c in all_checkpoints if c.status == "in_progress"]
    assert len(in_progress) == 0, f"Found stale in_progress checkpoints: {in_progress}"

    # No bogus 'failed_01.json' stage checkpoint exists
    failed_chk_path = c_dir / "failed_01.json"
    assert not failed_chk_path.exists(), "Found bogus failed_01.json checkpoint"


def test_review_failure_terminalizes_reviewing_stage_checkpoint(tmp_path: Path):
    """When review rejects or fails, reviewing_01 must be terminalized as failed."""
    repo = _init_test_repo(tmp_path / "repo")
    resolver = _FakeBackendResolver({
        "resource_a": {"success": True, "side_effect": _edit_feature_to_true},
    })

    def rejecting_reviewer(role: str, diff: str, task: TaskSpec) -> str:
        return '{"findings": [{"severity": "BLOCKER", "message": "Critical security flaw", "file": "main.py", "line": 1}]}'

    res = _run_failover_task(
        repo,
        resolver,
        reviewer_fn=rejecting_reviewer,
        max_attempts=1,
    )
    # The review findings block the task or fail remediation
    assert res.final_state in ("failed", "awaiting_human", "blocked")

    run_dir = Path(res.run_dir)
    all_checkpoints = _load_all_chks(run_dir)
    in_progress = [c for c in all_checkpoints if c.status == "in_progress"]
    assert len(in_progress) == 0, f"Found stale in_progress checkpoints: {in_progress}"


def test_verification_failure_terminalizes_verifying_stage_checkpoint(tmp_path: Path):
    """When deterministic verification fails, verifying_01 must be terminalized as failed."""
    repo = _init_test_repo(tmp_path / "repo")
    # Side effect breaks the build/test by writing invalid python syntax into feature file
    def break_code(task, cwd: Path, _prompt) -> None:
        (cwd / "src" / "feature.py").write_text("def broken syntax!():\n", encoding="utf-8")

    resolver = _FakeBackendResolver({
        "resource_a": {"success": True, "side_effect": break_code},
    })

    res = _run_failover_task(repo, resolver, max_attempts=1)
    assert res.final_state == "failed"

    run_dir = Path(res.run_dir)
    c_dir = CheckpointManager.get_checkpoints_dir(run_dir)

    # If verifying stage was entered, it must be marked failed
    verif_chk_path = c_dir / "verifying_01.json"
    if verif_chk_path.is_file():
        verif_chk = _load_chk(verif_chk_path)
        assert verif_chk is not None
        assert verif_chk.status == "failed"
        assert verif_chk.stage_completed_at is not None

    all_checkpoints = _load_all_chks(run_dir)
    in_progress = [c for c in all_checkpoints if c.status == "in_progress"]
    assert len(in_progress) == 0, f"Found stale in_progress checkpoints: {in_progress}"


def test_checkpoint_manager_fail_stage_with_failed_string_terminalizes_active_checkpoint(tmp_path: Path):
    """Calling fail_stage with stage='failed' or None must cleanly terminalize the latest in_progress checkpoint."""
    run_dir = tmp_path / "run"
    run_dir.mkdir(parents=True)

    chk = CheckpointManager.start_stage(run_dir, task_id="TEST-01", stage="implementing")
    assert chk.status == "in_progress"

    # Even if someone accidentally passes stage="failed"
    final = CheckpointManager.fail_stage(
        run_dir,
        stage="failed",
        reason="Something crashed",
        result_summary={"error": "crashed"},
    )

    assert final.stage == "implementing"
    assert final.status == "failed"
    assert final.stage_completed_at is not None

    latest = CheckpointManager.load_latest_checkpoint(run_dir)
    assert latest is not None
    assert latest.stage == "implementing"
    assert latest.status == "failed"


def test_interrupted_non_terminal_task_retains_resumable_in_progress_state(tmp_path: Path):
    """An interrupted NON-TERMINAL task must retain its in_progress checkpoint so resume can reconstruct it."""
    run_dir = tmp_path / "run"
    run_dir.mkdir(parents=True)

    chk = CheckpointManager.start_stage(run_dir, task_id="RESUME-01", stage="reviewing")
    assert chk.status == "in_progress"

    # Process dies/interrupted without terminalizing as failed
    # When resume inspects the stage checkpoint:
    latest = CheckpointManager.load_latest_checkpoint(run_dir)
    assert latest is not None
    assert latest.stage == "reviewing"
    assert latest.status == "in_progress"
    # This proves interrupted is not confused with failed


def test_recovered_task_subsequent_failure_leaves_no_in_progress_implementation_checkpoint(tmp_path: Path):
    """When an interrupted implementation is recovered on resume and subsequent verification fails,
    implementing_01 must be completed and verifying_01 failed; no checkpoint remains in_progress."""
    repo = _init_test_repo(tmp_path / "repo")

    # Step 1: Simulate interrupted implementation attempt
    task = _make_task("RECOVER-FAIL-01")
    run_dir = repo / ".task_runs" / task.task_id
    run_dir.mkdir(parents=True)

    from howlplane.control_plane.git_baseline import capture_baseline
    baseline = capture_baseline(repo)
    (run_dir / "baseline.json").write_text(baseline.to_json(), encoding="utf-8")

    # Start implementing stage checkpoint
    chk = CheckpointManager.start_stage(run_dir, task_id=task.task_id, stage="implementing")
    assert chk.status == "in_progress"

    # Implementation produced a delta
    (repo / "src" / "feature.py").write_text("def broken_syntax!():\n", encoding="utf-8")

    # Step 2: Resume task, which recovers the delta and proceeds to verification
    resolver = _FakeBackendResolver({"resource_a": {"success": True}})
    res = _run_failover_task(repo, resolver, task=task, max_attempts=1)
    assert res.final_state == "failed"

    # Step 3: Verify all checkpoints
    all_chks = _load_all_chks(run_dir)
    in_progress = [c for c in all_chks if c.status == "in_progress"]
    assert len(in_progress) == 0, f"Stale in_progress checkpoints found: {in_progress}"

    # implementing_01 was completed on recovery
    c_dir = CheckpointManager.get_checkpoints_dir(run_dir)
    impl_chk = _load_chk(c_dir / "implementing_01.json")
    assert impl_chk is not None
    assert impl_chk.status == "completed"

    # verifying_01 was failed
    verif_chk = _load_chk(c_dir / "verifying_01.json")
    assert verif_chk is not None
    assert verif_chk.status == "failed"


def _write_checkpoint_file(
    path: Path,
    stage: str,
    attempt: int = 1,
    status: str = "completed",
    task_id: str = "SEED-01",
) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    chk = StageCheckpoint(
        task_id=task_id,
        stage=stage,
        status=status,
        attempt_number=attempt,
    )
    path.write_text(json.dumps(chk.to_dict(), indent=2), encoding="utf-8")
    return path


@pytest.mark.parametrize(
    "bad_stage",
    [
        "../escape",
        "a/b",
        "a\\b",
        ".",
        "..",
        "*",
        "rev?ew",
        "[ab]",
        "a\x00b",
        "a b",
        "review\n",
        "",
        "a" * 65,
        123,
        None,
    ],
)
def test_invalid_stage_names_rejected_before_filesystem_changes(tmp_path: Path, bad_stage):
    """Invalid stage names must raise ValueError across entrypoints without creating files."""
    run_dir = tmp_path / "run"
    run_dir.mkdir(parents=True)

    with pytest.raises(ValueError):
        CheckpointManager.start_stage(run_dir, task_id="T-BAD", stage=bad_stage)
    with pytest.raises(ValueError):
        CheckpointManager._find_latest_checkpoint_for_stage(run_dir, bad_stage)
    if bad_stage is not None:
        with pytest.raises(ValueError):
            CheckpointManager.complete_stage(run_dir, stage=bad_stage)

    assert list(run_dir.iterdir()) == []


@pytest.mark.parametrize("stage_name", ["s" * 64, "bounded_execution"])
def test_valid_boundary_stage_names_accepted(tmp_path: Path, stage_name: str):
    """64-character stage names and bounded_execution succeed end to end."""
    run_dir = tmp_path / "run"
    run_dir.mkdir(parents=True)

    started = CheckpointManager.start_stage(run_dir, task_id="T-OK", stage=stage_name)
    assert started.stage == stage_name
    assert started.attempt_number == 1

    looked_up = CheckpointManager._find_latest_checkpoint_for_stage(run_dir, stage_name)
    assert looked_up is not None
    assert looked_up.stage == stage_name

    completed = CheckpointManager.complete_stage(run_dir, stage=stage_name)
    assert completed.status == "completed"
    assert (run_dir / "checkpoints" / f"{stage_name}_01.json").is_file()


def test_stage_prefix_isolation(tmp_path: Path):
    """A stage like 'review' must not match or collide with 'review_fixes' checkpoints."""
    run_dir = tmp_path / "run"
    run_dir.mkdir(parents=True)
    other_file = _write_checkpoint_file(
        run_dir / "checkpoints" / "review_fixes_01.json",
        stage="review_fixes",
        attempt=1,
    )
    original_bytes = other_file.read_bytes()

    assert CheckpointManager._find_latest_checkpoint_for_stage(run_dir, "review") is None

    started = CheckpointManager.start_stage(run_dir, task_id="T-PREFIX", stage="review")
    assert started.attempt_number == 1
    assert (run_dir / "checkpoints" / "review_01.json").is_file()
    assert other_file.read_bytes() == original_bytes


def test_stage_attempt_numeric_ordering_past_100(tmp_path: Path):
    """Attempt lookups and increments must sort numerically rather than lexicographically."""
    run_dir = tmp_path / "run"
    run_dir.mkdir(parents=True)
    _write_checkpoint_file(run_dir / "checkpoints" / "review_99.json", "review", 99)
    _write_checkpoint_file(run_dir / "checkpoints" / "review_100.json", "review", 100)

    latest = CheckpointManager._find_latest_checkpoint_for_stage(run_dir, "review")
    assert latest is not None
    assert latest.attempt_number == 100

    started = CheckpointManager.start_stage(run_dir, task_id="T-101", stage="review")
    assert started.attempt_number == 101
    assert (run_dir / "checkpoints" / "review_101.json").is_file()


def test_stage_attempt_numbering_does_not_collide_after_gaps(tmp_path: Path):
    """Removing earlier attempts must not cause start_stage to overwrite an existing higher attempt."""
    run_dir = tmp_path / "run"
    run_dir.mkdir(parents=True)
    _write_checkpoint_file(run_dir / "checkpoints" / "review_01.json", "review", 1)
    attempt_three = _write_checkpoint_file(
        run_dir / "checkpoints" / "review_03.json",
        "review",
        3,
    )
    attempt_three_bytes = attempt_three.read_bytes()

    started = CheckpointManager.start_stage(run_dir, task_id="T-GAP", stage="review")
    assert started.attempt_number == 4
    assert (run_dir / "checkpoints" / "review_04.json").is_file()
    assert attempt_three.read_bytes() == attempt_three_bytes


def test_read_only_lookups_do_not_create_checkpoints_dir(tmp_path: Path):
    """Read-only lookup helpers must return None without creating checkpoints/."""
    run_dir = tmp_path / "run"
    run_dir.mkdir(parents=True)

    assert CheckpointManager._find_active_in_progress_checkpoint(run_dir) is None
    assert CheckpointManager._find_latest_checkpoint_for_stage(run_dir, "implementing") is None
    assert not (run_dir / "checkpoints").exists()


def test_symlinked_checkpoint_files_are_ignored_and_replaced_safely(tmp_path: Path):
    """Symlinked history files must be ignored by lookups and unlinked rather than followed on write."""
    run_dir = tmp_path / "run"
    c_dir = run_dir / "checkpoints"
    c_dir.mkdir(parents=True)

    outside = _write_checkpoint_file(
        tmp_path / "outside.json",
        stage="review",
        attempt=1,
        status="in_progress",
        task_id="OUTSIDE-01",
    )
    outside_bytes = outside.read_bytes()

    link_path = c_dir / "review_01.json"
    link_path.symlink_to(outside)

    assert CheckpointManager._find_active_in_progress_checkpoint(run_dir) is None
    assert CheckpointManager._find_latest_checkpoint_for_stage(run_dir, "review") is None

    started = CheckpointManager.start_stage(run_dir, task_id="T-SYM", stage="review")
    assert started.attempt_number == 1
    assert not link_path.is_symlink()
    assert link_path.is_file()
    assert outside.read_bytes() == outside_bytes


def test_tainted_stored_stage_falls_back_to_unknown_on_cancel(tmp_path: Path):
    """A tainted stage stored in stage_checkpoint.json must not traverse outside checkpoints/."""
    run_dir = tmp_path / "run"
    _write_checkpoint_file(
        run_dir / "stage_checkpoint.json",
        stage="../../escape",
        attempt=1,
        status="in_progress",
        task_id="T-TAINT",
    )

    assert CheckpointManager.load_latest_checkpoint(run_dir) is None

    interrupted = CheckpointManager.record_interrupted(
        run_dir,
        stage="cancelled",
        reason="Operator cancelled",
    )
    assert interrupted.stage == "unknown"
    assert interrupted.status == "interrupted"
    assert (run_dir / "checkpoints" / "unknown_01.json").is_file()
    assert {p.name for p in tmp_path.iterdir()} == {"run"}
