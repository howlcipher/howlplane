#!/usr/bin/env python3
"""
checkpoints.py

Durable stage checkpoints for governed task orchestration.
Persists immutable records of stage boundaries, inputs, outputs,
repository fingerprints, and process metadata to enable safe crash recovery.
"""

from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import socket
import time
from typing import Any, Dict, List, Optional, Tuple, Union

from howlplane.control_plane.atomic_io import atomic_write_json, safe_load_json
from howlplane.control_plane.git_env import run_git_in_repo
from howlplane.control_plane.task_spec import DataClassSerializationMixin, VALID_TASK_STATES

CHECKPOINT_SCHEMA_VERSION = "howlplane.stage_checkpoint/v1"

VALID_STAGE_NAMES = VALID_TASK_STATES | {"bounded_execution"}

_STAGE_NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}", re.ASCII)


@dataclass
class StageCheckpoint(DataClassSerializationMixin):
    """Immutable durable checkpoint of a task lifecycle stage."""

    task_id: str
    stage: str
    status: str = "in_progress"  # "in_progress", "completed", "failed", "interrupted", "cancelled"
    attempt_number: int = 1
    stage_started_at: str = field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )
    stage_completed_at: Optional[str] = None
    duration_seconds: float = 0.0
    repository_fingerprint: Optional[Dict[str, Any]] = None
    agent_id: Optional[str] = None
    process_info: Optional[Dict[str, Any]] = None
    input_artifacts: List[str] = field(default_factory=list)
    output_artifacts: List[str] = field(default_factory=list)
    result_summary: Optional[Dict[str, Any]] = None
    metadata: Dict[str, Any] = field(default_factory=dict)
    schema: str = CHECKPOINT_SCHEMA_VERSION


def _validate_stage_name(stage: str) -> str:
    """Validates a checkpoint stage name for safe filename construction."""
    if not isinstance(stage, str) or not _STAGE_NAME_RE.fullmatch(stage):
        raise ValueError(
            f"Invalid checkpoint stage name: {stage!r}. "
            "Expected a string matching ^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$."
        )
    return stage


def _regular_json_files(c_dir: Path) -> List[Path]:
    """Lists regular, non-symlink .json files directly inside c_dir."""
    if not c_dir.is_dir():
        return []
    return [
        entry
        for entry in c_dir.iterdir()
        if entry.suffix == ".json" and not entry.is_symlink() and entry.is_file()
    ]


def _stage_checkpoint_files(c_dir: Path, stage: str) -> List[Tuple[int, Path]]:
    """Returns (attempt, path) tuples for exact stage history files, sorted numerically."""
    stage = _validate_stage_name(stage)
    pattern = re.compile(rf"{re.escape(stage)}_(\d+)\.json", re.ASCII)
    matched: List[Tuple[int, Path]] = []
    for path in _regular_json_files(c_dir):
        match = pattern.fullmatch(path.name)
        if match:
            matched.append((int(match.group(1)), path))
    matched.sort(key=lambda item: (item[0], item[1].name))
    return matched


def _load_checkpoint_file(path: Path) -> Optional[StageCheckpoint]:
    """Loads a checkpoint JSON file and validates its stored stage name."""
    try:
        data = safe_load_json(path)
        chk = StageCheckpoint.from_dict(data)
        _validate_stage_name(chk.stage)
        return chk
    except Exception:
        return None


def _write_history_checkpoint(c_dir: Path, checkpoint: StageCheckpoint) -> Path:
    """Writes a stage history checkpoint file without following a pre-existing symlink."""
    stage = _validate_stage_name(checkpoint.stage)
    history_path = c_dir / f"{stage}_{checkpoint.attempt_number:02d}.json"
    if history_path.is_symlink():
        history_path.unlink()
    return atomic_write_json(history_path, checkpoint.to_dict())


def compute_stage_repo_fingerprint(repo_path: Union[str, Path]) -> Dict[str, Any]:
    """Computes a lightweight repository fingerprint for stage checkpointing."""
    target = Path(repo_path).resolve()

    def _run(args):
        r = run_git_in_repo(target, args)
        return r.stdout if r.returncode == 0 else ""

    commit = _run(["rev-parse", "HEAD"]).strip()
    status = _run(["status", "--porcelain"])
    lines = [l for l in status.splitlines() if l.strip()]

    return {
        "commit_sha": commit,
        "status_hash": hashlib.sha256(status.encode("utf-8")).hexdigest()[:16],
        "dirty_count": len(lines),
        "is_dirty": len(lines) > 0,
    }


def get_current_process_info(command: Optional[str] = None) -> Dict[str, Any]:
    """Captures current process identity metadata."""
    from howlplane.control_plane.locking import get_process_create_time
    pid = os.getpid()
    return {
        "pid": pid,
        "hostname": socket.gethostname(),
        "create_time": get_process_create_time(pid),
        "command": command or "howlplane",
    }


class CheckpointManager:
    """Manages durable stage checkpoints on disk."""

    @classmethod
    def get_checkpoints_dir(cls, run_dir: Union[str, Path]) -> Path:
        p = Path(run_dir).resolve() / "checkpoints"
        p.mkdir(parents=True, exist_ok=True)
        return p

    @classmethod
    def start_stage(
        cls,
        run_dir: Union[str, Path],
        task_id: str,
        stage: str,
        agent_id: Optional[str] = None,
        repo_path: Optional[Union[str, Path]] = None,
        process_info: Optional[Dict[str, Any]] = None,
        input_artifacts: Optional[List[str]] = None,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> StageCheckpoint:
        """Starts a new stage checkpoint and persists it atomically."""
        stage = _validate_stage_name(stage)
        r_dir = Path(run_dir).resolve()
        c_dir = cls.get_checkpoints_dir(r_dir)

        # Determine attempt number for this stage
        prior_checkpoints = _stage_checkpoint_files(c_dir, stage)
        attempt = max((num for num, _ in prior_checkpoints), default=0) + 1

        repo_fp = compute_stage_repo_fingerprint(repo_path) if repo_path else None
        p_info = process_info or get_current_process_info()

        checkpoint = StageCheckpoint(
            task_id=task_id,
            stage=stage,
            status="in_progress",
            attempt_number=attempt,
            stage_started_at=datetime.now(timezone.utc).isoformat(),
            repository_fingerprint=repo_fp,
            agent_id=agent_id,
            process_info=p_info,
            input_artifacts=input_artifacts or [],
            metadata=metadata or {},
        )

        # Write current stage checkpoint
        atomic_write_json(r_dir / "stage_checkpoint.json", checkpoint.to_dict())
        # Write immutable history checkpoint
        _write_history_checkpoint(c_dir, checkpoint)

        return checkpoint

    @classmethod
    def _find_active_in_progress_checkpoint(
        cls, run_dir: Union[str, Path]
    ) -> Optional[StageCheckpoint]:
        """Finds an active in-progress checkpoint in the run directory."""
        r_dir = Path(run_dir).resolve()
        latest = cls.load_latest_checkpoint(r_dir)
        if (
            latest
            and latest.status == "in_progress"
            and latest.stage not in ("failed", "cancelled")
        ):
            return latest

        c_dir = r_dir / "checkpoints"
        candidates: List[StageCheckpoint] = []
        for path in _regular_json_files(c_dir):
            chk = _load_checkpoint_file(path)
            if (
                chk is not None
                and chk.status == "in_progress"
                and chk.stage not in ("failed", "cancelled")
            ):
                candidates.append(chk)

        if not candidates:
            return None

        candidates.sort(
            key=lambda c: (c.stage_started_at or "", c.attempt_number),
            reverse=True,
        )
        return candidates[0]

    @classmethod
    def _find_latest_checkpoint_for_stage(
        cls, run_dir: Union[str, Path], stage: str
    ) -> Optional[StageCheckpoint]:
        """Finds the most recent checkpoint for a given stage name."""
        stage = _validate_stage_name(stage)
        r_dir = Path(run_dir).resolve()
        stage_files = _stage_checkpoint_files(r_dir / "checkpoints", stage)
        if not stage_files:
            return None
        return _load_checkpoint_file(stage_files[-1][1])

    @classmethod
    def _finalize_stage(
        cls,
        run_dir: Union[str, Path],
        target_status: str,
        stage: Optional[str] = None,
        reason: Optional[str] = None,
        output_artifacts: Optional[List[str]] = None,
        result_summary: Optional[Dict[str, Any]] = None,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> StageCheckpoint:
        if stage not in (None, "failed", "cancelled"):
            stage = _validate_stage_name(stage)

        r_dir = Path(run_dir).resolve()
        now_iso = datetime.now(timezone.utc).isoformat()
        dur = 0.0

        latest = cls.load_latest_checkpoint(r_dir)
        target_chk: Optional[StageCheckpoint] = None
        target_stage: Optional[str] = None

        # If stage is a terminal/non-stage state name ("failed", "cancelled") or None,
        # resolve and finalize the active in-progress checkpoint rather than
        # creating a bogus new checkpoint file with stage="failed" / stage="cancelled".
        if stage in (None, "failed", "cancelled"):
            active_chk = cls._find_active_in_progress_checkpoint(r_dir)
            if active_chk is not None:
                target_chk = active_chk
                target_stage = active_chk.stage
            elif latest and latest.stage not in ("failed", "cancelled"):
                target_chk = latest
                target_stage = latest.stage
            else:
                target_stage = (
                    latest.stage
                    if latest and latest.stage not in ("failed", "cancelled")
                    else "unknown"
                )
        else:
            # A specific stage was requested
            if latest and latest.stage == stage:
                target_chk = latest
                target_stage = stage
            else:
                stage_chk = cls._find_latest_checkpoint_for_stage(r_dir, stage)
                if stage_chk is not None:
                    target_chk = stage_chk
                    target_stage = stage
                else:
                    target_stage = stage

        if target_chk is not None:
            try:
                start_dt = datetime.fromisoformat(target_chk.stage_started_at)
                dur = round((datetime.now(timezone.utc) - start_dt).total_seconds(), 3)
            except Exception:
                pass
            target_chk.status = target_status
            target_chk.stage_completed_at = now_iso
            target_chk.duration_seconds = dur
            if output_artifacts:
                target_chk.output_artifacts.extend(output_artifacts)
            if result_summary:
                target_chk.result_summary = result_summary
            elif reason:
                target_chk.result_summary = {"error": reason}
            if metadata:
                target_chk.metadata.update(metadata)
            checkpoint = target_chk
        else:
            meta = dict(metadata or {})
            if reason:
                meta["interruption_reason"] = reason
            checkpoint = StageCheckpoint(
                task_id=latest.task_id if latest else "UNKNOWN",
                stage=target_stage or "unknown",
                status=target_status,
                stage_started_at=now_iso,
                stage_completed_at=now_iso,
                output_artifacts=output_artifacts or [],
                result_summary=result_summary or ({"error": reason} if reason else None),
                metadata=meta,
            )

        c_dir = cls.get_checkpoints_dir(r_dir)
        atomic_write_json(r_dir / "stage_checkpoint.json", checkpoint.to_dict())
        _write_history_checkpoint(c_dir, checkpoint)
        return checkpoint

    @classmethod
    def complete_stage(
        cls,
        run_dir: Union[str, Path],
        stage: str,
        output_artifacts: Optional[List[str]] = None,
        result_summary: Optional[Dict[str, Any]] = None,
    ) -> StageCheckpoint:
        """Marks a stage checkpoint as completed."""
        return cls._finalize_stage(
            run_dir,
            "completed",
            stage=stage,
            output_artifacts=output_artifacts,
            result_summary=result_summary,
        )

    @classmethod
    def fail_stage(
        cls,
        run_dir: Union[str, Path],
        stage: Optional[str] = None,
        reason: Optional[str] = None,
        result_summary: Optional[Dict[str, Any]] = None,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> StageCheckpoint:
        """Marks a stage checkpoint as failed with completed timestamp and summary.

        If stage is 'failed', 'cancelled', or None, it finalizes the active in-progress
        checkpoint rather than creating a bogus checkpoint file with stage='failed'.
        """
        if stage in ("failed", "cancelled"):
            stage = None
        return cls._finalize_stage(
            run_dir,
            "failed",
            stage=stage,
            reason=reason,
            result_summary=result_summary,
            metadata=metadata,
        )

    @classmethod
    def record_interrupted(
        cls,
        run_dir: Union[str, Path],
        stage: Optional[str] = None,
        reason: Optional[str] = None,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> StageCheckpoint:
        """Records an interrupted checkpoint status."""
        return cls._finalize_stage(
            run_dir,
            "interrupted",
            stage=stage,
            reason=reason,
            metadata=metadata,
        )

    @classmethod
    def load_latest_checkpoint(cls, run_dir: Union[str, Path]) -> Optional[StageCheckpoint]:
        """Loads the current stage_checkpoint.json if present."""
        chk_file = Path(run_dir).resolve() / "stage_checkpoint.json"
        if not chk_file.is_file():
            return None
        return _load_checkpoint_file(chk_file)
