"""Session-scoped agent orchestration. Git is the evidence authority on recovery."""

from __future__ import annotations

import argparse
import fcntl
import inspect
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from contextlib import contextmanager, nullcontext
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Sequence, TextIO

from howlplane.control_plane import agent_readiness, workspace_trust
from howlplane.control_plane.ci_coverage import uncovered_ci_checks
from howlplane.control_plane.context_library import apply_to_prompt as apply_context_library
from howlplane.control_plane.agent_execution import (
    AgentBackendRegistry,
    claude_window_reset_at,
    BUDGET_DERIVED_KEY,
    LAUNCH_OUTCOME_KEY,
    LAUNCH_OUTCOME_NOT_INSTALLED,
    LAUNCH_OUTCOME_SPAWN_FAILED,
    TIMEOUT_SOURCE_BUDGET,
    TIMEOUT_SOURCE_HARNESS,
    TIMEOUT_SOURCE_KEY,
)
from howlplane.control_plane.atomic_io import safe_load_json
from howlplane.control_plane.git_env import guarded_git_args
from howlplane.control_plane.presentation.errors import OperatorError, OperatorFailure
from howlplane.control_plane.presentation.redact import redact_operator_text
from howlplane.control_plane.provider_execution_profile import command_to_bash_specifier, is_mutating_role
from howlplane.control_plane.synthesis.provider_pool import ProviderPoolManager, claude_result_reset_at
from howlplane.control_plane.stage_observation import observe_operation
from howlplane.control_plane.task_spec import TaskSpec

SCHEMA = "howlplane.orchestration/v1"
# v1: no capability evidence. v2: every agent carries `capabilities` and a
# role-keyed `capacity` record; load migrates v1 by replaying recorded failures.
# v3: an execution-budget stop is attempt evidence (`timed_out_assignments`),
# never role capacity; load converts v2's budget EXHAUSTED entries.
SCHEMA_VERSION = 3
AGENTS = ("claude_code", "codex", "cursor", "agy", "devin_cli")
# AUTO's first choice for mutating roles when the user named no orchestrator (DOG-023).
IMPLEMENTATION_PREFERENCE = "codex"
READ_ONLY_ROLES = frozenset({"planning", "review", "acceptance"})
# Agents whose CLI does not enforce read-only operation in those roles. AGY's `--mode plan`
# makes no read-only guarantee: as a reviewer it ran the project's CLI, used the network, and
# rewrote tracked research files, which ended the session BLOCKED (DOG-037). Codex reviews run in
# its read-only sandbox, Claude gets only Read/Grep/Glob, Cursor uses plan/ask, Devin `auto`
# auto-approves read-only tools only.
READ_ONLY_UNENFORCED = AgentBackendRegistry.read_only_unenforced()
ROLES = ("planning", "implementation", "review", "acceptance")
AGENT_STATES = {"AVAILABLE", "DEGRADED", "UNAVAILABLE", "RESERVED"}
UNAVAILABLE_FAILURES = {"MISSING_EXECUTABLE", "AUTHENTICATION_REQUIRED", "PROVIDER_UNAVAILABLE"}
MODEL_LIMIT_FAILURES = {"QUOTA_EXHAUSTED", "SESSION_LIMIT", "RATE_LIMITED"}
# Hard failures bar the same agent from the same role for the rest of the
# session, whatever model it would try next. Capacity failures are EXHAUSTED;
# the others are deterministic role failures that another model rarely fixes.
CAPACITY_FAILURES = {"SESSION_LIMIT"}
# HowlPlane's own per-assignment deadline expired. That says nothing about the
# provider's allowance: only this exact assignment is barred from running again
# unchanged, and the agent stays eligible for other models, roles, and tasks.
ATTEMPT_TIMEOUT_FAILURES = {"EXECUTION_BUDGET_EXCEEDED"}
# The CLI refused this session's directory as untrusted. That bars the agent
# from this workspace only: no role capacity, no session-wide capability loss,
# and no readiness penalty for other directories.
WORKSPACE_TRUST_FAILURES = {"WORKSPACE_TRUST_REQUIRED"}
# Review reads the whole change and cannot be decomposed. Dogfooding measured
# reviews at 97-300+ s; at 300 s, half of Cursor's real reviews were cut off.
DEFAULT_EXECUTION_BUDGETS: dict[str, int] = {
    "planning": 300,
    "implementation": 600,
    "review": 600,
    "acceptance": 300,
}
DEFAULT_EXECUTION_BUDGET_SECONDS = 300
MAX_EXECUTION_BUDGET_SECONDS = 1800
# Every session before v3 dispatched with a hardcoded 300s deadline.
LEGACY_EXECUTION_BUDGET_SECONDS = 300
ROLE_FAILURES = {
    "EXECUTION_PERMISSION_REQUIRED", "ENGINEERING_FAILURE", "NO_REPOSITORY_CHANGE", "MALFORMED_OUTPUT",
    "CAPABILITY_FAILURE", "POLICY_FAILURE", "VERIFICATION_FAILURE", "PROVIDER_STALLED",
    "READ_ONLY_ROLE_MUTATED_REPOSITORY", "AUDIT_FINDINGS_OR_UNCONFIRMED", "AUDIT_NO_VERDICT",
    "ACCEPTANCE_REJECTED_OR_UNCONFIRMED", "IMPLEMENTATION_INCOMPLETE",
}
# An implementer that says it could not finish has not implemented the goal, whatever it changed (DOG-042).
IMPLEMENTATION_INCOMPLETE_LINE = re.compile(
    r"^[ \t]*(?:\*\*)?IMPLEMENTATION_STATUS:\s*INCOMPLETE\b(?:\.)?(?:\*\*)?"
    r"(?:[ \t]*(?:[-:—][ \t]*|[ \t]+).*)?$",
    re.IGNORECASE | re.MULTILINE,
)
REQUIRED_KEYS = ("id", "created_at", "goal", "orchestrator", "strategy", "failover", "policy", "stage", "status",
                 "agents", "attempts", "lease", "repository_evidence")
BINARIES = {"claude_code": "claude", "codex": "codex", "cursor": "agent", "agy": "agy", "devin_cli": "devin"}

SUCCESSFULLY_TERMINAL_STATUSES = frozenset({"COMPLETE", "COMPLETE WITH WARNINGS"})
RESUMABLE_STATUSES = frozenset({
    "HANDOFF REQUIRED", "INTERRUPTED", "PLANNED", "PLANNING", "IMPLEMENTATION", "REVIEW", "ACCEPTANCE",
})
# A session retired in favour of replacement work: kept as history, never resumed.
SUPERSEDED = "SUPERSEDED"
TRULY_TERMINAL_STATUSES = frozenset({"SESSION_STATE_INVALID", SUPERSEDED})
# Kept for compatibility with any external imports:
TERMINAL = frozenset({"COMPLETE", "COMPLETE WITH WARNINGS", "SESSION_STATE_INVALID", SUPERSEDED})


def is_resumable(status_or_doc: str | dict[str, Any], reason: str | None = None) -> bool:
    """Return True if an orchestration session can be resumed safely."""
    if isinstance(status_or_doc, dict):
        doc = status_or_doc
        status = str(doc.get("status", "")).upper()
        if reason is None:
            reason = doc.get("audit") or doc.get("failure") or (doc.get("exclusions") or {}).get("stage")
    else:
        status = str(status_or_doc).upper()

    if status in SUCCESSFULLY_TERMINAL_STATUSES:
        return False
    if status in TRULY_TERMINAL_STATUSES:
        return False
    if status in RESUMABLE_STATUSES:
        return True
    if status == "BLOCKED":
        reason_str = str(reason or "")
        if "read-only role changed the repository" in reason_str:
            return False
        if "needs_validation" in reason_str:
            return False
        if any(keyword in reason_str for keyword in (
            "independent reviewer",
            "reviewers exhausted",
            "workers remain",
            "budget",
            "workspace trust",
            "quota",
            "rate limit",
            "timeout",
        )):
            return True
        if reason_str.startswith("AUDIT BLOCKED"):
            return True
        return False
    return False


def is_final(status_or_doc: str | dict[str, Any], reason: str | None = None) -> bool:
    """Return True if an orchestration session has reached a final, non-resumable state."""
    return not is_resumable(status_or_doc, reason)


def is_existing_wip_context(goal: str, constraints: list[str] | None = None) -> bool:
    """Return True if goal or constraints indicate working with existing WIP or changes."""
    text = f"{goal} {' '.join(constraints or [])}".lower()
    indicators = (
        "work in progress", "work-in-progress", "wip",
        "existing change", "existing changes", "existing work",
        "current change", "current changes", "current repository change",
        "current repository changes", "uncommitted",
        "intentional work", "finalize", "validate existing",
        "audit existing", "inspect existing"
    )
    return any(term in text for term in indicators)

def redact(value: str) -> str:
    # The canonical primitive: a private, looser pattern here treated "token once" as a secret and
    # rewrote users' goals before workers read them (DOG-029).
    return redact_operator_text(value)


VERDICT_EXCERPT_CHARS = 4000
# Test output is kept failure-first: runners such as node's TAP, go test and pytest print the failing case
# before a long summary, so a plain tail dropped the only evidence of what failed (DOG-026).
TEST_OUTPUT_CHARS = 3000
VERIFY_TIMEOUT_SECONDS = 300
MAX_VERIFY_TIMEOUT_SECONDS = 3600
LEASE_TTL_SECONDS = 330
LEASE_RENEW_INTERVAL_SECONDS = 60.0
_FAILURE_LINE = re.compile(r"^\s*not ok\b|\bFAIL(?:ED|URE|S)?\b|\b\w*(?:Error|Exception)\b|\bTraceback\b|\bpanic(?:ked)?\b"
                           r"|\berror\b|\bfailed\b", re.IGNORECASE)
# The plan is the Howl workflow's design decision; implementers follow it and reviewers judge against it (DOG-025).
PLAN_EXCERPT_CHARS = 6000
MAX_REWORK_ROUNDS = 2
AUDIT_EVIDENCE_CHARS = 2500
AGENT_NAMES = {"claude_code": "Claude", "codex": "Codex", "cursor": "Cursor", "agy": "AGY", "devin_cli": "Devin"}
PHASE_NAMES = {"planning": "PLAN", "implementation": "IMPLEMENT", "review": "AUDIT", "acceptance": "INTEGRATE", "verification": "VERIFY"}
PRIVATE_REASONING = re.compile(r"(?i)(?:private\s+)?(?:chain[- ]of[- ]thought|internal reasoning).*?(?:[.;]|$)")


class SessionProgress:
    MESSAGE_LIMIT = 160

    def __init__(
        self,
        document: dict[str, Any],
        stream: TextIO | None = None,
        heartbeat_interval: float = 30.0,
        enabled: bool = True,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.document = document
        self.stream = stream or sys.stderr
        self.heartbeat_interval = max(1.0, float(heartbeat_interval))
        self.enabled = enabled
        self.clock = clock
        self.started_at = clock()
        self.last_visible_at = self.started_at
        self.last_change_at = self.started_at
        self.phase_name = PHASE_NAMES.get(document.get("stage", "planning"), "SESSION CREATED")
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._stall_reported = False

    @staticmethod
    def _sanitize(value: Any) -> str:
        return PRIVATE_REASONING.sub("", redact(str(value))).replace("\n", " ").strip()

    @staticmethod
    def _safe(value: Any, limit: int = MESSAGE_LIMIT) -> str:
        text = SessionProgress._sanitize(value)
        return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"

    def _write(self, label: str, message: str, timestamp: bool = True) -> None:
        if not self.enabled:
            return
        prefix = f"[{datetime.now().strftime('%H:%M:%S')}] " if timestamp else ""
        self.stream.write(f"{prefix}{label:<11} {self._safe(message)}\n")
        self.stream.flush()
        self.last_visible_at = self.clock()

    def session_started(self) -> None:
        if not self.enabled:
            return
        reserved = [AGENT_NAMES.get(agent, agent) for agent, state in self.document["agents"].items() if state["state"] == "RESERVED"]
        requested = self.document.get("requested_orchestrator", self.document["orchestrator"])
        selected = self.document.get("selected_orchestrator")
        if selected is None and requested != "AUTO":
            selected = requested
        lines = [
            "HOWL ORCHESTRATION",
            f"Session: {self.document['id'][:8]}...",
            f"Goal: {self._safe(self.document['goal'], 90)}",
            f"Requested orchestrator: {AGENT_NAMES.get(requested, requested)}",
            f"Selected orchestrator: {AGENT_NAMES.get(selected, selected) if selected else 'pending'}",
            f"Strategy: {self.document['strategy']}",
            f"Failover: {self.document['failover']}",
            f"Execution: {self.document['policy']}",
        ]
        if reserved:
            lines.append(f"Reserved agents: {', '.join(reserved)}")
        lines.extend(["", "Starting orchestration..."])
        self.stream.write("\n".join(lines) + "\n")
        self.stream.flush()
        self.last_visible_at = self.clock()

    def phase(self, phase: str, message: str) -> None:
        self.phase_name = PHASE_NAMES.get(phase, phase.upper())
        self.last_change_at = self.clock()
        self._stall_reported = False
        self._write(self.phase_name, message)

    def assignment(self, task_id: str, agent: str, task: str) -> None:
        self.last_change_at = self.clock()
        self._write("ASSIGN", f"{AGENT_NAMES.get(agent, agent)} assigned task {task_id}: {task}")

    def worker_complete(self, task_id: str, agent: str, task: str) -> None:
        self.last_change_at = self.clock()
        self._write("COMPLETE", f"{AGENT_NAMES.get(agent, agent)} completed {task_id}: {task}")

    def capability_downgrade(self, agent: str) -> None:
        self.last_change_at = self.clock()
        self._write("CAPABILITY", f"{AGENT_NAMES.get(agent, agent)} marked interactive-only for this session")

    def permission_gap(self, agent: str, role: str, commands: list[str]) -> None:
        self.last_change_at = self.clock()
        name = AGENT_NAMES.get(agent, agent)
        # Commands first: a progress line is cut at 160 characters, and the explanation used to push them out (DOG-020).
        for command in commands:
            self._write("PERMISSION", f"{name} refused (not granted): {command}")
        self._write("PERMISSION", f"{name} needed commands HowlPlane did not grant; excluded from "
                                  f"{role} for this session only, still ready for later sessions (extra_allowed_bash)")

    def role_excluded(self, agent: str, role: str, entry: dict[str, Any]) -> None:
        self.last_change_at = self.clock()
        name = AGENT_NAMES.get(agent, agent)
        if entry["state"] == "EXHAUSTED":
            self._write("CAPABILITY", f"{name} {role} capacity marked exhausted for this session ({entry['reason']})")
        else:
            self._write("CAPABILITY", f"{name} excluded from {role} for this session after {entry['reason']}")

    def attempt_timed_out(self, agent: str, role: str, budget: int, partial: bool) -> None:
        self.last_change_at = self.clock()
        detail = "; partial changes kept for the next worker" if partial else ""
        self._write("TIMEOUT", f"{AGENT_NAMES.get(agent, agent)} {role} stopped at the {budget}s execution budget "
                               f"(attempt only; capacity unchanged){detail}")

    def selection(self, agent: str, role: str, evidence: str) -> None:
        self._write("SELECT", f"{AGENT_NAMES.get(agent, agent)} for {role}: {evidence}")

    def route_skip(self, agent: str, reason: str = "unattended execution unavailable") -> None:
        self._write("ROUTE", f"{AGENT_NAMES.get(agent, agent)} skipped: {reason}")

    def excluded(self, agent: str, reason: str) -> None:
        self._write("EXCLUDED", f"{AGENT_NAMES.get(agent, agent)}: {reason}")

    def explicit_override_warning(self, agent: str) -> None:
        self._write("WARNING", f"{AGENT_NAMES.get(agent, agent)} previously required interactive permission; explicit selection overrides AUTO exclusion")

    def selected_orchestrator(self, agent: str) -> None:
        self.last_change_at = self.clock()
        self._write("SELECT", f"{AGENT_NAMES.get(agent, agent)} selected as orchestrator")

    def limit(self, agent: str, model: str, reason: str, reset_at: str | None = None) -> None:
        self.last_change_at = self.clock()
        suffix = f"; resets {reset_at}" if reset_at else ""
        self._write("LIMIT", f"{agent}/{model} reached {reason.lower().replace('_', ' ')}{suffix}")

    def checkpoint(self, task_id: str) -> None:
        self._write("CHECKPOINT", f"Preserved task {task_id} state")

    def reroute(self, task_id: str, source: str, target: str, reason: str) -> None:
        self.last_change_at = self.clock()
        self._write("REROUTE", f"{task_id}: {AGENT_NAMES.get(source, source)} → {AGENT_NAMES.get(target, target)} ({reason})")
        reserved = [AGENT_NAMES.get(agent, agent) for agent, state in self.document["agents"].items() if state["state"] == "RESERVED"]
        if reserved:
            self._write("REROUTE", f"{', '.join(reserved)} skipped: RESERVED")

    def validation(self, started: bool, message: str) -> None:
        self.phase_name = "VERIFY"
        self.last_change_at = self.clock()
        self._write("VERIFY", message)

    def configured_validation(self, commands: Sequence[Sequence[str]]) -> None:
        message = f"Running configured validation: {commands_text(commands)}"
        if len(commands) > 1 and len(self._sanitize(message)) > self.MESSAGE_LIMIT:
            self.validation(True, f"Running configured validation: {len(commands)} commands")
            for index, command in enumerate(commands, 1):
                self._write("VERIFY", f"[{index}/{len(commands)}] {shlex.join(command)}")
        else:
            self.validation(True, message)

    def blocked(self, status: str, reason: str, next_step: str | None = None) -> None:
        self.last_change_at = self.clock()
        self._write(status, reason)
        if next_step and is_resumable(self.document):
            self._write("RESUME", next_step)

    def complete(self, status: str) -> None:
        successes = sum(attempt.get("state") == "SUCCEEDED" for attempt in self.document.get("attempts", []))
        passed = sum(test.get("exit_code") == 0 for test in self.document.get("tests", []))
        self._write("COMPLETE", f"Session finished; {successes} tasks completed; {len(self.document.get('reroutes', []))} rerouted; {passed} validations passed; final status: {status}")

    def heartbeat(self, force: bool = False) -> bool:
        current = self.clock()
        if not force and current - self.last_visible_at < self.heartbeat_interval:
            return False
        active = [attempt for attempt in self.document.get("attempts", []) if attempt.get("state") == "ASSIGNED"]
        if active:
            tasks = ", ".join(attempt.get("task_id", self.document["id"][:8]) for attempt in active)
            message = f"{self.phase_name} — {len(active)} active worker(s); tasks: {tasks}"
        else:
            message = f"Session active; current phase: {self.phase_name}"
        self._write("WORKING", message)
        if current - self.last_change_at >= 300 and not self._stall_reported:
            self._write("WARNING", "No worker state change for 5m; session remains active")
            self._stall_reported = True
        return True

    @contextmanager
    def waiting(self):
        if self.enabled:
            self._stop.clear()
            self._thread = threading.Thread(target=self._heartbeat_loop, name=f"howl-progress-{self.document['id'][:8]}", daemon=True)
            self._thread.start()
        try:
            yield
        finally:
            self._stop.set()
            if self._thread and self._thread is not threading.current_thread():
                self._thread.join(timeout=1)
            self._thread = None

    def _heartbeat_loop(self) -> None:
        while not self._stop.wait(self.heartbeat_interval):
            self.heartbeat()


def state_root() -> Path:
    base = os.environ.get("XDG_STATE_HOME")
    if not base or not Path(base).is_absolute():
        base = str(Path.home() / ".local" / "state")
    return Path(base) / "howlplane" / "orchestrate"


def git(repo: Path, *args: str) -> str:
    result = subprocess.run(["git", "-C", str(repo), *guarded_git_args([*args])], text=True, capture_output=True, timeout=20)
    if result.returncode:
        raise ValueError(f"Git inspection failed: {redact(result.stderr.strip())}")
    return result.stdout.strip()


def evidence(repo: Path) -> dict[str, Any]:
    import hashlib
    root = Path(git(repo, "rev-parse", "--show-toplevel")).resolve()
    def digest(*args: str) -> str:
        return hashlib.sha256(git(root, *args).encode()).hexdigest()
    untracked = git(root, "ls-files", "--others", "--exclude-standard", "-z")
    untracked_hashes = {}
    for name in filter(None, untracked.split("\0")):
        candidate = root / name
        if candidate.is_file() and not candidate.is_symlink():
            untracked_hashes[name] = hashlib.sha256(candidate.read_bytes()).hexdigest()
    return {
        "root": str(root),
        "head": git(root, "rev-parse", "HEAD"),
        "status": git(root, "status", "--porcelain=v1", "--untracked-files=all"),
        "diff_sha256": digest("diff", "--binary", "--no-ext-diff"),
        "cached_diff_sha256": digest("diff", "--cached", "--binary", "--no-ext-diff"),
        "worktrees": git(root, "worktree", "list", "--porcelain"),
        "untracked_sha256": untracked_hashes,
    }


def fingerprint(snapshot: dict[str, Any]) -> str:
    import hashlib
    return hashlib.sha256(json.dumps(snapshot, sort_keys=True).encode()).hexdigest()


def dirty_paths(root: Path) -> dict[str, str | None]:
    """Each path that differs from HEAD (or is untracked), with its content hash; None when deleted."""
    import hashlib
    # Not git(): its strip() would eat the leading space of a " M path" entry.
    status = subprocess.run(["git", "-C", str(root), *guarded_git_args(["status", "--porcelain=v1", "-z", "--untracked-files=all"])],
                            capture_output=True, text=True, timeout=20)
    if status.returncode:
        raise ValueError(f"Git inspection failed: {redact(status.stderr.strip())}")
    entries = status.stdout.split("\0")
    paths: dict[str, str | None] = {}
    index = 0
    while index < len(entries):
        entry = entries[index]
        index += 1
        if len(entry) < 4:
            continue
        if entry[0] in "RC":
            index += 1  # -z puts a rename's source path in the next field
        name = entry[3:]
        candidate = root / name
        paths[name] = (hashlib.sha256(candidate.read_bytes()).hexdigest()
                       if candidate.is_file() and not candidate.is_symlink() else None)
    return paths


REVIEW_DIFF_CHARS = 12000


def session_diff_evidence(doc: dict[str, Any], repo: Path) -> str:
    """Give read-only roles the diff of this session's work, which HowlPlane computes itself.

    Review and acceptance hold no shell, so they could not see what changed or the
    original version of a file, and compatibility requirements went unverified (DOG-027).
    Git runs here with external diff and textconv drivers off, so no repository-configured
    program executes. Changes the user already had uncommitted when the session began are
    named separately, so they are never judged as the implementer's work.
    """
    try:
        root = Path(git(repo, "rev-parse", "--show-toplevel")).resolve()
        current = dirty_paths(root)
        has_head = subprocess.run(["git", "-C", str(root), *guarded_git_args(["rev-parse", "--verify", "-q", "HEAD"])],
                                  capture_output=True, text=True, timeout=20).returncode == 0
    except (OSError, ValueError, subprocess.SubprocessError):
        return ""
    base = doc.get("base_dirty") or {}
    untouched = sorted(name for name in current if name in base and current[name] == base[name])
    session = sorted(name for name in current if name not in untouched)
    if not session and not untouched:
        return ""
    lines = [" HowlPlane computed this session's changes against the last commit (HEAD); you cannot run git yourself, "
             "so use this to see what changed and the original lines, and Read files for full context."]
    if untouched:
        lines.append("\nUncommitted changes the user already had before this session began, untouched by it (not the "
                     "implementer's work; do not judge them): " + ", ".join(untouched))
    mixed = sorted(name for name in session if name in base)
    if mixed:
        lines.append("\nThese files already had uncommitted user changes before this session; their diff below includes "
                     "those user changes as well: " + ", ".join(mixed))
    tracked = [name for name in session if has_head and subprocess.run(
        ["git", "-C", str(root), *guarded_git_args(["cat-file", "-e", f"HEAD:{name}"])], capture_output=True, timeout=20).returncode == 0]
    added = [name for name in session if name not in tracked]
    if added:
        lines.append("\nNew files (not in HEAD; Read them): " + ", ".join(added))
    if tracked:
        try:
            diff = git(root, "diff", "HEAD", "--no-ext-diff", "--no-textconv", "--no-color", "--", *tracked)
        except ValueError:
            diff = ""
        if len(diff) > REVIEW_DIFF_CHARS:
            diff = diff[:REVIEW_DIFF_CHARS] + "\n[... diff truncated by HowlPlane; Read the files for the rest ...]"
        # Not redacted: the diff is never persisted, and the reviewer can Read the same files. Redacting it
        # only showed the reviewer text that is not in the repository (DOG-030: a README placeholder
        # `API_TOKEN='paste-the-printed-token-here'` arrived as `API_TOKEN='[REDACTED]'`).
        lines.append("\n--- diff of changed tracked files against HEAD ---\n" + diff + "\n--- end of diff ---")
    return "".join(lines)


@contextmanager
def locked(root: Path):
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(root, 0o700)
    with (root / ".lock").open("a+") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def path_for(root: Path, session_id: str) -> Path:
    if not re.fullmatch(r"[0-9a-f]{32}", session_id):
        raise ValueError("Invalid session ID")
    return root / f"{session_id}.json"


def save(path: Path, document: dict[str, Any], token: str) -> None:
    current = safe_load_json(path) if path.exists() else None
    if current and current.get("lease", {}).get("token") != token:
        raise ValueError("Coordinator lease changed; stale assignment rejected")
    clean = json.loads(redact(json.dumps(document)))
    secure_write(path, clean)


def secure_write(path: Path, document: dict[str, Any]) -> None:
    descriptor, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w") as handle:
            json.dump(json.loads(redact(json.dumps(document))), handle, indent=2)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def active_sessions(root: Path, repo: Path, include_terminal: bool = False) -> list[dict[str, Any]]:
    sessions = []
    for path in root.glob("[0-9a-f]*.json"):
        doc = safe_load_json(path)
        if isinstance(doc, dict) and doc.get("schema") == SCHEMA and doc.get("repository") == str(repo) and (include_terminal or is_resumable(doc)):
            sessions.append(doc)
    return sorted(sessions, key=lambda item: str(item.get("created_at", "")), reverse=True)



class OrchestrateRequestError(ValueError):
    """A request the user can correct: invalid arguments or a conflict with session state (DOG-043).

    Reported as an operator error with a next step, never as a suspected HowlPlane bug. A ValueError
    subclass, so callers that already catch ValueError are unaffected.
    """

    def __init__(self, message: str, next_action: str | None = None, command: str | None = None):
        super().__init__(message)
        self.next_action = next_action
        self.command = command


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def verification_command(value: Any, repo: Path | None = None, *, literal: bool = False) -> list[str] | None:
    """Normalize CLI command text, preserving Factory argv and existing executables."""
    if not value:
        return None
    command = list(value)
    if literal:
        return command
    try:
        if len(command) == 1:
            # The outer shell removes quotes around both a command string and a
            # path with spaces. An existing executable takes precedence.
            token = command[0]
            paths = [Path(token)] if os.path.dirname(token) else [Path(entry) / token for entry in os.get_exec_path()]
            executables = [(repo or Path.cwd()) / path for path in paths]
            if not any(os.path.isfile(path) and os.access(path, os.X_OK) for path in executables):
                command = shlex.split(token)
        if not command or not command[0]:
            raise ValueError("needs a command")
    except ValueError as exc:
        raise OperatorFailure(OperatorError(
            "INVALID_VERIFICATION_COMMAND", f"--verify {exc}",
            "A single CLI command is parsed using shell quoting rules.",
            'Supply a non-empty command with balanced quotes, for example --verify "python3 -m pytest -q"',
        )) from exc
    return command


def verification_commands(value: Any, repo: Path | None = None, *, literal: bool = False) -> list[list[str]]:
    """Normalize one or more CLI --verify values, preserving flat argv lists."""
    if not value:
        return []
    items = list(value)
    entries = items if isinstance(items[0], (list, tuple)) else [items]
    commands = [verification_command(entry, repo, literal=literal) for entry in entries]
    return [command for command in commands if command]


def verify_commands(doc: dict[str, Any]) -> list[list[str]]:
    """Return the session's ordered verification commands, keeping single-command docs working."""
    commands = doc.get("verify_commands")
    if commands:
        return [list(item) for item in commands]
    single = doc.get("verify_command")
    return [list(single)] if single else []


def commands_text(commands: Sequence[Sequence[str]], *, backticks: bool = False, sep: str = " ; ") -> str:
    """Format verification commands for progress lines, reports, and prompts."""
    parts = [f"`{shlex.join(command)}`" if backticks else shlex.join(command) for command in commands]
    return sep.join(parts)


def live_lease(doc: dict[str, Any]) -> bool:
    """True while another process still holds this session's coordinator lease."""
    lease = doc.get("lease") or {}
    if time.time() - lease.get("renewed_at", 0) >= LEASE_TTL_SECONDS or lease.get("pid", 0) == os.getpid():
        return False
    try:
        os.kill(lease["pid"], 0)
    except (ProcessLookupError, KeyError, TypeError, ValueError):
        return False
    except PermissionError:
        return True
    return True


@contextmanager
def lease_heartbeat(
    doc: dict[str, Any],
    path: Path,
    token: str,
    *,
    interval: float | None = None,
    clock: Callable[[], float] | None = None,
):
    """Periodically renew ONLY lease.renewed_at on disk while verification runs.

    Loads and saves the persisted manifest under locked(path.parent) so
    in-memory doc mutations (such as appending to doc['tests']) never race with
    disk writes and a superseded lease token is never overwritten.
    """
    wait_interval = LEASE_RENEW_INTERVAL_SECONDS if interval is None else float(interval)
    if wait_interval <= 0:
        raise ValueError("Lease heartbeat interval must be positive")
    read_clock = clock if clock is not None else (lambda: time.time())
    lease_path = Path(path)
    stop = threading.Event()
    last_renewed: float | None = None
    token_lost = False

    def renew_once() -> bool:
        nonlocal last_renewed, token_lost
        try:
            with locked(lease_path.parent):
                if stop.is_set():
                    return False
                current = safe_load_json(lease_path) if lease_path.exists() else None
                if not isinstance(current, dict):
                    token_lost = True
                    return False
                current_lease = current.get("lease")
                if not isinstance(current_lease, dict) or current_lease.get("token") != token:
                    token_lost = True
                    return False
                renewed_at = read_clock()
                current_lease["renewed_at"] = renewed_at
                save(lease_path, current, token)
                last_renewed = renewed_at
                return True
        except ValueError:
            token_lost = True
            return False
        except OSError:
            return True

    def loop() -> None:
        while not stop.wait(wait_interval):
            if not renew_once():
                return

    # Lock and renew before the first verification command. The incoming lease
    # may be close to expiry after a long worker assignment.
    if not renew_once() or last_renewed is None:
        raise OrchestrateRequestError("Coordinator lease changed or could not be renewed; verification refused")
    session_tag = str(doc.get("id", "session"))[:8]
    thread = threading.Thread(target=loop, name=f"howl-lease-{session_tag}", daemon=True)
    thread.start()
    try:
        yield thread
    finally:
        stop.set()
        if thread is not threading.current_thread():
            thread.join(timeout=5.0)
        if last_renewed is not None and not token_lost:
            doc_lease = doc.get("lease")
            if isinstance(doc_lease, dict) and doc_lease.get("token") == token:
                doc_lease["renewed_at"] = last_renewed


def supersede(root: Path, session_id: str, reason: str, replaced_by: str) -> dict[str, Any]:
    """Retire one resumable session in favour of replacement work.

    Unlike ``discard``, the manifest is kept: it becomes ``SUPERSEDED`` history
    that records why and by what it was replaced, and it no longer owns its
    worktree. A session that is not resumable, or whose coordinator is still
    alive, is refused rather than taken over.
    """
    with locked(root):
        path = path_for(root, session_id)
        if not path.exists():
            raise OrchestrateRequestError(f"Session {session_id} does not exist")
        doc = safe_load_json(path)
        if not isinstance(doc, dict) or doc.get("schema") != SCHEMA:
            raise OrchestrateRequestError(f"Session {session_id} is not an orchestration session")
        if not is_resumable(doc):
            raise OrchestrateRequestError(f"Session {session_id} is {doc.get('status')}, not resumable; nothing to supersede")
        if live_lease(doc):
            raise OrchestrateRequestError(f"Session {session_id} has a live coordinator lease")
        doc["superseded"] = {"at": now(), "reason": reason, "replaced_by": replaced_by,
                             "previous_status": doc.get("status"), "previous_stage": doc.get("stage")}
        doc["status"] = SUPERSEDED
        secure_write(path, doc)
    return doc


def discover_models(agent: str) -> list[str]:
    """Read only advertised lists. A silent CLI default remains UNKNOWN."""
    try:
        return agent_readiness.routing_models(agent)
    except (OSError, ValueError):
        return []



def discover_explicit_models(agent: str) -> list[str]:
    """Use the advertised list for a named selection, with the same probe failure semantics."""
    try:
        return agent_readiness.routing_models(agent, explicit=True)
    except (OSError, ValueError):
        return []


def explicit_model_agents(role_models: dict[str, dict[str, str]],
                          fallbacks: dict[str, list[str]]) -> set[str]:
    selected = {agent for models in role_models.values() for agent, model in models.items()
                if model not in {"AUTO", "UNKNOWN"}}
    selected.update(agent for role, items in fallbacks.items() if role != "acceptance"
                    for agent, model in (item.split(":", 1) for item in items)
                    if model not in {"AUTO", "UNKNOWN"})
    return selected


def inventory(availability: dict[str, str], repo: Path | None = None,
              policy: str | None = None,
              explicit_model_agents: set[str] | None = None) -> dict[str, dict[str, Any]]:
    """Session start inventory. Cached readiness evidence informs it; nothing here sends a prompt.

    `local_only` forbids hosted egress, and every agent here is a hosted CLI, so
    none is dispatchable in that mode -- the same verdict the doctor and the
    provider pool give. With a repository, each agent also carries its vendor
    trust state for that workspace, read from local files only, next to its
    effective readiness under the session's workspace trust policy.
    """
    policy = policy or workspace_trust.resolve_policy()["policy"]
    readiness = agent_readiness.cached_summaries()
    hosted = agent_readiness.hosted_probes_allowed()
    found = {}
    for agent in AGENTS:
        installed = shutil.which(BINARIES[agent]) is not None
        requested = availability.get(agent, "AUTO").upper()
        state = "RESERVED" if requested == "RESERVED" else "AVAILABLE" if installed and requested != "UNAVAILABLE" else "UNAVAILABLE"
        if state == "AVAILABLE" and not hosted:
            state = "UNAVAILABLE"
        evidence = readiness.get(agent)
        capabilities = unknown_capabilities("CLI metadata does not confirm unattended execution")
        if evidence and evidence["unattended_execution"] is not None:
            capabilities.update({"unattended_execution": evidence["unattended_execution"],
                                 "reason": f"agent readiness: {evidence['unattended_source']}",
                                 "evidence_time": evidence["last_verified_at"], "scope": "readiness cache"})
        if state == "AVAILABLE" and evidence:
            # Only fresh, negative, agent-wide evidence removes an agent; UNKNOWN never does.
            if evidence["authenticated"] is False or evidence["capacity"]["state"] in {"QUOTA_EXHAUSTED", "SESSION_EXHAUSTED", "RATE_LIMITED"}:
                state = "UNAVAILABLE"
            elif capabilities["unattended_execution"] is False:
                state = "DEGRADED"
        found[agent] = {
            "backend": BINARIES[agent],
            "installed": installed,
            "callable": installed,
            "state": state,
            "models": discover_models(agent) if installed and hosted and requested != "RESERVED" else [],
            "advertised_models": (
                discover_explicit_models(agent)
                if installed and hosted and requested == "AUTO"
                and agent in (explicit_model_agents or set()) else []
            ),
            "capabilities": capabilities,
            "capacity": {},
            "readiness": readiness_digest(evidence),
        }
        if not hosted and installed:
            found[agent]["unavailable_reason"] = agent_readiness.LOCAL_ONLY_DETAIL
        if repo is not None and installed:
            trust = workspace_trust.check(agent, repo)
            verdict = workspace_trust.effective(agent, trust["state"], policy)
            found[agent]["workspace_trust"] = {
                **{key: trust.get(key) for key in (
                    "state", "workspace", "scope", "covering_path", "detail", "source", "checked_at")},
                "policy": policy, "effective_state": verdict["effective_state"],
                "mechanism": verdict["mechanism"]}
    return found


def readiness_digest(evidence: dict[str, Any] | None) -> dict[str, Any]:
    """The routing-relevant slice of cached readiness, kept on the session record."""
    if not evidence:
        return {"live_smoke": "NOT_RUN", "verified_at": None, "capacity_state": "UNKNOWN", "model_limits": []}
    return {"live_smoke": evidence["live_smoke"]["status"], "verified_at": evidence["live_smoke"]["verified_at"],
            "capacity_state": evidence["capacity"]["state"],
            "model_limits": [f"{item['model']}:{item['state']}" for item in evidence["capacity"]["limits"] if item.get("model")]}


def selection_evidence(doc: dict[str, Any], agent: str) -> str:
    """Observable facts behind an AUTO choice; no subjective ranking."""
    state = agent_record(doc, agent)
    unattended = state["capabilities"]["unattended_execution"]
    readiness = state.get("readiness") or readiness_digest(None)
    smoke = readiness.get("live_smoke", "NOT_RUN")
    age = agent_readiness.age_seconds(readiness.get("verified_at"))
    smoke_text = {"NOT_RUN": "not run", "STALE": "stale"}.get(smoke, smoke.lower())
    if smoke == "PASS" and age is not None:
        smoke_text = f"passed {agent_readiness._duration(age)} ago"
    return (f"unattended {({True: 'verified', False: 'interactive-only (explicit override)', None: 'unverified'})[unattended]}"
            f" · live smoke {smoke_text} · capacity {readiness.get('capacity_state', 'UNKNOWN')}")


class SessionStateInvalid(ValueError):
    """A manifest that cannot be normalized without guessing at its evidence."""


def unknown_capabilities(reason: str = "No unattended execution evidence recorded") -> dict[str, Any]:
    return {"unattended_execution": None, "reason": reason, "evidence_time": None, "scope": "session"}


def normalize_agent(agent: str, record: Any) -> dict[str, Any]:
    """Bring one agent record to the v2 shape. Missing evidence is UNKNOWN, never AVAILABLE."""
    if not isinstance(record, dict) or record.get("state") not in AGENT_STATES:
        raise SessionStateInvalid(f"Agent record for {agent} is malformed")
    record.setdefault("backend", BINARIES.get(agent, agent))
    record.setdefault("installed", False)
    record.setdefault("callable", record["installed"])
    for field in ("models", "advertised_models"):
        if not isinstance(record.get(field), list):
            record[field] = []
    capabilities = record.get("capabilities")
    if not isinstance(capabilities, dict) or capabilities.get("unattended_execution") not in (None, True, False):
        record["capabilities"] = unknown_capabilities()
    else:
        for key, value in unknown_capabilities().items():
            capabilities.setdefault(key, value)
    capacity = record.get("capacity")
    record["capacity"] = {
        role: entry for role, entry in (capacity.items() if isinstance(capacity, dict) else ())
        if isinstance(entry, dict) and entry.get("state") in {"EXHAUSTED", "FAILED"} and entry.get("reason")
    }
    return record


def agent_record(doc: dict[str, Any], agent: str) -> dict[str, Any]:
    """Normalized access to an agent. An agent the manifest never recorded is UNAVAILABLE."""
    agents = doc["agents"]
    if agent not in agents:
        agents[agent] = {"backend": BINARIES.get(agent, agent), "installed": False, "callable": False,
                         "state": "UNAVAILABLE", "models": [],
                         "capabilities": unknown_capabilities("Agent absent from session manifest"), "capacity": {}}
    return normalize_agent(agent, agents[agent])


def normalize_session(doc: Any) -> list[str]:
    """Validate and migrate a loaded manifest in place; return migration notes for progress."""
    if not isinstance(doc, dict) or doc.get("schema") != SCHEMA:
        raise SessionStateInvalid("Manifest is not an orchestration session")
    missing = [key for key in REQUIRED_KEYS if key not in doc]
    if missing:
        raise SessionStateInvalid(f"Manifest lacks required fields: {', '.join(missing)}")
    if not isinstance(doc["agents"], dict) or not isinstance(doc["attempts"], list) or not isinstance(doc["lease"], dict) or "token" not in doc["lease"]:
        raise SessionStateInvalid("Manifest agents, attempts, or lease are malformed")
    if any(not isinstance(item, dict) or not {"stage", "agent", "model"} <= item.keys() for item in doc["attempts"]):
        raise SessionStateInvalid("Manifest attempt history is malformed")
    version = doc.get("schema_version", 1)
    if not isinstance(version, int) or not 1 <= version <= SCHEMA_VERSION:
        raise SessionStateInvalid(f"Unsupported session schema version {version!r}")
    for key, default in (("constraints", []), ("role_models", {}), ("fallbacks", {}), ("model_states", {}),
                         ("known_models", {}), ("tests", []), ("reroutes", []), ("capability_notices", []),
                         ("timed_out_assignments", []), ("execution_budget", {})):
        if not isinstance(doc.get(key), type(default)):
            doc[key] = default
    if version < 3:
        doc["execution_budget"] = {role: LEGACY_EXECUTION_BUDGET_SECONDS for role in ROLES}
    else:
        try:
            doc["execution_budget"] = {**default_execution_budget(), **validate_execution_budget(doc["execution_budget"])}
        except ValueError as error:
            raise SessionStateInvalid(str(error)) from error
    doc["lease"].setdefault("pid", 0)
    doc["lease"].setdefault("renewed_at", 0)
    for agent in list(doc["agents"]):
        normalize_agent(agent, doc["agents"][agent])
    for agent in AGENTS:
        agent_record(doc, agent)
    if version == SCHEMA_VERSION:
        return []
    # v1 recorded failures only in the attempt log. Replaying that log restores
    # the session's hard-failure evidence; successes are not replayed as
    # positive capability claims, they only clear an earlier same-role failure.
    for attempt in doc["attempts"]:
        agent, role = attempt["agent"], attempt["stage"]
        if agent not in AGENTS:
            continue
        # v2 already holds the replayed outcome of every other attempt.
        if attempt.get("state") == "SUCCEEDED" and version == 1:
            agent_record(doc, agent)["capacity"].pop(role, None)
        elif attempt.get("failure") in ATTEMPT_TIMEOUT_FAILURES:
            record_timeout(doc, role, agent, attempt["model"], LEGACY_EXECUTION_BUDGET_SECONDS,
                           attempt.get("timeout_source"), attempt.get("finished_at"))
        elif attempt.get("failure") and version == 1:
            record_failure(doc, agent, role, attempt["model"], attempt["failure"], attempt.get("finished_at"))
    # v2 recorded a budget stop as role capacity EXHAUSTED. It was attempt
    # evidence all along: keep it as such and undo the degradation it caused.
    for agent in AGENTS:
        state = agent_record(doc, agent)
        for role, entry in list(state["capacity"].items()):
            if entry["reason"] in ATTEMPT_TIMEOUT_FAILURES:
                del state["capacity"][role]
                record_timeout(doc, role, agent, entry.get("model", "UNKNOWN"), LEGACY_EXECUTION_BUDGET_SECONDS,
                               None, entry.get("evidence_time"))
        if (state["state"] == "DEGRADED" and not state["capacity"]
                and state["capabilities"]["unattended_execution"] is not False):
            state["state"] = "AVAILABLE"
    doc["schema_version"] = SCHEMA_VERSION
    doc.setdefault("migrations", []).append({"from": version, "to": SCHEMA_VERSION, "at": now()})
    return [f"Session manifest normalized from schema v{version} → v{SCHEMA_VERSION}"]


def record_capability_failure(doc: dict[str, Any], agent: str, reason: str, at: str | None = None) -> None:
    state = agent_record(doc, agent)
    if state["state"] == "AVAILABLE":
        state["state"] = "DEGRADED"
    state["capabilities"].update({"unattended_execution": False, "reason": reason, "evidence_time": at or now(), "scope": "session"})


def record_capability_success(doc: dict[str, Any], agent: str) -> None:
    state = agent_record(doc, agent)
    state["state"] = "AVAILABLE"
    state["capabilities"].update({"unattended_execution": True, "reason": "Successful unattended session invocation",
                                  "evidence_time": now(), "scope": "session"})


def permission_grant_gap(result: Any, stage: str) -> list[str]:
    """Commands HowlPlane never granted, when they alone stopped a worker in a mutating role.

    A refusal of named Bash commands outside the derived profile (a greenfield test run, or
    re-running an existing test suite to validate work in progress) shows HowlPlane's grant
    was missing; it says nothing about whether the agent edits unattended. DOG-018 required
    the worker to have changed files first, but validating existing work correctly changes
    nothing, and a refused `python3 -m pytest` then marked a proven Claude interactive-only
    in every repository (DOG-040). An edit tool refusal, or a denial that names no command,
    is still capability evidence. Returns [] when this is not a pure grant gap.
    """
    metadata = getattr(result, "metadata", None) or {}
    commands = [str(command) for command in metadata.get("denied_commands") or []]
    if not (is_mutating_role(stage) and commands and metadata.get("denied_tools") == ["Bash"]
            and not metadata.get("unnamed_denials")):
        return []
    return commands


def record_failure(doc: dict[str, Any], agent: str, role: str, model: str, failure: str, at: str | None = None,
                   grant_gap: bool = False, reset_at: str | None = None) -> dict[str, Any] | None:
    """Apply one failed attempt to session evidence. Returns the role exclusion it created, if any."""
    state = agent_record(doc, agent)
    if failure in ATTEMPT_TIMEOUT_FAILURES:
        # Attempt evidence only; `record_timeout` bars the identical retry.
        return None
    if failure in WORKSPACE_TRUST_FAILURES:
        policy = session_trust_policy(doc)
        state["workspace_trust"] = {"state": workspace_trust.TRUST_REQUIRED, "workspace": doc.get("repository"),
                                    "role": role, "source": "orchestrate session", "detected_at": at or now(),
                                    "policy": policy, "mechanism": workspace_trust.mechanism(agent, policy)}
        return None
    if failure == "EXECUTION_PERMISSION_REQUIRED" and is_mutating_role(role) and not grant_gap:
        # A denial in a read-only role means the worker reached for a tool that
        # role never holds. It says nothing about unattended mutation, so it
        # must not take the agent out of every other role (DOG-004). Nor does a
        # denial of an ungranted command after real edits (DOG-018); that
        # attempt still excludes the agent from this role below.
        record_capability_failure(doc, agent, failure, at)
    if failure in UNAVAILABLE_FAILURES:
        state["state"] = "UNAVAILABLE"
    if failure in MODEL_LIMIT_FAILURES:
        doc["model_states"][f"{agent}:{model}"] = "EXHAUSTED"
        if model == "UNKNOWN":
            state["state"] = "UNAVAILABLE"
    if failure not in CAPACITY_FAILURES and failure not in ROLE_FAILURES:
        return None
    if state["state"] == "AVAILABLE":
        state["state"] = "DEGRADED"
    entry = {"state": "EXHAUSTED" if failure in CAPACITY_FAILURES else "FAILED", "reason": failure,
             "model": model, "evidence_time": at or now(), "scope": "session"}
    if failure == "SESSION_LIMIT" and reset_at:
        entry["reset_at"] = reset_at
    state["capacity"][role] = entry
    return entry


def capacity_reason(entry: dict[str, Any]) -> str:
    reason = {"SESSION_LIMIT": "session limit reached"}.get(entry["reason"], f"failed earlier this session ({entry['reason']})")
    return f"{reason}; resets {entry['reset_at']}" if entry.get("reset_at") else reason


def default_execution_budget() -> dict[str, int]:
    return dict(DEFAULT_EXECUTION_BUDGETS)


def validate_execution_budget(budget: dict[str, Any]) -> dict[str, int]:
    """A finite per-role deadline. Anything outside 1..MAX is refused, never clamped."""
    checked = {}
    for role, seconds in budget.items():
        if role not in ROLES:
            raise OrchestrateRequestError(f"Unknown execution budget role {role!r}")
        if isinstance(seconds, bool) or not isinstance(seconds, int) or not 1 <= seconds <= MAX_EXECUTION_BUDGET_SECONDS:
            raise OrchestrateRequestError(f"Execution budget for {role} must be 1..{MAX_EXECUTION_BUDGET_SECONDS} seconds")
        checked[role] = seconds
    return checked


def parse_execution_budget(values: list[str] | None) -> dict[str, int]:
    """Parse repeatable `role=seconds` (or a bare `seconds` for every role)."""
    parsed: dict[str, int] = {}
    for value in values or []:
        role, _, seconds = value.rpartition("=")
        if not seconds.strip().isdigit():
            raise OrchestrateRequestError("Expected --execution-budget role=seconds or seconds")
        for target in ([role.strip()] if role else ROLES):
            parsed[target] = int(seconds)
    return validate_execution_budget(parsed)


def execution_budget(doc: dict[str, Any], role: str) -> int:
    return doc.get("execution_budget", {}).get(role, DEFAULT_EXECUTION_BUDGETS.get(role, DEFAULT_EXECUTION_BUDGET_SECONDS))


def parse_role_model_triples(value: str) -> list[tuple[str, str, str]]:
    if not value or value == "AUTO":
        return []
    result = []
    for item in value.split(","):
        parts = item.strip().split(":", 2)
        if len(parts) != 3 or parts[0] not in ROLES or parts[1] not in AGENTS:
            raise OrchestrateRequestError("Expected role:agent:model")
        result.append((parts[0], parts[1], parts[2]))
    return result


def timeout_signature(doc: dict[str, Any], role: str, agent: str, model: str, budget: int | None = None) -> str:
    """Identity of an assignment. Changing its scope, worker, model, or deadline yields a new one."""
    import hashlib
    identity = {"goal": doc["goal"], "constraints": doc["constraints"], "role": role, "agent": agent, "model": model,
                "budget": execution_budget(doc, role) if budget is None else budget}
    return hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()[:16]


def record_timeout(doc: dict[str, Any], role: str, agent: str, model: str, budget: int,
                   source: str | None = None, at: str | None = None) -> None:
    signature = timeout_signature(doc, role, agent, model, budget)
    ledger = doc.setdefault("timed_out_assignments", [])
    if any(item.get("signature") == signature for item in ledger):
        return
    ledger.append({"signature": signature, "stage": role, "agent": agent, "model": model,
                   "execution_budget_seconds": budget, "timeout_source": source, "at": at or now()})


def timed_out(doc: dict[str, Any], role: str, agent: str, model: str) -> bool:
    """True when this exact assignment already hit its deadline and would run again unchanged."""
    signature = timeout_signature(doc, role, agent, model)
    return any(item.get("signature") == signature for item in doc.get("timed_out_assignments", []))


def session_trust_policy(doc: dict[str, Any]) -> str:
    """The workspace trust policy this session dispatches under (resolved at setup and on resume)."""
    return (doc.get("workspace_trust_policy") or {}).get("policy") or workspace_trust.resolve_policy()["policy"]


def workspace_trust_block(doc: dict[str, Any], agent: str) -> str | None:
    """Why this session's workspace refuses the agent, or None. Scoped to the workspace, never the agent."""
    record = agent_record(doc, agent)
    trust = record.get("workspace_trust") or {}
    if trust.get("state") != workspace_trust.TRUST_REQUIRED:
        return None
    policy = session_trust_policy(doc)
    if trust.get("source") == "vendor trust store" and trust.get("workspace"):
        # A pre-dispatch verdict from local files: an operator may have prepared
        # the workspace since (for example, before `resume`).
        current = workspace_trust.check(agent, trust["workspace"])
        if current["state"] == workspace_trust.READY:
            record["workspace_trust"] = {**trust, "state": current["state"], "covering_path": current["covering_path"],
                                         "checked_at": current["checked_at"]}
            return None
        if workspace_trust.effective(agent, current["state"], policy)["effective_state"] == workspace_trust.READY:
            # The vendor still does not trust it; this policy's audited flag makes it usable.
            return None
    elif agent_readiness.binding_refusal(agent, trust, policy) is None:
        # Refused without the flag this policy now supplies: that refusal says nothing about the new invocation.
        return None
    # A refusal the CLI returned under this same invocation stays binding: no retry in this folder.
    return (f"workspace trust required for {trust.get('workspace') or doc.get('repository')} "
            f"(policy {policy}; run howlplane factory prepare or choose --workspace-trust bypass)")


def capability_skip_reason(doc: dict[str, Any], agent: str, role: str) -> str | None:
    state = agent_record(doc, agent)
    if state["state"] == "RESERVED":
        return "reserved"
    trust_block = workspace_trust_block(doc, agent)
    if trust_block:
        # An explicit orchestrator choice cannot answer a vendor trust prompt.
        return trust_block
    # A role hard failure outranks an explicit orchestrator choice: selecting an
    # agent is not consent to burn another call on capacity it just exhausted.
    if role in state["capacity"]:
        return capacity_reason(state["capacity"][role])
    if role in READ_ONLY_ROLES and agent in READ_ONLY_UNENFORCED:
        if role != "review" and doc.get("requested_orchestrator") == agent:
            return "explicit override"
        return "its CLI does not enforce read-only operation"
    if state["capabilities"]["unattended_execution"] is not False:
        return None
    if doc.get("requested_orchestrator") == agent:
        return "explicit override"
    return "unattended execution unavailable"


def exclusions(doc: dict[str, Any], role: str) -> list[dict[str, str]]:
    """Why each agent is not a candidate for this role, for the terminal explanation."""
    eligible = {agent for agent, _ in candidates(doc, role)}
    found = []
    for agent in AGENTS:
        state = agent_record(doc, agent)
        if agent in eligible and not (role == "review" and agent == doc.get("implementer")):
            continue
        reason = capability_skip_reason(doc, agent, role)
        if reason in (None, "explicit override"):
            if role == "review" and agent == doc.get("implementer"):
                reason = "implemented this change; audit must be independent"
            elif state["state"] == "UNAVAILABLE":
                reason = "unavailable"
            elif role == "acceptance":
                reason = "not the session orchestrator"
            elif any(item["stage"] == role and item["agent"] == agent and timed_out(doc, role, agent, item["model"])
                     for item in doc.get("timed_out_assignments", [])):
                reason = (f"timed out at the {execution_budget(doc, role)}s execution budget; a retry needs a changed "
                          "budget, model, or scope (capacity unaffected)")
            else:
                reason = "no usable model remains"
        found.append({"agent": agent, "reason": reason})
    return found


def candidates(doc: dict[str, Any], role: str) -> list[tuple[str, str]]:
    agents = {agent: agent_record(doc, agent) for agent in AGENTS}
    lead = doc["orchestrator"]
    order = list(AGENTS)
    if lead != "AUTO":
        order.remove(lead)
        order.insert(0, lead)
    if role == "review" and doc.get("implementer") in order:
        order.remove(doc["implementer"])
    if doc["strategy"] == "ECONOMY":
        order.sort(key=lambda value: (value not in ("agy", "cursor"), value != lead))
    elif doc["strategy"] == "QUALITY":
        order.sort(key=lambda value: (value not in ("claude_code", "codex"), value != lead))
    if role in {"planning", "acceptance"} and lead != "AUTO" and lead in order:
        order.remove(lead)
        order.insert(0, lead)
    if (is_mutating_role(role) and doc.get("requested_orchestrator", "AUTO") == "AUTO"
            and doc["strategy"] != "ECONOMY" and IMPLEMENTATION_PREFERENCE in order):
        # Only when the user chose no orchestrator: otherwise the AUTO-selected planner also
        # implements. Claude-implemented sessions converged 1 of 4 under falsifying review,
        # Codex-implemented ones 6 of 6 (DOG-023); the others stay in order as fallbacks.
        order.remove(IMPLEMENTATION_PREFERENCE)
        order.insert(0, IMPLEMENTATION_PREFERENCE)
    if role == "acceptance":
        # Only the orchestrator accepts, unless it has been disqualified for a reason unrelated to
        # the work (capability, availability, capacity). Then the next eligible agent takes over so
        # the session cannot deadlock (DOG-010).
        # A verdict from ANY agent is final until the repository changes: shopping a rejection around
        # until some agent accepts is a false success (run-007, where Codex rejected and Cursor accepted).
        judged = any(agent_record(doc, agent)["capacity"].get("acceptance", {}).get("reason") in VERDICT_FAILURES
                     for agent in AGENTS)
        if lead == "AUTO" or judged:
            order = order[:1]
    selected = []
    for agent in order:
        state = agents[agent]["state"]
        skip_reason = capability_skip_reason(doc, agent, role)
        explicit_override = skip_reason == "explicit override"
        if state == "RESERVED" or state not in {"AVAILABLE", "DEGRADED"}:
            continue
        if skip_reason and not explicit_override:
            continue
        configured = doc["role_models"].get(role, {}).get(agent, "AUTO")
        discovered = agents[agent]["models"]
        if configured != "AUTO":
            if (configured not in discovered and configured not in agents[agent].get("advertised_models", [])
                    and configured not in doc.get("known_models", {}).get(agent, [])):
                continue
            models = [configured]
        else:
            models = discovered or ["UNKNOWN"]
        for model in models[:2]:
            if doc["model_states"].get(f"{agent}:{model}") != "EXHAUSTED" and not timed_out(doc, role, agent, model):
                selected.append((agent, model))
    fallback = [] if role == "acceptance" else doc.get("fallbacks", {}).get(role, [])
    if fallback:
        for item in fallback:
            agent, model = item.split(":", 1)
            skip_reason = capability_skip_reason(doc, agent, role)
            if agents[agent]["state"] == "AVAILABLE" and skip_reason in (None, "explicit override") and (
                model == "UNKNOWN" or model in agents[agent]["models"]
                or model in agents[agent].get("advertised_models", [])
                or model in doc.get("known_models", {}).get(agent, [])
            ) and doc["model_states"].get(item) != "EXHAUSTED" and not timed_out(doc, role, agent, model):
                selected.append((agent, model))
        rank = {item: index for index, item in enumerate(fallback)}
        selected.sort(key=lambda pair: rank.get(f"{pair[0]}:{pair[1]}", len(rank)))
    return list(dict.fromkeys(selected))[:8]


def question(label: str, default: str) -> str:
    answer = input(f"{label} [{default}]: ").strip()
    return answer or default


def verification_timeout(value: Any) -> int | None:
    """`--verify-timeout`: seconds HowlPlane lets the verification command run (CUBS-P-004). Refused, never clamped."""
    if value is None:
        return None
    if not 1 <= int(value) <= MAX_VERIFY_TIMEOUT_SECONDS:
        raise OrchestrateRequestError(f"--verify-timeout must be between 1 and {MAX_VERIFY_TIMEOUT_SECONDS} seconds, got {value}")
    return int(value)


def _explicit_goal(args: argparse.Namespace) -> str | None:
    goal = getattr(args, "goal", None)
    if goal is None:
        return None
    if getattr(args, "input", None) is not None:
        raise OrchestrateRequestError(
            "--goal cannot be combined with positional input or operations",
            "Pass either a positional goal/operation or --goal, not both.",
        )
    cleaned = str(goal).strip()
    if not cleaned:
        raise OrchestrateRequestError(
            "--goal must not be blank",
            "Provide a non-empty goal with --goal.",
        )
    return cleaned


def _missing_goal_error(has_verify: bool) -> OrchestrateRequestError:
    if has_verify:
        return OrchestrateRequestError(
            "A goal is required",
            next_action=(
                "--verify accepts multiple tokens and may have consumed a trailing positional goal. "
                "Put the goal first before --verify, pass it with --goal, or place -- before the positional goal."
            ),
        )
    return OrchestrateRequestError("A goal is required")


def setup(args: argparse.Namespace, repo: Path) -> dict[str, Any]:
    explicit_goal = _explicit_goal(args)
    raw_verify = getattr(args, "verify", None)
    supplied_goal = explicit_goal if explicit_goal is not None else args.input
    interactive = sys.stdin.isatty() and not supplied_goal
    if not supplied_goal and not interactive:
        raise _missing_goal_error(bool(raw_verify))
    verifies = verification_commands(raw_verify, repo, literal=getattr(args, "verify_is_argv", False))
    verify = verifies[0] if verifies else None
    verify_timeout = verification_timeout(getattr(args, "verify_timeout", None))
    goal = supplied_goal or question("1. Goal", "")
    if not goal:
        raise OrchestrateRequestError("A goal is required")
    lead = args.orchestrator or (question("2. Orchestrator (AUTO/agent)", "AUTO") if interactive else "AUTO")
    availability_text = question("3. Agent availability (AUTO or agent=RESERVED,...)", "AUTO") if interactive else "AUTO"
    availability = {agent: "AUTO" for agent in AGENTS}
    if availability_text != "AUTO":
        for item in availability_text.split(","):
            pair = item.strip().split("=", 1)
            if len(pair) != 2 or pair[0] not in AGENTS:
                raise OrchestrateRequestError("Expected agent=RESERVED or agent=UNAVAILABLE")
            availability[pair[0]] = pair[1].upper()
    for agent in AGENTS:
        option = getattr(args, agent)
        if option:
            availability[agent] = option
    strategy = args.strategy or (question("4. Strategy (BALANCED/ECONOMY/QUALITY)", "BALANCED") if interactive else "BALANCED")
    model_text = args.models or (question("5. Role models (AUTO or role:agent:model)", "AUTO") if interactive else "AUTO")
    fallback_text = args.fallbacks or (question("6. Ordered fallback (AUTO or role:agent:model,...)", "AUTO") if interactive else "AUTO")
    failover = args.failover or (question("7. Failover (AUTO REROUTE/OFF)", "AUTO REROUTE") if interactive else "AUTO REROUTE")
    policy = args.policy or (question("8. Execution policy", "PLAN + EXECUTE + INDEPENDENT AUDIT") if interactive else "PLAN + EXECUTE + INDEPENDENT AUDIT")
    if lead != "AUTO" and lead not in AGENTS:
        raise OrchestrateRequestError("Unsupported orchestrator")
    if strategy not in {"BALANCED", "ECONOMY", "QUALITY"} or failover not in {"AUTO REROUTE", "OFF"}:
        raise OrchestrateRequestError("Unsupported strategy or failover policy")
    if policy not in {"PLAN + EXECUTE + INDEPENDENT AUDIT", "PLAN ONLY", "PLAN + EXECUTE"}:
        raise OrchestrateRequestError("Unsupported execution policy")
    if any(value.upper() not in {"AUTO", "RESERVED", "UNAVAILABLE"} for value in availability.values()):
        raise OrchestrateRequestError("Unsupported agent availability")
    role_models: dict[str, dict[str, str]] = {}
    for role, agent, model in parse_role_model_triples(model_text):
        role_models.setdefault(role, {})[agent] = model
    fallbacks: dict[str, list[str]] = {}
    for role, agent, model in parse_role_model_triples(fallback_text):
        fallbacks.setdefault(role, []).append(f"{agent}:{model}")
    budget = {**default_execution_budget(), **parse_execution_budget(getattr(args, "execution_budget", None))}
    snapshot = evidence(repo)
    token = uuid.uuid4().hex
    resolved_policy = workspace_trust.resolve_policy()
    agents = inventory(availability, Path(snapshot["root"]), resolved_policy["policy"],
                       explicit_model_agents(role_models, fallbacks))
    model_states = {f"{agent}:{limit.rsplit(':', 1)[0]}": "EXHAUSTED"
                    for agent, record in agents.items() for limit in record["readiness"]["model_limits"]}
    if lead != "AUTO" and agents[lead]["state"] != "AVAILABLE":
        record = agents[lead]
        reason = record.get("unavailable_reason") or record["capabilities"].get("reason") or record["state"]
        raise OperatorFailure(OperatorError(
            "ORCHESTRATOR_UNAVAILABLE", f"The selected orchestrator {lead} is not available ({reason}).",
            "HowlPlane's readiness evidence for this agent says it cannot run unattended right now.",
            "Pick another agent, use AUTO, or refresh the evidence for this agent.",
            f"howlplane agents doctor --live --repo {repo}"))
    if lead != "AUTO" and (agents[lead].get("workspace_trust") or {}).get("effective_state") == workspace_trust.TRUST_REQUIRED:
        raise OrchestrateRequestError(f"Selected orchestrator {AGENT_NAMES.get(lead, lead)} does not trust {snapshot['root']} yet "
                         f"(workspace trust policy {resolved_policy['policy']}); prepare it with `howlplane factory prepare` "
                         "or choose `--workspace-trust bypass`")
    session_id = getattr(args, "_factory_session_id", None) or uuid.uuid4().hex
    return {
        "schema": SCHEMA, "schema_version": SCHEMA_VERSION, "id": session_id, "created_at": now(), "repository": snapshot["root"],
        "goal": redact(goal), "constraints": [redact(item) for item in args.constraint],
        "requested_orchestrator": lead, "selected_orchestrator": None if lead == "AUTO" else lead,
        "orchestrator": lead, "agents": agents, "strategy": strategy,
        "role_models": role_models, "fallbacks": fallbacks,
        "failover": failover, "policy": policy, "status": "PLANNED", "stage": "planning",
        "model_states": model_states, "known_models": {}, "attempts": [], "tests": [], "reroutes": [],
        "execution_budget": budget, "timed_out_assignments": [], "workspace_trust_policy": resolved_policy,
        "verify_command": verify, "verify_commands": verifies, "verify_timeout_seconds": verify_timeout,
        "worker_network": bool(getattr(args, "worker_network", False)),
        "repository_evidence": snapshot, "base_dirty": dirty_paths(Path(snapshot["root"])),
        "lease": {"token": token, "pid": os.getpid(), "renewed_at": time.time()},
    }


def verification_command_note(doc: dict[str, Any]) -> str:
    """Say which command(s) verify the session when explicit --verify superseded the plan's (DOG-041).

    The plan excerpt still carries its VERIFY_COMMAND line; two acceptors read it as the session's
    verification command and rejected the work for naming a file that did not exist.
    """
    explicit, planned = verify_commands(doc), doc.get("planned_verify_command")
    if not explicit or not planned or explicit == [list(planned)]:
        return ""
    if len(explicit) == 1:
        return (f" The session's verification command is `{shlex.join(explicit[0])}`, set explicitly by the user; the plan's "
                f"VERIFY_COMMAND `{shlex.join(planned)}` was superseded and HowlPlane did not run it.\n")
    superseded = (f"the plan's single VERIFY_COMMAND `{shlex.join(planned)}` was superseded by that list."
                  if list(planned) in explicit else
                  f"the plan's VERIFY_COMMAND `{shlex.join(planned)}` was superseded and HowlPlane did not run it.")
    return (f" The session's verification commands are {commands_text(explicit, backticks=True)}, "
            f"set explicitly by the user; {superseded}\n")


def audit_evidence_for_acceptance(doc: dict[str, Any]) -> str:
    """Hand the acceptance worker the independent audit it is told to weigh.

    Review verdicts exist only in the session manifest; without them an
    orchestrator that is told to inspect the audit can only reject for missing
    evidence (DOG-002). Superseded findings are included so a later CLEAN
    verdict never silently hides them.
    """
    reviews = [item for item in doc["attempts"] if item.get("stage") == "review" and item.get("verdict_excerpt") is not None]
    if not reviews:
        return ""
    lines = [" Independent audit evidence recorded by HowlPlane (verdicts from reviewers other than you):"]
    for item in reviews:
        no_verdict = item.get("failure") == "AUDIT_NO_VERDICT"
        earlier_round = item.get("rework_round", 0) < doc.get("rework_rounds", 0)
        outcome = ("NO VERDICT (provider returned no text; not a finding, do not treat as unresolved)" if no_verdict else
                   f"FINDINGS FROM REWORK ROUND {item.get('rework_round', 0)}; the implementer was sent back to address them and "
                   "the work was re-reviewed. Judge by the latest review, and check whether these were actually fixed" if earlier_round and item.get("state") != "SUCCEEDED" else
                   "ACCEPTED AS CLEAN" if item.get("state") == "SUCCEEDED" else f"NOT CLEAN ({item.get('failure')})")
        excerpt = item["verdict_excerpt"].strip()[-AUDIT_EVIDENCE_CHARS:] or "(reviewer returned no text)"
        lines.append(f"\n--- {AGENT_NAMES.get(item['agent'], item['agent'])} review, {outcome} ---\n{excerpt}")
    return "".join(lines) + "\n--- end of audit evidence ---"


# Any finding at all used to block the audit, and a falsifying reviewer always
# finds something new, so bounded rework could never converge (DOG-013).
# Non-blocking notes still reach acceptance through the stored verdict text.
REVIEW_VERDICT_CONTRACT = (
    "Classify every finding as BLOCKING or NON-BLOCKING. BLOCKING means: incorrect behavior, a goal requirement "
    "not met, required behavior without working tests, a failing test, or documentation or evidence that is false. "
    "Hardening ideas, style, unlikely edge cases, and residual risks are NON-BLOCKING. End with exactly "
    "AUDIT_STATUS: FINDINGS if any BLOCKING finding remains; otherwise end with exactly AUDIT_STATUS: CLEAN.")


def verification_evidence_for_review(doc: dict[str, Any], *, acceptance: bool = False) -> str:
    """Give read-only roles the checks HowlPlane itself ran on the current tree.

    Read-only reviewers often have no shell, so without this they report the
    test gate as unproven (DOG-014). `doc["tests"]` is cleared whenever the
    repository changes outside the session. Review and acceptance are reached
    only after implementation verification on the same tree; rework returns to
    implementation and verifies again before either role can run. Acceptance
    asks explicitly for the no-run case because absence otherwise looks omitted.
    """
    latest: dict[str, dict[str, Any]] = {}
    for item in doc.get("tests", []):
        # shlex.join: distinct argv lists must not collapse to one key (`./c 'a b'` vs `./c a b`).
        command = item["command"] if isinstance(item["command"], str) else shlex.join(item["command"])
        latest[command] = item
    if not latest and not acceptance:
        return ""
    verification_commands = [command for command in latest if command != "git diff --check"]
    if not verification_commands:
        diff_check = " The repository diff check ran; it is not a test command." if "git diff --check" in latest else ""
        return (" HowlPlane harness evidence: no verification command ran on the current tree."
                + diff_check + "\n")
    lines = [" HowlPlane itself ran these checks on the current tree (harness evidence, not implementer claims):"]
    configured = verify_commands(doc)
    if acceptance and configured:
        if len(configured) == 1:
            lines.append(f"\nThe session's configured verification command is `{shlex.join(configured[0])}`.")
        else:
            quoted = [f"`{shlex.join(command)}`" for command in configured]
            joined = f"{', '.join(quoted[:-1])} and {quoted[-1]}"
            lines.append(f"\nThe session's configured verification commands are {joined}; all must pass.")
    for command, item in latest.items():
        lines.append(f"\n--- `{command}` exit {item['exit_code']} ---\n{item.get('output', '').strip()[-600:]}")
    return "".join(lines) + "\n--- end of verification evidence ---"


PLAN_VERIFY_CONTRACT = (
    " End the plan with one line VERIFY_COMMAND: <the single command, run from the repository root, that will run "
    "the project's automated tests once implemented>, with no pipes, redirections, or chained commands; or "
    "VERIFY_COMMAND: NONE if the goal needs no tests.")
_VERIFY_LINE = re.compile(r"^\s*VERIFY_COMMAND:\s*(.+?)\s*$", re.MULTILINE)


def planned_verify_command(plan: str) -> list[str] | None:
    """The plan's test command, if it named one HowlPlane may grant (DOG-018).

    The implementer of a new repository is granted this command, so it is held to
    the same deny floor as a discovered command: anything that floor refuses,
    or that carries shell operators, is ignored rather than granted.
    """
    matches = _VERIFY_LINE.findall(plan or "")
    if not matches:
        return None
    text = matches[-1].strip().strip("`").strip()
    if not text or text.upper() == "NONE":
        return None
    try:
        command = shlex.split(text)
    except ValueError:
        return None
    if not command or any(marker in text for marker in ("&", ";", "|", "$", "`", ">", "<")):
        return None
    return command if command_to_bash_specifier(command) else None


def implementation_verify_commands(doc: dict[str, Any]) -> list[list[str]]:
    """The test commands the implementer is told about and, for bounded shells, granted."""
    configured = verify_commands(doc)
    if configured:
        return configured
    planned = doc.get("planned_verify_command")
    return [list(planned)] if planned else []


def implementation_verify_command(doc: dict[str, Any]) -> list[str] | None:
    """The first test command the implementer is told about and, for bounded shells, granted."""
    commands = implementation_verify_commands(doc)
    return commands[0] if commands else None


def execute_assignment(doc: dict[str, Any], role: str, agent: str, model: str, repo: Path) -> Any:
    instructions = (
        f"Goal: {doc['goal']}\nRole: {role}. Work only in {repo}. "
        # Told nothing, workers re-ran `howlplane route` and copied this session's manifest, lease token
        # included, into the user's repository to show "the normal Howl workflow" (DOG-025, run-027).
        f"You are working inside HowlPlane orchestration session {doc['id'][:8]}, which is the Howl workflow for "
        "this goal: HowlPlane itself runs planning, routing, independent review, and acceptance. Do not run howl or "
        "howlplane commands, and do not read HowlPlane's state files or copy them into the repository. "
        "Report files changed, tests run, remaining risks, and completion status. "
        "Respect repository rules. Do not commit, push, publish, or change other worktrees. "
        f"Constraints: {'; '.join(doc['constraints']) or 'none'}. "
    )
    plan = doc.get("plan_excerpt")
    if plan and role in {"review", "acceptance"}:
        instructions += ("HowlPlane's planning stage made this approach decision; it is the workflow evidence, so judge the "
                         "work against it and do not require workflow artifacts in the repository:\n" + plan + "\n")
        instructions += verification_command_note(doc)
    if role == "review":
        instructions += ("Independently inspect the current diff and falsify correctness. Do not edit files. "
                         + REVIEW_VERDICT_CONTRACT + verification_evidence_for_review(doc) + session_diff_evidence(doc, repo))
    elif role == "acceptance":
        instructions += "As session orchestrator, inspect implementation, tests, and independent audit. Do not edit files. End with exactly ACCEPTANCE_STATUS: ACCEPTED only if evidence supports the goal; otherwise end with ACCEPTANCE_STATUS: REJECTED."
        instructions += (audit_evidence_for_acceptance(doc)
                         + verification_evidence_for_review(doc, acceptance=True)
                         + session_diff_evidence(doc, repo))
        if (doc.get("rework") or {}).get("source") == "acceptance":
            instructions += (f" An earlier acceptance check rejected the work and the implementer was sent back to address it "
                             f"(rework round {doc['rework']['round']}). Judge the current repository, and check whether "
                             "these reasons were actually resolved:\n" + doc["rework"]["findings"])
    elif role == "implementation":
        if plan:
            instructions += ("HowlPlane's planning stage produced this plan; follow it unless the repository shows it is "
                             "wrong, and say where you departed from it:\n" + plan + "\n")
        instructions += ("If you cannot complete the goal, say so: end with IMPLEMENTATION_STATUS: INCOMPLETE and the "
                         "reason, and do not present partial work as finished. ")
        instructions += ("Implement the goal. Inspect existing partial changes first. Before "
                         "finishing, check that every behavior your documentation promises holds for all inputs it "
                         "covers, error cases included, and that its examples run in the order shown.")
        # Session 4bbeab74 lost four 600 s implementation assignments to full-suite runs and background jobs
        # even though verification already passed; keep workers to the verify command or directly affected tests.
        verifies = implementation_verify_commands(doc)
        if len(verifies) == 1:
            # Backticks delimit it: a bare `-t .` followed by the sentence's full stop was run as `-t ..` (DOG-020).
            test_scope = (
                f" The plan's test command is `{shlex.join(verifies[0])}`. Make it pass: run only that command, "
                "exactly as written and without pipes or redirections, or only the tests directly affected by "
                "your change; do not run the full test suite. Do not start long-running background jobs. "
                "HowlPlane runs the verification command itself after you finish."
            )
        elif len(verifies) > 1:
            test_scope = (
                f" The session's verification commands are {commands_text(verifies, backticks=True)}, run in order; "
                "all must pass. Run only those commands, each exactly as written and without pipes or redirections, "
                "or only the tests directly affected by your change; do not run the full test suite. "
                "Do not start long-running background jobs. "
                "HowlPlane runs the verification commands itself after you finish."
            )
        else:
            test_scope = (
                " Run only the tests directly affected by your change; do not run the full test suite. "
                "Do not start long-running background jobs."
            )
        instructions += test_scope
        if doc.get("rework"):
            source = {"acceptance": "The acceptance check", "verification": "HowlPlane's verification run"}.get(
                doc["rework"].get("source"), "Independent review")
            # A finding is one reproduced instance; patching only that instance left the same false claim for the
            # next review to find, until rework ran out (DOG-021, runs 019 and 021).
            instructions += (f" {source} (rework round {doc['rework']['round']}) found issues with the current work. Treat "
                             "each valid finding as an example of a defect class: fix its root cause, check the other inputs "
                             "and error paths the same code or documented claim covers, and add regression tests for them. "
                             "Run the tests again, keeping to the test scope above, and state which findings you rejected "
                             "and why. If no change is warranted, "
                             "report IMPLEMENTATION_STATUS: NO_CHANGE_REQUIRED with your reasons. Findings:\n"
                             + doc["rework"]["findings"])
        if is_existing_wip_context(doc["goal"], doc.get("constraints", [])):
            instructions += (" Treat current repository changes as intentional work in progress. "
                             "If existing changes completely satisfy the goal and no further edits are required, "
                             "verify them against the tests in the scope above and report "
                             "IMPLEMENTATION_STATUS: NO_CHANGE_REQUIRED.")
    else:
        instructions += "Produce a bounded implementation plan and acceptance criteria. Do not edit files."
        if doc["policy"] != "PLAN ONLY":
            instructions += PLAN_VERIFY_CONTRACT
    if agent == "claude_code" and not is_mutating_role(role):
        # Claude's read-only roles hold Read, Grep and Glob but no shell; a
        # shell attempt is denied and fails the assignment, which then marks
        # the agent interactive-only for the whole session (DOG-004).
        instructions += " Shell commands are unavailable in this role: use only the Read, Grep and Glob tools to inspect files."
    elif agent == "claude_code":
        # Claude's shell is bounded to granted test commands and read-only Git; a
        # refused shell write fails the attempt even if Claude recovers (DOG-018).
        instructions += (" Create and change files only with the Edit and Write tools, and inspect them with Read, Glob "
                         "and Grep: the shell is limited to the project's test commands and read-only git commands, one "
                         "command per call (chained commands are refused), and anything else is refused.")
    if any(item.get("stage") == role and item.get("state") == "TIMED_OUT" and item.get("partial_changes") for item in doc["attempts"]):
        instructions += (" An earlier attempt at this role reached its execution budget and left partial changes: "
                         "inspect and continue them rather than starting over. "
                         "The previous attempt likely ran out of time running tests: keep to the test scope above "
                         "and do not run the full test suite or start long-running background jobs.")
    if model != "UNKNOWN":
        instructions += f" Use model {model} if the CLI supports selecting it; report actual model identity."
    task = TaskSpec(task_id=doc["id"], repository=str(repo), objective=doc["goal"], constraints=doc["constraints"])
    if is_mutating_role(role) and doc.get("worker_network"):
        # Opt-in for goals that must fetch public data; read-only roles never get it (DOG-038).
        task.metadata["worker_network"] = True
    granted_verifies = implementation_verify_commands(doc)
    if is_mutating_role(role) and granted_verifies:
        # A bounded shell (Claude) is granted these commands alongside any it discovers (DOG-018).
        task.metadata["verification_commands"] = granted_verifies
    backend = AgentBackendRegistry.get_backend(agent)
    extra: dict[str, Any] = {}
    parameters = inspect.signature(backend.execute).parameters
    if "workspace_trust_policy" in parameters or any(
            item.kind == inspect.Parameter.VAR_KEYWORD for item in parameters.values()):
        # Built-in CLI backends apply the session's trust policy; a custom
        # backend with a fixed signature keeps its bounded contract.
        extra["workspace_trust_policy"] = session_trust_policy(doc)
    instructions = apply_context_library(instructions, agent) if is_mutating_role(role) else instructions
    budget = execution_budget(doc, role)
    with observe_operation("provider", doc["id"]) as observation:
        result = backend.execute(task, repo, role=role, prompt_override=instructions,
                                 timeout_seconds=budget, model_id=model, **extra)
        if observation is not None and not result.success:
            metadata = getattr(result, "metadata", None) or {}
            if metadata.get(LAUNCH_OUTCOME_KEY) in (LAUNCH_OUTCOME_NOT_INSTALLED, LAUNCH_OUTCOME_SPAWN_FAILED):
                observation.result = "unavailable"
                observation.detail = "dependency"
            elif (metadata.get(TIMEOUT_SOURCE_KEY) in (TIMEOUT_SOURCE_HARNESS, TIMEOUT_SOURCE_BUDGET)
                    or metadata.get(BUDGET_DERIVED_KEY) is True):
                observation.result = "timeout"
            else:
                observation.result = "failed"
    return result


def checkpoint(doc: dict[str, Any], path: Path, token: str, repo: Path) -> None:
    doc["repository_evidence"] = evidence(repo)
    doc["lease"]["renewed_at"] = time.time()
    with locked(path.parent):
        save(path, doc, token)


def derive_verify_command(repo: Path) -> list[str] | None:
    """The repository's own test command, as HowlPlane's project discovery finds it (DOG-009)."""
    try:
        from howlplane.control_plane.project_adapter import ProjectAdapter
        commands = ProjectAdapter.discover(repo).test_commands
    except Exception:
        return None
    return list(commands[0]) if commands else None


def test_output_excerpt(text: str, limit: int = TEST_OUTPUT_CHARS) -> str:
    """Keep the lines that say what failed, plus the tail with the runner's summary."""
    text = redact(text)
    if len(text) <= limit:
        return text
    tail = text[-(limit // 2):]
    lines = text[:-(limit // 2)].splitlines()
    spans: list[tuple[int, int]] = []
    for number, line in enumerate(lines):
        if _FAILURE_LINE.search(line):
            start, end = max(number - 1, 0), min(number + 12, len(lines))
            if spans and start <= spans[-1][1]:
                spans[-1] = (spans[-1][0], end)
            else:
                spans.append((start, end))
    if not spans:
        return "[... earlier output trimmed by HowlPlane ...]\n" + text[-limit:]
    budget, parts = limit - len(tail), []
    for start, end in spans:
        block = "\n".join(lines[start:end])
        if len(block) > budget:
            if not parts:
                parts.append(block[:budget])
            break
        parts.append(block)
        budget -= len(block)
    return "\n[...]\n".join(parts) + "\n[... output trimmed by HowlPlane; tail follows ...]\n" + tail


def run_verification(
    doc: dict[str, Any],
    repo: Path,
    *,
    record_tests: bool = True,
    lease_path: Path | None = None,
    lease_token: str | None = None,
    lease_renew_interval: float | None = None,
    clock: Callable[[], float] | None = None,
) -> dict[str, Any]:
    """Run the session's verification commands in order, recording each in doc['tests'].

    Stops at the first non-zero exit and returns that failing record, or the
    last passing record. A command that cannot start or overruns its deadline
    is a verification result, not a crash: the record says so in place of the
    runner's output. `record_tests=False` runs a pre-check whose result is
    not test evidence because the regular verification runs again afterwards.
    When `lease_path` and `lease_token` are given, renews the persisted
    coordinator lease on a background heartbeat for the duration of the run.
    """
    commands = verify_commands(doc)
    if not commands:
        raise ValueError("No verification command configured")
    # Every verification run, pre-checks included, refreshes the advisory, so any later report or handoff
    # names the gaps of the commands that actually ran.
    record_ci_coverage_gaps(doc, repo, commands)
    timeout = doc.get("verify_timeout_seconds") or VERIFY_TIMEOUT_SECONDS
    tests = doc.setdefault("tests", [])
    record: dict[str, Any] = {}
    heartbeat = (
        lease_heartbeat(doc, lease_path, lease_token, interval=lease_renew_interval, clock=clock)
        if lease_path is not None and lease_token
        else nullcontext()
    )
    with heartbeat:
        for command in commands:
            record = {"command": command, "rework_round": doc.get("rework_rounds", 0)}
            with observe_operation("verification", doc.get("id")) as observation:
                try:
                    verified = subprocess.run(command, cwd=repo, capture_output=True, text=True, timeout=timeout)
                except subprocess.TimeoutExpired as exc:
                    partial = "".join(part.decode(errors="replace") if isinstance(part, bytes) else part
                                      for part in (exc.stdout, exc.stderr) if part)
                    record.update(exit_code=124, timed_out=True, output=test_output_excerpt(
                        f"{partial}\nHowlPlane stopped the command after {timeout}s (raise it with --verify-timeout)."))
                except OSError as exc:
                    record.update(exit_code=127, not_runnable=True, output=redact(f"HowlPlane could not run the command: {exc}"))
                else:
                    record.update(exit_code=verified.returncode, output=test_output_excerpt(verified.stdout + verified.stderr))
                if observation is not None:
                    if record.get("timed_out"):
                        observation.result = "timeout"
                        observation.validation = "unavailable"
                    elif record.get("not_runnable"):
                        observation.result = "unavailable"
                        observation.detail = "dependency"
                        observation.validation = "unavailable"
                    elif record["exit_code"] < 0:
                        observation.result = "interrupted"
                        observation.validation = "unavailable"
                    else:
                        passed = record["exit_code"] == 0
                        observation.result = "ok" if passed else "failed"
                        observation.validation = "passed" if passed else "failed"
            if record_tests:
                tests.append(record)
            if record["exit_code"]:
                return record
    return record


def verification_findings(record: dict[str, Any]) -> dict[str, Any]:
    """Shape a failed verification like a verdict, so it can drive the bounded rework loop."""
    command = record["command"] if isinstance(record["command"], str) else shlex.join(record["command"])
    return {"agent": "howlplane", "stage": "verification",
            "verdict_excerpt": f"HowlPlane ran `{command}` on the implemented tree and it exited {record['exit_code']}. "
                               f"Make it pass. Its output (failures first):\n{record.get('output', '')}"}


def validation_failure_reason(doc: dict[str, Any]) -> str:
    failure = doc["validation_failure"]
    command = failure["command"] if isinstance(failure["command"], str) else shlex.join(failure["command"])
    if failure.get("not_runnable"):
        return f"Configured validation could not run: `{command}` (check the command and its tools are installed)"
    return (f"Configured validation failed: `{command}` exited {failure['exit_code']} after "
            f"{failure['rework_rounds']} of {MAX_REWORK_ROUNDS} rework round(s)")


def begin_rework(doc: dict[str, Any], findings: dict[str, Any]) -> None:
    """Send review findings, an acceptance rejection, or a failed verification back to implementation
    (bounded by MAX_REWORK_ROUNDS)."""
    doc["rework_rounds"] = doc.get("rework_rounds", 0) + 1
    doc["rework"] = {"round": doc["rework_rounds"], "reviewer": findings["agent"], "source": findings["stage"],
                     "findings": findings["verdict_excerpt"], "at": now()}
    doc["previous_implementer"] = doc.pop("implementer", None)
    doc.pop("audit", None)


VERDICT_FAILURES = frozenset({"AUDIT_FINDINGS_OR_UNCONFIRMED", "AUDIT_NO_VERDICT", "ACCEPTANCE_REJECTED_OR_UNCONFIRMED"})


def expire_verdict_exclusions(doc: dict[str, Any]) -> None:
    """Drop review/acceptance exclusions that were verdicts on a repository state that no longer exists.

    A rejection judges one state of the work. Once the repository has changed (for
    example the user fixed what the verdict named), the same agent must be able to
    judge the new state, or `resume` finds no acceptance worker (DOG-007).
    """
    for agent in AGENTS:
        state = agent_record(doc, agent)
        for role in ("review", "acceptance"):
            if state["capacity"].get(role, {}).get("reason") in VERDICT_FAILURES:
                del state["capacity"][role]
        if (state["state"] == "DEGRADED" and not state["capacity"]
                and state["capabilities"]["unattended_execution"] is not False):
            state["state"] = "AVAILABLE"
    doc.pop("audit", None)
    doc.pop("acceptance", None)
    doc.pop("exclusions", None)


def reconcile(doc: dict[str, Any], repo: Path, *, actual: dict[str, Any] | None = None) -> None:
    if doc["attempts"] and doc["attempts"][-1].get("state") == "ASSIGNED":
        doc["attempts"][-1].update({"state": "REVOKED", "failure": "INTERRUPTED_OR_STALE_LEASE", "finished_at": now()})
    if actual is None:
        actual = evidence(repo)
    previous = doc["repository_evidence"]
    if fingerprint(actual) != fingerprint(previous):
        doc["reconciliation"] = {"recorded": fingerprint(previous), "actual": fingerprint(actual), "at": now(), "needs_validation": True}
        doc["tests"] = []
        doc["stage"] = "implementation" if doc["policy"] != "PLAN ONLY" else "planning"
        doc.pop("pending_resume_verification", None)
        expire_verdict_exclusions(doc)
    doc["repository_evidence"] = actual


def run_configured_verification(
    doc: dict[str, Any],
    path: Path,
    token: str,
    repo: Path,
    stages: list[str],
    progress: SessionProgress | None = None,
    *,
    clear_pending_resume: bool = False,
) -> str:
    """Run configured verification commands and handle pass, bounded rework, or handoff."""
    configured = verify_commands(doc)
    record_ci_coverage_gaps(doc, repo, configured, progress)
    if progress:
        progress.configured_validation(configured)
        with progress.waiting():
            verified = run_verification(doc, repo, lease_path=path, lease_token=token)
    else:
        verified = run_verification(doc, repo, lease_path=path, lease_token=token)
    if progress:
        failed_cmd = verified["command"] if isinstance(verified["command"], str) else shlex.join(verified["command"])
        progress.validation(False, "Configured validation passed" if verified["exit_code"] == 0 else
                            f"Configured validation failed: `{failed_cmd}` exited {verified['exit_code']}")
    after = evidence(repo) if clear_pending_resume else None
    if after is not None and fingerprint(doc["repository_evidence"]) != fingerprint(after):
        # This checkpoint's review evidence covers the pre-verification tree.
        # Reconcile before persisting the changed tree so a later resume cannot
        # treat that review as current.
        reconcile(doc, repo, actual=after)
        doc["reconciliation"]["reason"] = "resumed verification changed repository"
        doc["reconciliation"]["verification"] = {
            "command": verified["command"], "exit_code": verified["exit_code"],
        }
        doc["status"] = "HANDOFF REQUIRED"
        checkpoint(doc, path, token, repo)
        if progress:
            progress.blocked("HANDOFF REQUIRED", "Verification changed the repository; resume to validate and review",
                             f"howlplane orchestrate resume --repo {repo}")
        return "handoff"
    if verified["exit_code"]:
        # A failing test is a finding about the implementation, as actionable as a reviewer's;
        # handing off at once left the user to rediscover what HowlPlane had just seen (DOG-026).
        # A command that cannot start is not the implementer's to fix.
        if (not verified.get("not_runnable") and "implementation" in stages
                and doc.get("rework_rounds", 0) < MAX_REWORK_ROUNDS):
            begin_rework(doc, verification_findings(verified))
            doc.pop("validation_failure", None)
            if clear_pending_resume:
                doc["stage"] = "implementation"
                doc.pop("pending_resume_verification", None)
            if progress:
                progress._write("REWORK", f"Round {doc['rework_rounds']} of {MAX_REWORK_ROUNDS}: sending the "
                                          "failed verification back to implementation")
            checkpoint(doc, path, token, repo)
            return "rework"
        doc["status"] = "HANDOFF REQUIRED"
        doc["validation_failure"] = {"command": verified["command"], "exit_code": verified["exit_code"],
                                     "rework_rounds": doc.get("rework_rounds", 0),
                                     "not_runnable": bool(verified.get("not_runnable"))}
        checkpoint(doc, path, token, repo)
        if progress:
            progress.blocked("HANDOFF REQUIRED", validation_failure_reason(doc),
                             f"howlplane orchestrate resume --repo {repo}" if is_resumable(doc) else None)
        return "handoff"
    doc.pop("validation_failure", None)
    if doc.get("reconciliation"):
        doc["reconciliation"]["needs_validation"] = False
    if clear_pending_resume:
        doc.pop("pending_resume_verification", None)
        checkpoint(doc, path, token, repo)
    return "passed"


def record_ci_coverage_gaps(
    doc: dict[str, Any], repo: Path, configured: list[list[str]], progress: SessionProgress | None = None
) -> list[str]:
    # Workflows live at the Git root, which may differ from the directory orchestrate was started in.
    root = Path((doc.get("repository_evidence") or {}).get("root") or doc.get("repository") or repo)
    gaps = uncovered_ci_checks(root, configured)
    doc["ci_coverage_gaps"] = gaps
    # Warn once per distinct gap list actually shown. Tracked apart from the stored gaps, so a quiet refresh
    # (resume replacing --verify, or a disabled progress stream) still lets a later visible run show it, and
    # rework rounds do not repeat it.
    warned = [list(item) for item in doc.get("ci_coverage_warned") or [] if isinstance(item, list)]
    if progress and progress.enabled and gaps and gaps not in warned:
        progress._write(
            "VERIFY",
            f"--verify may not cover CI checks: {', '.join(gaps)}; add another --verify for each",
        )
        doc["ci_coverage_warned"] = [*warned, gaps]
    return gaps


def run(doc: dict[str, Any], path: Path, repo: Path, progress: SessionProgress | None = None) -> int:
    token = doc["lease"]["token"]
    stages = ["planning"] if doc["policy"] == "PLAN ONLY" else ["planning", "implementation"]
    if doc["policy"] == "PLAN + EXECUTE + INDEPENDENT AUDIT":
        stages.append("review")
    if doc["policy"] != "PLAN ONLY":
        stages.append("acceptance")
    if doc.get("verification_only"):
        if doc["stage"] != "acceptance":
            raise OrchestrateRequestError("Verification-only resume requires an acceptance checkpoint")
        stages = ["acceptance"]  # Findings must hand off, never reopen accepted implementation.
        configured = verify_commands(doc)
        if not configured:
            raise OrchestrateRequestError("Verification-only resume requires an explicit verification command")
        record_ci_coverage_gaps(doc, repo, configured, progress)
        before = evidence(repo)
        verified = run_verification(doc, repo, lease_path=path, lease_token=token)
        changed = before != evidence(repo)
        if changed or verified["exit_code"]:
            doc["status"] = "HANDOFF REQUIRED"
            # A change cannot be pinned on one command: the repository is compared once, after all of them ran.
            doc["validation_failure"] = {"command": verified["command"] if verified["exit_code"] else
                                         commands_text(verify_commands(doc)),
                                         "exit_code": verified["exit_code"],
                                         "rework_rounds": doc.get("rework_rounds", 0),
                                         "reason": "verification changed accepted repository" if changed and not
                                         verified["exit_code"] else "verification failed or changed accepted repository"}
            checkpoint(doc, path, token, repo)
            return report(doc)
    if (doc.get("pending_resume_verification")
            and doc["stage"] in {"review", "acceptance"}
            and not doc.get("verification_only")):
        if verify_commands(doc):
            outcome = run_configured_verification(
                doc, path, token, repo, stages, progress, clear_pending_resume=True,
            )
            if outcome == "handoff":
                return report(doc)
        else:
            doc.pop("pending_resume_verification", None)
            checkpoint(doc, path, token, repo)
    index = stages.index(doc["stage"]) if doc["stage"] in stages else 0
    while index < len(stages):
        stage = stages[index]
        index += 1
        doc["stage"] = stage
        doc["status"] = stage.upper()
        checkpoint(doc, path, token, repo)
        if progress:
            progress.phase(stage, {"planning": "Building implementation plan", "implementation": "Dispatching implementation worker", "review": "Independent audit started", "acceptance": "Orchestrator validating final result"}[stage])
            notices = doc.setdefault("capability_notices", [])
            for candidate in AGENTS:
                reason = capability_skip_reason(doc, candidate, stage)
                # Session-wide reasons are announced once; capacity is per role.
                notice = f"{candidate}:{reason}" if reason in ("explicit override", "unattended execution unavailable") else f"{candidate}:{stage}:{reason}"
                if reason in (None, "reserved") or notice in notices:
                    continue
                if reason == "explicit override":
                    progress.explicit_override_warning(candidate)
                else:
                    progress.route_skip(candidate, reason)
                notices.append(notice)

        def eligible() -> list[tuple[str, str]]:
            options = candidates(doc, stage)
            return [pair for pair in options if not (stage == "review" and pair[0] == doc.get("implementer"))]

        succeeded = False
        findings_attempt: dict[str, Any] | None = None
        transient_retries: dict[tuple[str, str], int] = {}
        attempted: list[tuple[str, str]] = []
        retry: tuple[str, str] | None = None
        prev_reroute: tuple[str, str] | None = None

        if stage == "implementation":
            if doc.get("implementer"):
                # Implementation already completed or previously succeeded
                succeeded = True
            elif doc.get("reconciliation", {}).get("needs_validation") and verify_commands(doc):
                check = subprocess.run(["git", "-C", str(repo), *guarded_git_args(["diff", "--check"])], capture_output=True, text=True, timeout=30)
                if check.returncode == 0:
                    verified = run_verification(doc, repo, lease_path=path, lease_token=token)
                    if verified["exit_code"] == 0:
                        doc["implementer"] = "external"
                        doc["tests"].append({"command": "git diff --check", "exit_code": check.returncode, "output": redact(check.stderr[:500])})
                        doc["reconciliation"]["needs_validation"] = False
                        doc.pop("validation_failure", None)
                        succeeded = True

        while not succeeded:
            # Candidates are recomputed from session evidence after every
            # failure, so the next assignment (and the REROUTE naming it) never
            # reflects a list selected before the failure was recorded.
            if retry:
                agent, model = retry
                retry = None
            else:
                pending = [pair for pair in eligible() if pair not in attempted]
                if not pending:
                    break
                # After a deadline stop, prefer a different worker; the timed-out
                # agent's other models stay eligible, just behind the rest.
                slow = {item["agent"] for item in doc["timed_out_assignments"] if item["stage"] == stage}
                pending.sort(key=lambda pair: pair[0] in slow)
                agent, model = pending[0]
            attempted.append((agent, model))
            if prev_reroute and progress:
                source_agent, reason = prev_reroute
                progress.reroute(doc["id"][:8], source_agent, agent, reason)
                prev_reroute = None
            before = evidence(repo)
            invocation_policy = session_trust_policy(doc)
            assignment = {"task_id": doc["id"][:8], "stage": stage, "agent": agent, "model": model, "started_at": now(), "fence": token, "state": "ASSIGNED",
                          "rework_round": doc.get("rework_rounds", 0),
                          "workspace_trust": {"policy": invocation_policy,
                                              "mechanism": workspace_trust.mechanism(agent, invocation_policy)},
                          "execution_budget_seconds": execution_budget(doc, stage), "selection_evidence": selection_evidence(doc, agent)}
            doc["attempts"].append(assignment)
            checkpoint(doc, path, token, repo)
            if progress:
                progress.selection(agent, stage, assignment["selection_evidence"])
                progress.assignment(doc["id"][:8], agent, stage)
                progress._write("START", f"{AGENT_NAMES.get(agent, agent)} started {stage}")
                with progress.waiting():
                    result = execute_assignment(doc, stage, agent, model, repo)
            else:
                result = execute_assignment(doc, stage, agent, model, repo)
            failure = ProviderPoolManager.classify_result(agent, result)
            after = evidence(repo)
            assignment.update({"state": "SUCCEEDED" if result.success else "REVOKED", "exit_code": result.exit_code,
                               "failure": None if result.success else failure.value, "finished_at": now(),
                               "repo_before": fingerprint(before), "repo_after": fingerprint(after),
                               "output_sha256": fingerprint({"stdout": result.stdout}),
                               "error": redact((result.error_message or result.stderr)[:200])})
            no_change_detail = ""
            if result.success and stage == "implementation" and before == after:
                is_wip = is_existing_wip_context(doc["goal"], doc.get("constraints", [])) or bool(doc.get("rework"))
                has_repo_wip = bool(before.get("status", "").strip())
                stdout_text = result.stdout or ""
                reports_no_change = bool(
                    re.search(r"\b(?:IMPLEMENTATION_STATUS:\s*)?NO_CHANGE_REQUIRED\b", stdout_text, re.IGNORECASE)
                    or re.search(r"\bno (?:further |additional )?changes? (?:are )?(?:needed|required)\b", stdout_text, re.IGNORECASE)
                    or re.search(r"\bexisting (?:changes|work) (?:already )?(?:satisfies?|satisfy|completes?|complete)\b", stdout_text, re.IGNORECASE)
                )
                accepted_no_change = False
                if has_repo_wip and (is_wip or reports_no_change):
                    check = subprocess.run(["git", "-C", str(repo), *guarded_git_args(["diff", "--check"])], capture_output=True, text=True, timeout=30)
                    verified_ok = True
                    if verify_commands(doc):
                        # The regular verification below runs again and records the evidence once.
                        verified_ok = run_verification(
                            doc, repo, record_tests=False, lease_path=path, lease_token=token
                        )["exit_code"] == 0
                    if check.returncode == 0 and verified_ok:
                        accepted_no_change = True
                        assignment["state"] = "SUCCEEDED"
                        assignment["failure"] = None
                        assignment["outcome"] = "NO_CHANGE_REQUIRED"
                        if progress:
                            progress._write("WIP", f"{AGENT_NAMES.get(agent, agent)} verified existing WIP: NO_CHANGE_REQUIRED")

                if not accepted_no_change:
                    assignment["state"] = "REVOKED"
                    assignment["failure"] = "NO_REPOSITORY_CHANGE"
                    no_change_detail = " (no repository delta detected)"
            if (result.success and is_mutating_role(stage)
                    and IMPLEMENTATION_INCOMPLETE_LINE.search(result.stdout or "")):
                # Recorded as SUCCEEDED, a declared INCOMPLETE went to review three times before a
                # reviewer rediscovered it (DOG-042). Keep the partial changes and the stated reason.
                assignment.update({"state": "REVOKED", "failure": "IMPLEMENTATION_INCOMPLETE",
                                   "partial_changes": before != after,
                                   "verdict_excerpt": redact((result.stdout or "").strip()[-VERDICT_EXCERPT_CHARS:])})
                no_change_detail = " (the implementer reported it could not finish; partial changes kept)"
            if stage in READ_ONLY_ROLES and before != after:
                # Planning is read-only too. An explicit AGY planner can still be
                # selected, and its CLI does not enforce the role (DOG-037).
                assignment["state"] = "REVOKED"
                assignment["failure"] = "READ_ONLY_ROLE_MUTATED_REPOSITORY"
            mutated = assignment["failure"] == "READ_ONLY_ROLE_MUTATED_REPOSITORY"
            if result.success and stage == "review" and not mutated and not result.stdout.strip().endswith("AUDIT_STATUS: CLEAN"):
                assignment["state"] = "REVOKED"
                # An empty reply is a provider fault, not a finding (DOG-003).
                assignment["failure"] = "AUDIT_FINDINGS_OR_UNCONFIRMED" if result.stdout.strip() else "AUDIT_NO_VERDICT"
            if result.success and stage == "acceptance" and not mutated and not result.stdout.strip().endswith("ACCEPTANCE_STATUS: ACCEPTED"):
                assignment["state"] = "REVOKED"
                assignment["failure"] = "ACCEPTANCE_REJECTED_OR_UNCONFIRMED"
            if agent == "claude_code" and assignment["failure"] == "SESSION_LIMIT":
                reset = claude_result_reset_at(result, assignment["finished_at"])
                if reset:
                    assignment["reset_at"] = reset
            grant_gap = (permission_grant_gap(result, stage)
                         if assignment["failure"] == "EXECUTION_PERMISSION_REQUIRED" else [])
            if grant_gap:
                assignment["denied_commands"] = [redact(command) for command in grant_gap]
            if result.success and stage in {"review", "acceptance"}:
                # The verdict is the only record of why a reviewer or the
                # orchestrator stopped the session; the hash alone cannot be read.
                assignment["verdict_excerpt"] = redact((result.stdout or "").strip()[-VERDICT_EXCERPT_CHARS:])
            if assignment["failure"] in ATTEMPT_TIMEOUT_FAILURES:
                metadata = getattr(result, "metadata", None) or {}
                budget = execution_budget(doc, stage)
                assignment.update({"state": "TIMED_OUT", "execution_budget_seconds": budget,
                                   "timeout_source": metadata.get("timeout_source"),
                                   "budget_derived": metadata.get("budget_derived") is True,
                                   "partial_changes": before != after})
                record_timeout(doc, stage, agent, model, budget, assignment["timeout_source"], assignment["finished_at"])
                if progress:
                    progress.attempt_timed_out(agent, stage, budget, before != after)
            if assignment["failure"] in WORKSPACE_TRUST_FAILURES:
                assignment["workspace"] = str(repo)
                agent_readiness.record_workspace_trust(agent, str(repo), stage, "orchestrate session",
                                                       policy=invocation_policy)
            elif assignment["failure"] is None or assignment["failure"] in UNAVAILABLE_FAILURES | MODEL_LIMIT_FAILURES | (
                    {"EXECUTION_PERMISSION_REQUIRED"} if is_mutating_role(stage) and not grant_gap else set()):
                agent_readiness.record_session_outcome(agent, model, assignment["failure"],
                                                       detail=f"{result.error_message or ''}\n{result.stderr}",
                                                       reset_at=assignment.get("reset_at"))
            if assignment["state"] == "SUCCEEDED":
                record_capability_success(doc, agent)
                if stage == "planning":
                    doc["planned_verify_command"] = planned_verify_command(result.stdout)
                    doc["plan_excerpt"] = redact((result.stdout or "").strip()[-PLAN_EXCERPT_CHARS:])
                    doc["orchestrator"] = agent
                    doc["selected_orchestrator"] = agent
                    if progress and doc.get("requested_orchestrator") == "AUTO":
                        progress.selected_orchestrator(agent)
                if stage == "implementation":
                    doc["implementer"] = agent
                if stage == "review":
                    doc["audit"] = "CLEAN"
                if stage == "acceptance":
                    doc["acceptance"] = "ACCEPTED"
                    if agent != doc["orchestrator"]:
                        if progress:
                            progress._write("TAKEOVER", f"{AGENT_NAMES.get(doc['orchestrator'], doc['orchestrator'])} could not accept; "
                                                        f"{AGENT_NAMES.get(agent, agent)} is now orchestrator")
                        doc["orchestrator"] = doc["selected_orchestrator"] = agent
                if model != "UNKNOWN":
                    doc["known_models"].setdefault(agent, []).append(model)
                succeeded = True
                checkpoint(doc, path, token, repo)
                if progress:
                    progress.worker_complete(doc["id"][:8], agent, stage)
                break
            if stage == "review" and assignment["failure"] == "AUDIT_FINDINGS_OR_UNCONFIRMED" and assignment.get("verdict_excerpt"):
                # Real findings are not a worker fault: asking another reviewer until one says CLEAN would hide
                # them. The reviewer stays eligible; the findings go back to the implementer or end the session.
                findings_attempt = assignment
                if progress:
                    progress._write("FINDINGS", f"{AGENT_NAMES.get(agent, agent)} review reported findings")
                checkpoint(doc, path, token, repo)
                break
            if (stage == "acceptance" and assignment["failure"] == "ACCEPTANCE_REJECTED_OR_UNCONFIRMED"
                    and assignment.get("verdict_excerpt") and "implementation" in stages
                    and doc.get("rework_rounds", 0) < MAX_REWORK_ROUNDS):
                # A reasoned rejection is actionable (DOG-016): rework it, then the same orchestrator judges
                # the changed repository. It is never shopped to another acceptor (DOG-010); once rework is
                # spent, the failure path below records it and hands off.
                findings_attempt = assignment
                if progress:
                    progress._write("FINDINGS", f"{AGENT_NAMES.get(agent, agent)} acceptance rejected; reasons go back to implementation")
                checkpoint(doc, path, token, repo)
                break
            doc["reroutes"].append({"from": f"{agent}:{model}", "stage": stage, "reason": assignment["failure"]})
            if progress:
                progress._write("FAIL", f"{AGENT_NAMES.get(agent, agent)} {stage} failed: {assignment['failure']}{no_change_detail}")
            # Record the failure before choosing a replacement: the next
            # candidate list must already exclude what this attempt proved.
            exclusion = record_failure(doc, agent, stage, model, assignment["failure"], assignment["finished_at"],
                                       grant_gap=bool(grant_gap), reset_at=assignment.get("reset_at"))
            if progress:
                if assignment["failure"] in WORKSPACE_TRUST_FAILURES:
                    progress._write("TRUST", f"{AGENT_NAMES.get(agent, agent)} requires workspace trust for {repo}; "
                                             "rerouting (the agent stays eligible elsewhere)")
                elif grant_gap:
                    progress.permission_gap(agent, stage, assignment["denied_commands"])
                elif assignment["failure"] == "EXECUTION_PERMISSION_REQUIRED" and is_mutating_role(stage):
                    progress.capability_downgrade(agent)
                elif exclusion:
                    progress.role_excluded(agent, stage, exclusion)
                if assignment["failure"] in MODEL_LIMIT_FAILURES:
                    progress.limit(agent, model, assignment["failure"], assignment.get("reset_at"))
                progress.checkpoint(doc["id"][:8])
            if before != after:
                doc["reconciliation"] = {"at": now(), "needs_validation": True, "from": agent, "stage": stage}
            if failure.value == "TRANSPORT_UNAVAILABLE" and transient_retries.get((agent, model), 0) < 1:
                transient_retries[(agent, model)] = transient_retries.get((agent, model), 0) + 1
                retry = (agent, model)
            elif doc["failover"] != "OFF":
                # Defer the progress REROUTE event until the next iteration so
                # the reported target is the actual replacement selected from
                # the updated eligible candidate list, not a stale intermediate.
                prev_reroute = (agent, assignment["failure"])
            checkpoint(doc, path, token, repo)
            if stage in READ_ONLY_ROLES and before != after:
                doc["status"] = "BLOCKED"
                doc["audit"] = "AUDIT BLOCKED: read-only role changed the repository"
                checkpoint(doc, path, token, repo)
                return report(doc)
            if doc["failover"] == "OFF":
                break
        if not succeeded and findings_attempt is not None and "implementation" in stages:
            if doc.get("rework_rounds", 0) < MAX_REWORK_ROUNDS:
                begin_rework(doc, findings_attempt)
                if progress:
                    progress._write("REWORK", f"Round {doc['rework_rounds']} of {MAX_REWORK_ROUNDS}: sending "
                                              f"{AGENT_NAMES.get(findings_attempt['agent'], findings_attempt['agent'])}'s findings back to implementation")
                checkpoint(doc, path, token, repo)
                index = stages.index("implementation")
                continue
        if not succeeded:
            doc["status"] = "BLOCKED" if stage == "review" else "HANDOFF REQUIRED"
            if stage == "review":
                if findings_attempt is not None:
                    doc["audit"] = (f"AUDIT BLOCKED: review findings remain after {doc.get('rework_rounds', 0)} rework round(s)")
                else:
                    doc["audit"] = "AUDIT BLOCKED: independent reviewers exhausted" if attempted else "AUDIT BLOCKED: no independent reviewer"
            doc["exclusions"] = {"stage": stage, "agents": exclusions(doc, stage)}
            stage_timeouts = [item for item in doc["timed_out_assignments"] if item["stage"] == stage]
            if stage_timeouts and is_resumable(doc):
                doc["timeout_hint"] = (f"{len(stage_timeouts)} {stage} attempt(s) reached the {execution_budget(doc, stage)}s "
                                       "execution budget. Decompose the goal, or resume with "
                                       f"--execution-budget {stage}=<seconds> (max {MAX_EXECUTION_BUDGET_SECONDS}) "
                                       "or --retry-timeouts.")
            checkpoint(doc, path, token, repo)
            if progress:
                for item in doc["exclusions"]["agents"]:
                    progress.excluded(item["agent"], item["reason"])
                reason = doc.get("audit") or f"No eligible {stage} workers remain"
                if doc.get("timeout_hint"):
                    progress._write("TIMEOUT", doc["timeout_hint"])
                resume_cmd = f"howlplane orchestrate resume --repo {repo}" if is_resumable(doc) else None
                progress.blocked("AUDIT BLOCKED" if stage == "review" else "HANDOFF REQUIRED", reason, resume_cmd)
            return report(doc)
        if stage == "implementation":
            if progress:
                progress.validation(True, "Running repository diff validation")
            check = subprocess.run(["git", "-C", str(repo), *guarded_git_args(["diff", "--check"])], capture_output=True, text=True, timeout=30)
            doc["tests"].append({"command": "git diff --check", "exit_code": check.returncode, "output": redact(check.stderr[:500])})
            if progress:
                progress.validation(False, "Repository diff validation passed" if check.returncode == 0 else "Repository diff validation failed")
            if check.returncode:
                doc["status"] = "HANDOFF REQUIRED"
                checkpoint(doc, path, token, repo)
                if progress:
                    progress.blocked("HANDOFF REQUIRED", "Repository diff validation failed", f"howlplane orchestrate resume --repo {repo}" if is_resumable(doc) else None)
                return report(doc)
            if not verify_commands(doc):
                derived = derive_verify_command(repo)
                if derived:
                    # Not user-supplied: record that, so the report and the user can see where it came from.
                    doc["verify_command"], doc["verify_commands"], doc["verify_source"] = (
                        derived, [derived], "derived from the project's discovered test command")
                    if progress:
                        progress._write("VERIFY", f"No --verify given; using the project's test command: {' '.join(derived)}")
                elif doc.get("planned_verify_command"):
                    # Nothing discoverable (e.g. a plain unittest layout), but the plan named its
                    # test command; without it reviewers get no test evidence at all (DOG-019).
                    planned = doc["planned_verify_command"]
                    doc["verify_command"], doc["verify_commands"], doc["verify_source"] = (
                        planned, [planned], "named by the plan (VERIFY_COMMAND)")
                    if progress:
                        progress._write("VERIFY", f"No --verify given; using the plan's test command: {' '.join(planned)}")
            configured = verify_commands(doc)
            if configured:
                outcome = run_configured_verification(doc, path, token, repo, stages, progress)
                if outcome == "rework":
                    index = stages.index("implementation")
                    continue
                if outcome == "handoff":
                    return report(doc)
            elif doc.get("reconciliation", {}).get("needs_validation"):
                doc["status"] = "HANDOFF REQUIRED"
                doc["validation_gap"] = "Partial or recovered changes require an explicit --verify command"
                checkpoint(doc, path, token, repo)
                if progress:
                    progress.blocked("HANDOFF REQUIRED", doc["validation_gap"], f"howlplane orchestrate resume --repo {repo} --verify <command>" if is_resumable(doc) else None)
                return report(doc)
            checkpoint(doc, path, token, repo)
    doc["status"] = "COMPLETE WITH WARNINGS" if doc.get("reconciliation") else "COMPLETE"
    checkpoint(doc, path, token, repo)
    if progress:
        progress.complete(doc["status"])
    result = report(doc)
    if doc["status"] in {"COMPLETE", "COMPLETE WITH WARNINGS"} and not doc.get("retain_report"):
        with locked(path.parent):
            path.unlink(missing_ok=True)
    return result


def report(doc: dict[str, Any]) -> int:
    print("HOWL ORCHESTRATION REPORT")
    print(f"Session: {doc['id']}\nGoal: {doc['goal']}\nStatus: {doc['status']}")
    print(f"Resumable: {'yes' if is_resumable(doc) else 'no'}")
    print(f"Orchestrator: {doc['orchestrator']}\nImplementer: {doc.get('implementer', 'none')}")
    print(f"Policy: {doc['policy']}\nConstraints: {', '.join(doc['constraints']) or 'none'}")
    print(f"Assignments: {len(doc['attempts'])}\nReroutes: {len(doc['reroutes'])}")
    print(f"Repository head: {doc['repository_evidence']['head']}")
    print(f"Repository status: {doc['repository_evidence']['status'] or 'clean'}")
    print(f"Tests: {json.dumps(doc['tests'])}")
    print(f"Independent audit: {doc.get('audit', 'completed' if doc['stage'] == 'review' and (is_final(doc) or doc['status'] == 'HANDOFF REQUIRED') else 'not requested or incomplete')}")
    print(f"Recovery: {json.dumps(doc.get('reconciliation', {}))}")
    if doc.get("verify_source") and verify_commands(doc):
        print(f"Verification command: {commands_text(verify_commands(doc))} ({doc['verify_source']})")
    if doc.get("ci_coverage_gaps"):
        print(f"CI checks not covered by verification: {', '.join(doc['ci_coverage_gaps'])}")
    if doc.get("rework_rounds"):
        print(f"Rework rounds: {doc['rework_rounds']} of {MAX_REWORK_ROUNDS}")
    if doc.get("validation_gap"):
        print(f"Validation gap: {doc['validation_gap']}")
    if doc.get("validation_failure") and doc["status"] == "HANDOFF REQUIRED":
        print(f"Blocked by: {validation_failure_reason(doc)}")
        failed = [item for item in doc["tests"] if item.get("exit_code")]
        if failed:
            print("Failing output (failures first):")
            print("\n".join(f"  {line}" for line in failed[-1].get("output", "").splitlines()))
        print(f"Next: fix what the output shows (or have an agent do it), then run\n"
              f"  howlplane orchestrate resume --repo {doc['repository']}\n"
              "Resume re-runs the check on the changed repository and continues to review once it passes; the "
              "rework budget is spent, so resuming without a fix fails the same way.")
    if doc.get("timed_out_assignments"):
        print(f"Timed-out assignments: {json.dumps([{key: item.get(key) for key in ('stage', 'agent', 'model', 'execution_budget_seconds')} for item in doc['timed_out_assignments']])}")
    if doc.get("timeout_hint") and is_resumable(doc):
        print(f"Timeout guidance: {doc['timeout_hint']}")
    if doc.get("exclusions") and (is_final(doc) or doc["status"] == "HANDOFF REQUIRED"):
        print(f"Excluded {doc['exclusions']['stage']} workers: {json.dumps(doc['exclusions']['agents'])}")
    print(f"Failures: {json.dumps([{'stage': a['stage'], 'agent': a['agent'], 'model': a['model'], 'failure': a.get('failure'), **({'reset_at': a['reset_at']} if a.get('reset_at') else {})} for a in doc['attempts'] if a.get('failure')])}")
    if doc["status"] == "HANDOFF REQUIRED" and doc.get("stage") == "acceptance" and any(
            a.get("failure") == "ACCEPTANCE_REJECTED_OR_UNCONFIRMED" for a in doc["attempts"]):
        print("Next: the orchestrator rejected acceptance (verdict below). Address what it names in the repository, then run\n"
              f"  howlplane orchestrate resume --repo {doc['repository']} --verify <your test command>\n"
              "Changing the repository lets the same session be judged again. If the verdict is not actionable, run\n"
              f"  howlplane orchestrate discard --repo {doc['repository']}\nand start a new session.")
    for attempt in doc["attempts"]:
        if attempt.get("failure") in {"AUDIT_FINDINGS_OR_UNCONFIRMED", "ACCEPTANCE_REJECTED_OR_UNCONFIRMED",
                                      "IMPLEMENTATION_INCOMPLETE"} and attempt.get("verdict_excerpt"):
            # A verdict from an earlier round was sent back for rework and the result judged again; unlabelled,
            # a COMPLETE report read as if its "blocking finding remains" were still open (DOG-022).
            round_number = attempt.get("rework_round", 0)
            superseded = (f", rework round {round_number}: sent back to implementation and re-judged"
                          if round_number < doc.get("rework_rounds", 0) else "")
            print(f"Verdict from {AGENT_NAMES.get(attempt['agent'], attempt['agent'])} ({attempt['stage']}, {attempt['failure']}{superseded}):")
            print("\n".join(f"  {line}" for line in attempt["verdict_excerpt"].splitlines()))
        elif attempt.get("stage") == "review" and attempt.get("state") == "SUCCEEDED" and attempt.get("verdict_excerpt"):
            # Non-blocking notes exist only here, and a finished session's manifest is removed (DOG-015).
            print(f"Review notes from {AGENT_NAMES.get(attempt['agent'], attempt['agent'])} (review, CLEAN):")
            print("\n".join(f"  {line}" for line in attempt["verdict_excerpt"].splitlines()))
    return 0 if doc["status"] in {"COMPLETE", "COMPLETE WITH WARNINGS"} else 2


def invalid_session_report(doc: Any, reason: str, repo: Path) -> int:
    # The manifest is left untouched: rewriting state that cannot be trusted
    # would destroy the only evidence of what the session did.
    session = doc.get("id", "unknown") if isinstance(doc, dict) else "unknown"
    print("HOWL ORCHESTRATION REPORT")
    print(f"Session: {redact(str(session))}\nStatus: SESSION_STATE_INVALID\nReason: {redact(reason)}")
    print(f"Next: howlplane orchestrate inspect --json --repo {repo}, then discard or repair the session")
    return 1


def reconcile_claude_windows(doc: dict[str, Any], previous: dict[str, Any], current: dict[str, Any]) -> None:
    """Release only positively attributed, elapsed five-hour exclusions on AUTO resume."""
    if current["state"] not in {"AVAILABLE", "DEGRADED"}:
        return
    moment = agent_readiness.parse_time(now())
    attempts = [item for item in doc["attempts"] if item["agent"] == "claude_code"]
    released = []
    for role, entry in list(previous["capacity"].items()):
        attempt = next((item for item in reversed(attempts) if item["stage"] == role), None)
        if not attempt or attempt.get("state") != "REVOKED" or attempt.get("model") != entry.get("model"):
            continue
        failure = attempt.get("failure")
        if failure != entry.get("reason") or failure not in {"SESSION_LIMIT", "ENGINEERING_FAILURE"}:
            continue
        finished = agent_readiness.parse_time(attempt.get("finished_at"))
        observed = agent_readiness.parse_time(entry.get("evidence_time"))
        if not finished or not observed or not timedelta(0) <= observed - finished <= timedelta(seconds=1):
            continue
        if entry.get("scope") != "session":
            continue
        model = attempt["model"]
        if any(limit.rsplit(":", 1)[0] == model for limit in current["readiness"]["model_limits"]):
            continue
        if failure == "ENGINEERING_FAILURE":
            if (entry.get("state") != "FAILED" or type(attempt.get("exit_code")) is not int
                    or attempt["exit_code"] <= 0 or not attempt.get("repo_before")
                    or attempt["repo_before"] != attempt.get("repo_after")
                    or doc["model_states"].get(f"claude_code:{model}") == "EXHAUSTED"):
                continue
            reset_at = claude_window_reset_at(attempt.get("error"), attempt.get("finished_at"), legacy=True)
        else:
            if entry.get("state") != "EXHAUSTED" or entry.get("reset_at") != attempt.get("reset_at"):
                continue
            reset_at = attempt.get("reset_at")
        reset = agent_readiness.parse_time(reset_at)
        if not reset or not finished < reset <= finished + timedelta(hours=5) or reset > moment:
            continue
        del previous["capacity"][role]
        doc.setdefault("capacity_recoveries", []).append({
            "agent": "claude_code", "stage": role, "model": model,
            "reason": failure, "reset_at": reset_at, "released_at": now(),
        })
        released.append(attempt)
    for attempt in released:
        if attempt["failure"] != "SESSION_LIMIT":
            continue
        model = attempt["model"]
        key = f"claude_code:{model}"
        if doc["model_states"].get(key) != "EXHAUSTED":
            continue
        if any(entry.get("model") == model and entry.get("reason") in MODEL_LIMIT_FAILURES
               for entry in previous["capacity"].values()):
            continue
        # Each model exhaustion must be accounted for by a released attempt.
        # A quota or rate stop, or a newer session stop with no matching release,
        # keeps the model excluded.
        latest = next((item for item in reversed(attempts) if item["model"] == model), None)
        if latest not in released:
            continue
        if any(item["model"] == model and item.get("failure") in {"QUOTA_EXHAUSTED", "RATE_LIMITED"}
               for item in attempts):
            continue
        if any(limit.rsplit(":", 1)[0] == model for limit in current["readiness"]["model_limits"]):
            continue
        del doc["model_states"][key]


def resume_provider_options(doc: dict[str, Any], args: argparse.Namespace, repo: Path) -> None:
    """Apply explicit resume choices without erasing session failure evidence."""
    options = {agent: getattr(args, agent, None) for agent in AGENTS}
    if any(option == "AUTO" for option in options.values()):
        refreshed = inventory({agent: "AUTO" if option == "AUTO" else "RESERVED"
                               for agent, option in options.items()},
                              repo, session_trust_policy(doc),
                              explicit_model_agents(doc["role_models"], doc["fallbacks"]))
    else:
        refreshed = {}
    for agent, option in options.items():
        if option is None:
            continue
        previous = agent_record(doc, agent)
        if option in {"RESERVED", "UNAVAILABLE"}:
            previous["state"] = option
            continue
        current = refreshed[agent]
        if agent == "claude_code":
            reconcile_claude_windows(doc, previous, current)
        current["capacity"] = previous["capacity"]
        if previous["capabilities"].get("scope") == "session":
            if previous["capabilities"]["unattended_execution"] is False:
                current["capabilities"] = previous["capabilities"]
                if current["state"] == "AVAILABLE":
                    current["state"] = "DEGRADED"
            elif current["capabilities"]["unattended_execution"] is None:
                current["capabilities"] = previous["capabilities"]
        if previous.get("workspace_trust", {}).get("source") == "orchestrate session":
            current["workspace_trust"] = previous["workspace_trust"]
        unavailable_failure = False
        for attempt in doc["attempts"]:
            if attempt["agent"] != agent:
                continue
            if attempt.get("failure") in UNAVAILABLE_FAILURES:
                unavailable_failure = True
            elif attempt.get("state") == "SUCCEEDED":
                unavailable_failure = False
        if unavailable_failure or doc["model_states"].get(f"{agent}:UNKNOWN") == "EXHAUSTED":
            current["state"] = "UNAVAILABLE"
        doc["agents"][agent] = current
        for limit in current["readiness"]["model_limits"]:
            doc["model_states"][f"{agent}:{limit.rsplit(':', 1)[0]}"] = "EXHAUSTED"
    requested = getattr(args, "orchestrator", None)
    if requested is None:
        return
    if requested != "AUTO":
        record = agent_record(doc, requested)
        if (record["state"] not in {"AVAILABLE", "DEGRADED"}
                or record["capabilities"]["unattended_execution"] is False
                or workspace_trust_block(doc, requested)):
            reason = (workspace_trust_block(doc, requested) or record.get("unavailable_reason")
                      or record["capabilities"].get("reason") or record["state"])
            raise OperatorFailure(OperatorError(
                "ORCHESTRATOR_UNAVAILABLE", f"The selected orchestrator {requested} is not available ({reason}).",
                "Resume options were applied, but readiness or session evidence prevents dispatch.",
                "Pick another agent, use AUTO, or refresh the evidence for this agent.",
                f"howlplane agents doctor --live --repo {repo}"))
    doc["requested_orchestrator"] = requested
    if requested != "AUTO":
        doc["selected_orchestrator"] = requested
        doc["orchestrator"] = requested
    # AUTO permits ordinary routing while keeping the actual selected lead until
    # takeover. Erasing it at acceptance would discard verdict/recovery context.


def command(args: argparse.Namespace) -> int:
    _explicit_goal(args)
    if getattr(args, "verification_only", False) and args.input != "resume":
        raise OrchestrateRequestError("Verification-only mode only resumes an existing acceptance checkpoint")
    repo = Path(args.repo or os.getcwd()).resolve()
    root = state_root()
    factory_session_id = getattr(args, "_factory_session_id", None)
    with locked(root):
        operation = args.input if args.input in {"resume", "inspect", "discard"} else None
        if factory_session_id and operation in {"inspect", "discard"}:
            raise OrchestrateRequestError("Factory session binding requires a start or resume")
        if factory_session_id and operation is None:
            reserved = path_for(root, factory_session_id)
            if reserved.exists() or reserved.is_symlink():
                raise OrchestrateRequestError("Orchestration session ID already exists")
        active = active_sessions(root, repo)
        if active and operation is None and not factory_session_id and not args.separate and sys.stdin.isatty():
            choice = question("Unfinished session: Resume, Inspect, Discard, or Start separate", "Resume").lower()
            if choice == "start separate":
                args.separate = True
            elif choice in {"resume", "inspect", "discard"}:
                operation = choice
            else:
                raise OrchestrateRequestError("Unknown session action")
        if operation == "inspect":
            sessions = active_sessions(root, repo, include_terminal=True)
            for s in sessions:
                s["resumable"] = is_resumable(s)
            if args.json:
                print(json.dumps(sessions, indent=2))
            else:
                target = sessions[:1] if sessions else []
                if not target:
                    print("No orchestration sessions found")
                else:
                    for s in target:
                        print("HOWL ORCHESTRATION SESSION")
                        print(f"Session: {s['id']}")
                        print(f"Goal: {s.get('goal', '')}")
                        print(f"Status: {s.get('status', '')}")
                        print(f"Resumable: {'yes' if s.get('resumable') else 'no'}")
                        print(f"Stage: {s.get('stage', '')}")
                        if s.get("validation_failure") and s.get("status") == "HANDOFF REQUIRED":
                            print(f"Blocked by: {validation_failure_reason(s)}")
                        if s.get("implementer"):
                            print(f"Implementer: {s['implementer']}")
            return 0
        if operation == "discard":
            for doc in active:
                path_for(root, doc["id"]).unlink()
            print(f"Discarded {len(active)} active session(s)")
            return 0
        if operation == "resume":
            if factory_session_id:
                active = [doc for doc in active if doc["id"] == factory_session_id]
            if not active:
                raise OrchestrateRequestError("No unfinished session", "Start a session with a goal, or inspect earlier ones.", "howlplane orchestrate inspect")
            verifies = verification_commands(args.verify, repo, literal=getattr(args, "verify_is_argv", False))
            verify_timeout = verification_timeout(getattr(args, "verify_timeout", None))
            doc = active[0]
            try:
                migrations = normalize_session(doc)
            except SessionStateInvalid as error:
                return invalid_session_report(doc, str(error), repo)
            if getattr(args, "verification_only", False):
                if doc["stage"] != "acceptance" or not any(
                    a.get("stage") == "implementation" and a.get("state") == "SUCCEEDED"
                    for a in doc["attempts"]
                ):
                    raise OrchestrateRequestError("Verification-only resume needs a completed implementation and unfinished acceptance")
                doc["verification_only"] = True
            previous_orchestrator = doc["orchestrator"]
            if live_lease(doc):
                raise OrchestrateRequestError("Session has a live coordinator lease")
            doc["lease"] = {"token": uuid.uuid4().hex, "pid": os.getpid(), "renewed_at": time.time()}
            reconcile(doc, repo)
            budget_change = parse_execution_budget(getattr(args, "execution_budget", None))
            if budget_change:
                doc["execution_budget"].update(budget_change)
                doc.setdefault("budget_changes", []).append({"budget": budget_change, "at": now()})
            if getattr(args, "retry_timeouts", False) and doc["timed_out_assignments"]:
                # An explicit operator retry: clear the ledger once, keep the record.
                doc.setdefault("timeout_retries", []).append({"cleared": doc["timed_out_assignments"], "at": now()})
                doc["timed_out_assignments"] = []
            doc.pop("timeout_hint", None)
            doc.pop("exclusions", None)
            # Trust policy is re-resolved on resume (CLI, environment, config), so
            # an operator can switch between strict and bypass for the rest of the session.
            resolved_policy = workspace_trust.resolve_policy()
            if (doc.get("workspace_trust_policy") or {}).get("policy") != resolved_policy["policy"]:
                doc.setdefault("workspace_trust_policy_changes", []).append(
                    {"from": (doc.get("workspace_trust_policy") or {}).get("policy"), "to": resolved_policy["policy"],
                     "at": now()})
            doc["workspace_trust_policy"] = resolved_policy
            resume_provider_options(doc, args, repo)
            if getattr(args, "models", None):
                for role, agent, model in parse_role_model_triples(args.models):
                    doc["role_models"].setdefault(role, {})[agent] = model
            if getattr(args, "strategy", None):
                doc["strategy"] = args.strategy
            if verifies:
                previous_verifies = verify_commands(doc)
                doc["verify_command"] = verifies[0]
                doc["verify_commands"] = verifies
                doc.pop("verify_source", None)  # explicit now; a stale "derived" label would misattribute it
                if (doc["stage"] in {"review", "acceptance"}
                        and not doc.get("verification_only")
                        and verifies != previous_verifies):
                    doc["pending_resume_verification"] = True
                # Refresh CI coverage gaps now so the persisted manifest reflects the new commands
                # even when verification is skipped or interrupted before execution.
                record_ci_coverage_gaps(doc, repo, verifies)
            if verify_timeout is not None:
                doc["verify_timeout_seconds"] = verify_timeout
            if getattr(args, "worker_network", False):
                doc["worker_network"] = True
            path = path_for(root, doc["id"])
            secure_write(path, doc)
            if doc["policy"] == "PLAN ONLY" and doc.get("reconciliation", {}).get("needs_validation"):
                doc["status"] = "BLOCKED"
                save(path, doc, doc["lease"]["token"])
                return report(doc)
        else:
            if active:
                if args.separate:
                    raise OrchestrateRequestError("Separate sessions need a distinct Git worktree passed with --repo; overlapping worktree ownership is refused",
                                                    "Create another worktree (git worktree add PATH) and pass it with --repo, or resume or discard the unfinished session.",
                                                    "howlplane orchestrate inspect")
                raise OrchestrateRequestError("Unfinished session exists. Use orchestrate resume, inspect, discard, or a separate Git worktree",
                                                "Resume, inspect or discard it, or use a distinct Git worktree with --separate.",
                                                "howlplane orchestrate inspect")
            doc = setup(args, repo)
            doc["retain_report"] = args.retain_report
            path = path_for(root, doc["id"])
            save(path, doc, doc["lease"]["token"])
    progress = SessionProgress(
        doc,
        stream=sys.stderr,
        heartbeat_interval=getattr(args, "heartbeat", 30.0),
        enabled=not (getattr(args, "quiet", False) or getattr(args, "no_progress", False) or getattr(args, "json", False)),
    )
    if operation == "resume":
        progress._write("RESUME", f"Loading orchestration session {doc['id'][:8]}")
        for note in migrations:
            progress._write("MIGRATE", note)
        progress._write("RECONCILE", "Checking repository and worker state")
        if doc["orchestrator"] != previous_orchestrator:
            progress._write("TAKEOVER", f"{AGENT_NAMES.get(doc['orchestrator'], doc['orchestrator'])} is now orchestrator")
    else:
        progress.session_started()
    try:
        return run(doc, path, repo, progress)
    except KeyboardInterrupt:
        progress._write("INTERRUPT", "Stopping new dispatches and checkpointing session...")
        if doc.get("pending_resume_verification"):
            # An interrupted verifier may already have written files. Preserve
            # the audited baseline until reconciliation invalidates it.
            reconcile(doc, repo)
        doc["status"] = "INTERRUPTED"
        checkpoint(doc, path, doc["lease"]["token"], repo)
        progress._write("CHECKPOINT", f"Session can be resumed with: howlplane orchestrate resume --repo {repo}")
        return 130


def add_parser(subparsers: Any, common_parser: Any) -> None:
    parser = subparsers.add_parser("orchestrate", parents=[common_parser], help="Run a session-scoped agent workflow")
    parser.add_argument("input", nargs="?", help="Goal, resume, inspect, or discard")
    parser.add_argument("--goal", help="Explicit goal for a new session (cannot be combined with positional input or operations)")
    parser.add_argument("--json", action="store_true", help="Machine-readable session inspection")
    parser.add_argument("--quiet", action="store_true", help="Only print the final report and errors")
    parser.add_argument("--no-progress", action="store_true", help="Disable task-level progress and local heartbeats")
    parser.add_argument("--heartbeat", type=float, default=30.0, metavar="SECONDS", help="Heartbeat interval during otherwise silent work (default: 30)")
    parser.add_argument("--separate", action="store_true", help="Start a separate session alongside an unfinished one")
    parser.add_argument("--retain-report", action="store_true")
    parser.add_argument("--verification-only", action="store_true", help="Resume acceptance and explicit tests without reopening completed implementation")
    parser.add_argument("--orchestrator", choices=["AUTO", *AGENTS])
    for agent in AGENTS:
        parser.add_argument(f"--{agent.replace('_', '-')}", choices=["AUTO", "RESERVED", "UNAVAILABLE"])
    parser.add_argument("--strategy", choices=["BALANCED", "ECONOMY", "QUALITY"])
    parser.add_argument("--models", help="Comma separated role:agent:model selections")
    parser.add_argument("--fallbacks", help="Comma separated ordered role:agent:model alternatives")
    parser.add_argument("--failover", choices=["AUTO REROUTE", "OFF"])
    parser.add_argument("--policy", choices=["PLAN + EXECUTE + INDEPENDENT AUDIT", "PLAN + EXECUTE", "PLAN ONLY"])
    parser.add_argument("--constraint", action="append", default=[])
    parser.add_argument("--verify", action="append", nargs="+",
                        help='Explicit verification command (repeatable; all must pass in order). '
                             'Quote a command that has options: --verify "python3 -m pytest -q"')
    parser.add_argument("--verify-timeout", type=int, metavar="SECONDS",
                        help=f"Seconds the verification command may run (default {VERIFY_TIMEOUT_SECONDS}, "
                             f"max {MAX_VERIFY_TIMEOUT_SECONDS}); also accepted on resume")
    parser.add_argument("--worker-network", action="store_true",
                        help="Enable Codex sandbox network access for implementation and remediation; other CLIs "
                             "keep their own network policies. Read-only roles never get it. Also accepted on resume")
    parser.add_argument("--execution-budget", action="append", metavar="ROLE=SECONDS",
                        help=f"Per-assignment deadline for a role, or SECONDS for every role (default "
                             f"{DEFAULT_EXECUTION_BUDGET_SECONDS}, max {MAX_EXECUTION_BUDGET_SECONDS}; repeatable). "
                             "This is HowlPlane's own time limit, not provider quota")
    parser.add_argument("--retry-timeouts", action="store_true",
                        help="On resume, allow assignments that hit their execution budget to run once more unchanged")
    add_workspace_trust_argument(parser)


def add_workspace_trust_argument(parser: Any) -> None:
    """`--workspace-trust`: overrides `[workspace_trust] policy` for this command and what it launches."""
    parser.add_argument("--workspace-trust", choices=list(workspace_trust.POLICIES), default=None,
                        help="Workspace trust policy: strict (never bypass vendor trust), prepare (default; use "
                             "trust prepared by `factory prepare`), or bypass (audited vendor flags so trust never "
                             "blocks unattended work). Overrides [workspace_trust] policy")
