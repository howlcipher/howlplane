#!/usr/bin/env python3
"""
progress.py
"""

from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
import json
import os
from pathlib import Path
import sys
import threading
import time
from typing import Any, Dict, Iterator, Optional, TextIO, Union

from howlplane.control_plane.atomic_io import atomic_write_json
from howlplane.control_plane.task_spec import DataClassSerializationMixin

PROGRESS_SCHEMA_VERSION = "howlplane.task_progress/v1"
PROGRESS_EVENT_SCHEMA_VERSION = "howlplane.task_progress_event/v1"
PROGRESS_EVENTS_FILENAME = "progress_events.jsonl"
DEFAULT_HEARTBEAT_INTERVAL_SECONDS = 30.0
_EVENT_STATE_FIELDS = ("phase", "state", "resource_id", "role", "cycle", "details")


def _last_event_seq(path: Path) -> int:
    """The highest ``seq`` already in an events file, so a resumed task keeps counting."""
    try:
        with path.open(encoding="utf-8", errors="replace") as handle:
            lines = handle.read().splitlines()
    except OSError:
        return 0
    for line in reversed(lines):
        try:
            value = json.loads(line)
        except ValueError:
            continue  # an interrupted final write
        if isinstance(value, dict) and isinstance(value.get("seq"), int):
            return value["seq"]
    return 0


class TaskPhase(str, Enum):
    PREPARING = "PREPARING"
    ROUTING = "ROUTING"
    IMPLEMENTING = "IMPLEMENTING"
    REVIEWING = "REVIEWING"
    REMEDIATING = "REMEDIATING"
    VERIFYING = "VERIFYING"
    AWAITING_AUTHORIZATION = "AWAITING_AUTHORIZATION"
    COMPLETE = "COMPLETE"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


class TaskProgressState(str, Enum):
    RUNNING = "RUNNING"
    COMPLETE = "COMPLETE"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"
    AWAITING_AUTHORIZATION = "AWAITING_AUTHORIZATION"


def _now_utc_str() -> str:
    return datetime.now(timezone.utc).isoformat()


def format_elapsed(seconds: Union[int, float]) -> str:
    s = max(0, int(seconds))
    return f"{s // 3600:02d}:{(s % 3600) // 60:02d}:{s % 60:02d}"


def format_last_heartbeat(
    updated_at_iso: Optional[str],
    now_ts: Optional[float] = None,
) -> str:
    if not updated_at_iso:
        return "unknown"
    try:
        dt = datetime.fromisoformat(updated_at_iso)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        curr = (
            now_ts
            if now_ts is not None
            else datetime.now(timezone.utc).timestamp()
        )
        sec = max(0, int(curr - dt.timestamp()))
        if sec < 60:
            return f"{sec}s ago"
        elif sec < 3600:
            return f"{sec // 60}m ago"
        return f"{sec // 3600}h ago"
    except Exception:
        return "unknown"


@dataclass
class TaskProgressRecord(DataClassSerializationMixin):
    task_id: str
    phase: str = TaskPhase.PREPARING.value
    resource_id: Optional[str] = None
    role: Optional[str] = None
    started_at: str = field(default_factory=_now_utc_str)
    phase_started_at: str = field(default_factory=_now_utc_str)
    updated_at: str = field(default_factory=_now_utc_str)
    elapsed_seconds: int = 0
    phase_elapsed_seconds: int = 0
    phase_deadline_seconds: Optional[int] = None
    cycle: int = 0
    state: str = TaskProgressState.RUNNING.value
    details: Optional[str] = None
    pid: Optional[int] = None
    schema: str = PROGRESS_SCHEMA_VERSION


class TaskProgressTracker:
    def __init__(
        self,
        task_id: str,
        run_dir: Optional[Union[str, Path]] = None,
        stream: Optional[TextIO] = None,
        heartbeat_interval: float = DEFAULT_HEARTBEAT_INTERVAL_SECONDS,
        enabled: bool = True,
    ):
        self.task_id = task_id
        self.run_dir = Path(run_dir).resolve() if run_dir else None
        self.stream = stream if stream is not None else sys.stderr
        self.heartbeat_interval = max(0.0, float(heartbeat_interval))
        self.enabled = enabled

        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._ticker: Optional[threading.Thread] = None

        t = time.time()
        self._t_start = t
        self._t_phase = t

        stamp = _now_utc_str()
        self._record = TaskProgressRecord(
            task_id=task_id,
            started_at=stamp,
            phase_started_at=stamp,
            updated_at=stamp,
            pid=os.getpid(),
        )
        self._event_seq: Optional[int] = None
        self._last_event_state: Optional[tuple] = None

    @property
    def _heartbeat_thread(self) -> Optional[threading.Thread]:
        return self._ticker

    @property
    def record(self) -> TaskProgressRecord:
        with self._lock:
            return TaskProgressRecord.from_dict(self._record.to_dict())

    def start(
        self,
        task_id: Optional[str] = None,
        run_dir: Optional[Union[str, Path]] = None,
        initial_phase: str = TaskPhase.PREPARING.value,
    ) -> None:
        with self._lock:
            if task_id:
                self.task_id = task_id
                self._record.task_id = task_id
            if run_dir:
                self.run_dir = Path(run_dir).resolve()

            self._t_start = time.time()
            self._t_phase = self._t_start
            stamp = _now_utc_str()
            self._record.started_at = stamp
            self._record.phase = initial_phase
            self._record.state = TaskProgressState.RUNNING.value
            self._record.pid = os.getpid()
            self._record.phase_started_at = stamp
            self._record.updated_at = stamp
            self._record.elapsed_seconds = 0
            self._record.phase_elapsed_seconds = 0
            self._flush_json()
            self._write_stream(f"[HowlPlane] Task {self.task_id} started")

    def transition(
        self, phase: Union[str, TaskPhase],
        resource_id: Optional[str] = None, role: Optional[str] = None,
        details: Optional[str] = None, cycle: int = 0,
        deadline_seconds: Optional[int] = None,
    ) -> None:
        self._stop_ticker()
        p_name = phase.value if isinstance(phase, TaskPhase) else str(phase)
        with self._lock:
            now_t = time.time()
            self._t_phase = now_t
            stamp = _now_utc_str()

            self._record.phase = p_name
            self._record.resource_id = resource_id
            self._record.role = role
            self._record.details = details
            self._record.cycle = cycle
            self._record.phase_deadline_seconds = deadline_seconds
            self._record.phase_started_at = stamp
            self._record.updated_at = stamp
            self._record.elapsed_seconds = int(now_t - self._t_start)
            self._record.phase_elapsed_seconds = 0

            self._flush_json()

            parts = [f"[HowlPlane] {p_name}"]
            if resource_id:
                parts.append(resource_id)
            if details:
                parts.append(details)
            self._write_stream(" | ".join(parts))

    @contextmanager
    def operation(
        self, phase: Union[str, TaskPhase],
        resource_id: Optional[str] = None, role: Optional[str] = None,
        details: Optional[str] = None, cycle: int = 0,
        completion_message: Optional[str] = None,
        suppress_completion: bool = False,
        deadline_seconds: Optional[int] = None,
    ) -> Iterator[None]:
        self.transition(
            phase=phase, resource_id=resource_id, role=role, details=details,
            cycle=cycle, deadline_seconds=deadline_seconds,
        )
        self._start_ticker()
        t0 = time.time()
        try:
            yield
        finally:
            self._stop_ticker()
            dur = time.time() - t0
            p_str = phase.value if isinstance(phase, TaskPhase) else str(phase)
            with self._lock:
                now_t = time.time()
                self._record.elapsed_seconds = int(now_t - self._t_start)
                self._record.phase_elapsed_seconds = int(now_t - self._t_phase)
                self._record.updated_at = _now_utc_str()
                self._flush_json()

            if not suppress_completion:
                if completion_message:
                    self._write_stream(completion_message)
                elif p_str == TaskPhase.IMPLEMENTING.value and resource_id:
                    self._write_stream(
                        f"[HowlPlane] IMPLEMENTATION COMPLETE | {resource_id} | "
                        f"elapsed {format_elapsed(dur)}"
                    )

    def emit_failover(
        self,
        source_resource_id: str,
        target_resource_id: str,
        failure_class: Optional[str] = None,
    ) -> None:
        """Emits a concise provider failover event to the progress stream."""
        parts = [
            "[HowlPlane] FAILOVER",
            f"{source_resource_id} -> {target_resource_id}",
        ]
        if failure_class:
            parts.append(failure_class)
        self._write_stream(" | ".join(parts))
        with self._lock:
            self._emit_event("failover", " | ".join(parts[1:]))

    def emit_constraint_not_granted(self, resource_id: str, command: str) -> None:
        """Warns that the task says to run a command the worker holds no grant for (improvements.md #88)."""
        from howlplane.control_plane.presentation.redact import redact_operator_text

        detail = f"{resource_id} | {redact_operator_text(command)} is named in the task, but no grant allows it"
        self._write_stream(f"[HowlPlane] CONSTRAINT NOT GRANTED | {detail}")
        with self._lock:
            self._emit_event("constraint_not_granted", detail)

    def emit_implementation_failed(
        self,
        resource_id: str,
        reason: Optional[str] = None,
    ) -> None:
        """Emits explicit implementation-failure terminology for a failed attempt."""
        parts = ["[HowlPlane] IMPLEMENTATION FAILED", resource_id]
        if reason:
            parts.append(reason)
        self._write_stream(" | ".join(parts))
        with self._lock:
            self._emit_event("implementation_failed", " | ".join(parts[1:]))

    def emit_provider_unusable(
        self, resource_id: str, reason: str, elapsed_seconds: float,
        diagnostics: Optional[Dict[str, Any]] = None,
    ) -> None:
        """Emit an operator-facing terminal provider condition before rotation."""
        label = "PROVIDER STALLED" if reason == "provider_stalled" else "PROVIDER EXHAUSTED"
        self._write_stream(
            f"[HowlPlane] {label} | {resource_id} | Reason: {reason} | "
            f"Elapsed: {format_elapsed(elapsed_seconds)}"
        )
        with self._lock:
            self._emit_event("provider_unusable", f"{label.title()}: {resource_id} ({reason})")
        if reason == "provider_stalled" and diagnostics:
            stall_age = diagnostics.get("semantic_stall_age_seconds", elapsed_seconds)
            self._write_stream(
                "[HowlPlane] STALL DIAGNOSTICS | "
                f"semantic_age={format_elapsed(float(stall_age))} | "
                f"raw_output={'yes' if diagnostics.get('raw_output_activity') else 'no'} | "
                f"last_semantic_event={diagnostics.get('last_semantic_event', 'unknown')}"
            )

    def record_terminal(
        self,
        state: Union[str, TaskProgressState],
        phase: Optional[Union[str, TaskPhase]] = None,
        error_message: Optional[str] = None,
    ) -> None:
        self._stop_ticker()
        s_val = state.value if isinstance(state, TaskProgressState) else str(state)
        p_val = (
            phase.value
            if isinstance(phase, TaskPhase)
            else str(phase)
            if phase is not None
            else {"COMPLETE": "COMPLETE", "FAILED": "FAILED", "CANCELLED": "CANCELLED", "AWAITING_AUTHORIZATION": "AWAITING_AUTHORIZATION"}.get(s_val, self._record.phase)
        )
        with self._lock:
            now_t = time.time()
            tot = int(now_t - self._t_start)
            ph = int(now_t - self._t_phase)

            self._record.state = s_val
            self._record.phase = p_val
            self._record.updated_at = _now_utc_str()
            self._record.elapsed_seconds = tot
            self._record.phase_elapsed_seconds = ph
            if error_message:
                self._record.details = error_message

            self._flush_json()
            self._write_stream(f"[HowlPlane] {s_val} | elapsed {format_elapsed(tot)}")

    def close(self) -> None:
        self._stop_ticker()

    def _start_ticker(self) -> None:
        if not self.enabled or self.heartbeat_interval <= 0.0:
            return
        self._stop_event.clear()
        self._ticker = threading.Thread(
            target=self._run_ticker,
            name=f"hp-beat-{self.task_id}",
            daemon=True,
        )
        self._ticker.start()

    def _stop_ticker(self) -> None:
        self._stop_event.set()
        t_ref = self._ticker
        if t_ref is not None and t_ref.is_alive() and threading.current_thread() != t_ref:
            t_ref.join(timeout=1.0)
        self._ticker = None

    def _run_ticker(self) -> None:
        while not self._stop_event.wait(timeout=self.heartbeat_interval):
            if self._stop_event.is_set():
                break
            with self._lock:
                now_t = time.time()
                tot_s = int(now_t - self._t_start)
                ph_s = int(now_t - self._t_phase)
                self._record.elapsed_seconds = tot_s
                self._record.phase_elapsed_seconds = ph_s
                self._record.updated_at = _now_utc_str()
                self._flush_json()

                p_str = self._record.phase
                r_str = self._record.resource_id or self._record.details or ""
                dur_str = format_elapsed(ph_s)
                deadline = self._record.phase_deadline_seconds
                deadline_str = (
                    f" / {format_elapsed(deadline)}"
                    if deadline is not None and deadline > 0
                    else ""
                )

                tag = f"{p_str} | {r_str}" if r_str else p_str
                self._write_stream(
                    f"[HowlPlane] {tag} | elapsed {dur_str}{deadline_str} | still working"
                )

    def _write_stream(self, text: str) -> None:
        if self.enabled and self.stream:
            try:
                self.stream.write(f"{text}\n")
                self.stream.flush()
            except Exception:
                pass

    def _flush_json(self) -> None:
        if not (self.enabled and self.run_dir):
            return
        try:
            self.run_dir.mkdir(parents=True, exist_ok=True)
            atomic_write_json(self.run_dir / "progress.json", self._record.to_dict())
        except Exception:
            pass
        state = tuple(getattr(self._record, name) for name in _EVENT_STATE_FIELDS)
        if state != self._last_event_state:
            kind = "terminal" if self._record.state != TaskProgressState.RUNNING.value else "phase"
            self._emit_event(kind, None)
            self._last_event_state = state

    def _emit_event(self, kind: str, message: Optional[str]) -> None:
        """Appends one ``howlplane.task_progress_event/v1`` line; the caller holds the lock.

        The snapshot in progress.json says where a task is; this stream says how
        it got there, in order, so a reader polling every second loses no
        transition. One O_APPEND write per line; the file is owner-only. Like
        the snapshot, failure to write never changes the task.
        """
        if not (self.enabled and self.run_dir):
            return
        from howlplane.control_plane.presentation.redact import redact_operator_text
        path = self.run_dir / PROGRESS_EVENTS_FILENAME
        try:
            prefix = b""
            if self._event_seq is None:
                self._event_seq = _last_event_seq(path)
                # A write cut short by a crash leaves no newline; start a fresh
                # line so the torn tail cannot swallow this event.
                if path.is_file() and path.stat().st_size and not path.read_bytes().endswith(b"\n"):
                    prefix = b"\n"
            self._event_seq += 1
            record = self._record
            event: Dict[str, Any] = {
                "schema": PROGRESS_EVENT_SCHEMA_VERSION, "seq": self._event_seq, "ts": _now_utc_str(),
                "task_id": record.task_id, "kind": kind, "phase": record.phase, "state": record.state,
                "resource_id": record.resource_id, "role": record.role, "cycle": record.cycle,
                "elapsed_seconds": record.elapsed_seconds,
                "details": redact_operator_text(record.details) if record.details else None,
            }
            if message:
                event["message"] = redact_operator_text(message)
            line = prefix + (json.dumps(event) + "\n").encode("utf-8")
            self.run_dir.mkdir(parents=True, exist_ok=True)
            fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
            try:
                os.write(fd, line)
            finally:
                os.close(fd)
        except Exception:
            pass


@contextmanager
def track_operation(
    tracker: Optional[TaskProgressTracker],
    phase: Union[TaskPhase, str] = TaskPhase.IMPLEMENTING,
    resource_id: Optional[str] = None,
    role: Optional[str] = None,
    cycle: Optional[int] = None,
    details: Optional[str] = None,
    suppress_completion: bool = False,
    deadline_seconds: Optional[int] = None,
) -> Iterator[None]:
    """Scoped helper that enters tracker operation when tracker is provided."""
    if tracker is not None:
        with tracker.operation(
            phase=phase,
            resource_id=resource_id,
            role=role,
            cycle=cycle,
            details=details,
            suppress_completion=suppress_completion,
            deadline_seconds=deadline_seconds,
        ):
            yield
    else:
        yield
