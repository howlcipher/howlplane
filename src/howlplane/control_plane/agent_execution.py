#!/usr/bin/env python3
"""
agent_execution.py

Normalized execution abstraction for AI agents across implementation,
remediation, and review roles. Supports CLI backends, local execution,
and deterministic mock/fake backends for testing and CI.
"""

from abc import ABC, abstractmethod
from collections import deque
from contextlib import contextmanager
from dataclasses import dataclass, field, asdict
from datetime import datetime, timedelta, timezone
import hashlib, inspect, json, math, os, re, selectors, shlex, shutil, signal, subprocess, tempfile, time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable, Deque, Dict, List, Optional, Union
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from howlplane.control_plane import workspace_trust
from howlplane.control_plane.config_loader import provider_configuration_error
from howlplane.control_plane.agent_registry import AgentRegistry
from howlplane.control_plane.locking import LocalInferenceLock, LockError
from howlplane.control_plane.provider_execution_profile import (
    MUTATION_TOOLS,
    ProviderExecutionProfile,
    build_execution_profile,
    is_mutating_role,
)
from howlplane.control_plane.resource_models import (
    AuthenticationStatus,
    BackendReadiness,
    ReadinessStatus,
)
from howlplane.control_plane.task_spec import TaskSpec, DataClassSerializationMixin

AGENT_EXECUTION_SCHEMA_VERSION = "howlplane.agent_execution/v1"

# Structural launch evidence (SLOPFIX-03). Failure classification must be able
# to tell "the provider executable is missing" apart from "the provider ran and
# something inside its session failed". Only the backend that spawns the process
# knows which happened, so it stamps the outcome here instead of leaving the
# distinction to be guessed from transcript text.
LAUNCH_OUTCOME_KEY = "launch_outcome"
# The executable was absent before any spawn was attempted.
LAUNCH_OUTCOME_NOT_INSTALLED = "not_installed"
# A spawn was attempted and the OS refused it (ENOENT, EACCES, ENOTDIR).
LAUNCH_OUTCOME_SPAWN_FAILED = "spawn_failed"
# The process started. Anything it printed is session output, not launch evidence.
LAUNCH_OUTCOME_LAUNCHED = "launched"

# Where a timeout verdict came from. "harness" means this process enforced the
# deadline and killed the provider, which is structural fact. "transcript" means
# the verdict was inferred from provider output and is only as good as that text.
# "budget" means the provider self-terminated at a deadline derived directly
# from the harness's timeout_seconds (e.g. agy's --print-timeout), preserving
# its diagnostic transcript without penalizing reachability as an outage.
TIMEOUT_SOURCE_KEY = "timeout_source"
TIMEOUT_SOURCE_HARNESS = "harness"
TIMEOUT_SOURCE_TRANSCRIPT = "transcript"
TIMEOUT_SOURCE_BUDGET = "budget"
BUDGET_DERIVED_KEY = "budget_derived"

# Whether the provider was denied a tool the task required. A provider that
# exits 0 after reporting "I need approval before I can edit" has not
# implemented anything, and must not be recorded as a successful
# implementation. Like the launch and timeout markers above, this is stamped by
# the backend that owns the invocation rather than inferred downstream.
TOOL_PERMISSION_KEY = "tool_permission_outcome"
TOOL_PERMISSION_DENIED = "denied"

# Set when a run that otherwise succeeded failed only because commands were
# refused. The backend still fails the attempt closed, because it cannot see
# the repository. The orchestrator can: when the attempt left a candidate, the
# refusals become evidence and review and verification decide the candidate
# (issues.md #33). A refused command never ran, so no grant is widened.
REFUSAL_ONLY_FAILURE_KEY = "refusal_only_failure"
# The refusals of an attempt that went on to review, kept as attempt evidence.
REFUSED_COMMANDS_KEY = "refused_commands"

# Exact provider errors from structured result envelopes are terminal evidence.
# Keeping this separate from the transcript lets classification distinguish a
# current provider stop from similar words quoted during ordinary reasoning.
TERMINAL_PROVIDER_ERROR_KEY = "terminal_provider_error"
# A backend that decoded a provider's structured result can pin the normalized
# failure without allowing generated prose to change capacity or failover.
PROVIDER_FAILURE_CLASS_KEY = "provider_failure_class"
WATCHDOG_TERMINATION_KEY = "watchdog_termination"
WATCHDOG_TERMINATION_EXHAUSTION = "terminal_exhaustion"
WATCHDOG_TERMINATION_STALL = "stall"
PROVIDER_RETRY_AFTER_SECONDS_KEY = "provider_retry_after_seconds"
OPENCODE_SUBSCRIPTION_RETRY_MAX_SECONDS = 31 * 86400
OPENCODE_TRANSIENT_RETRY_MAX_SECONDS = 86400

# These expressions intentionally match a complete provider control line, not
# arbitrary model prose.  The streamed watchdog only reads CLI stdout/stderr,
# never task files or a provider's generated answer as a semantic signal.
# Claude's window limits: "You've hit your 5-hour limit · resets 4:10pm (America/Detroit)" (session 4f49248e),
# and the weekly, Opus-weekly and daily forms. All are SESSION_LIMIT, as the factory incident regression pins for
# the weekly form: the provider resets on its own, so the agent is paused, never excluded as an engineering failure.
_RESET_WORD = (
    r"(?:\d{1,2}(?::\d{2})?(?:am|pm)?,?|\d{4},?|<elapsed>(?:am|pm)?|am|pm|at|tomorrow|in|days?|"
    r"(?:mon|tue|wed|thu|fri|sat|sun|jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*,?)"
)
TRUSTED_SESSION_WINDOW_LIMIT_PATTERN = re.compile(
    # Kinds: the 5-hour window seen in 4f49248e, and the documented "weekly", "Opus" and "Sonnet" limits
    # (code.claude.com/docs/en/errors), plus "daily". The reset value may only use date and time words and an
    # optional "(Zone)", so a sentence that quotes the line and keeps going is not a control line. `<elapsed>` is
    # how normalize_terminal_text renders a clock time such as 4:10. A short "Error during compaction:" style
    # prefix is the provider's own framing of the same stop.
    r"(?:error(?: during [a-z ]{1,30})?:\s*)?"
    r"(?:you(?:'|’)ve hit your (?:\d{1,3}-hour|(?:(?:opus|sonnet) )?weekly|opus|sonnet|daily) limit|"
    r"(?:\d{1,3}-hour|(?:(?:opus|sonnet) )?weekly|opus|sonnet|daily) limit reached)"
    rf"(?:\s*·\s*resets?(?:\s+{_RESET_WORD}){{1,7}}(?:\s*\([A-Za-z_/+\-0-9 ]{{1,40}}\))?)?[.!]?",
    re.I,
)


def strip_ansi(text: str) -> str:
    """Remove terminal escape sequences, so a redrawn control line still reads as the line itself."""
    return _ANSI.sub("", text or "")


_LEGACY_CLAUDE_FIVE_HOUR_RESET = re.compile(
    r"you(?:'|’)ve hit your 5-hour limit\s*·\s*resets\s+"
    r"(?P<hour>\d{1,2})(?::(?P<minute>\d{2}))?\s*(?P<period>am|pm)"
    r"\s*\((?P<zone>[A-Za-z_/+\-0-9]{1,40})\)",
    re.I,
)


_CLAUDE_FIVE_HOUR_RESET = re.compile(
    r"(?:error(?: during [a-z ]{1,30})?:\s*)?"
    r"(?:you(?:'|’)ve hit your 5-hour limit|5-hour limit reached)\s*·\s*resets?\s+"
    r"(?P<hour>\d{1,2})(?::(?P<minute>\d{2}))?\s*(?P<period>am|pm)"
    r"\s*\((?P<zone>[A-Za-z_/+\-0-9]{1,40})\)[.!]?",
    re.I,
)


def claude_window_reset_at(line: str, finished_at: str, *, legacy: bool = False) -> Optional[str]:
    """Resolve a five-hour clock, allowing an in-minute retry to expire at the next minute."""
    if not isinstance(line, str):
        return None
    raw = strip_ansi(line).strip()
    normalized = raw if legacy else " ".join(raw.split())
    if not TRUSTED_SESSION_WINDOW_LIMIT_PATTERN.fullmatch(normalized):
        return None
    pattern = _LEGACY_CLAUDE_FIVE_HOUR_RESET if legacy else _CLAUDE_FIVE_HOUR_RESET
    match = pattern.fullmatch(normalized)
    if not match:
        return None
    try:
        observed = datetime.fromisoformat(finished_at)
        if observed.tzinfo is None:
            return None
        zone = ZoneInfo(match["zone"])
        hour = int(match["hour"])
        minute = int(match["minute"] or "0")
        if not 1 <= hour <= 12 or not 0 <= minute <= 59:
            return None
        hour = hour % 12 + (12 if match["period"].lower() == "pm" else 0)
        local = observed.astimezone(zone)
        wall = local.replace(hour=hour, minute=minute, second=0, microsecond=0, tzinfo=None)
        for day in (wall, wall + timedelta(days=1)):
            first = day.replace(tzinfo=zone, fold=0).astimezone(timezone.utc)
            second = day.replace(tzinfo=zone, fold=1).astimezone(timezone.utc)
            if first != second:
                continue
            if timedelta(0) < first - observed <= timedelta(hours=5):
                return first.isoformat()
            # The printed clock has minute precision. If a fresh invocation is
            # refused during that minute, wait through its remaining seconds.
            if not legacy and first <= observed < first + timedelta(minutes=1):
                return (first + timedelta(minutes=1)).isoformat()
    except (ValueError, TypeError, OverflowError, OSError, ZoneInfoNotFoundError):
        return None
    return None


_TRUSTED_TERMINAL_CONTROL_LINES = (
    re.compile(r"(?:error:\s*)?(?:you(?:'|’)ve hit your )?session limit(?: reached)?(?:\s*(?:[·.]\s*)?(?:resets?|retry\s+(?:in|after))\s+(?:.+|<elapsed>))?[.!]?", re.I),
    re.compile(r"(?:error:\s*)?(?:usage limit reached|quota (?:exceeded|exhausted)|credits exhausted|resource exhausted|capacity unavailable|provider unavailable|account limit reached|rate limit(?: exceeded)?|rate limited)[.!?]?", re.I),
    re.compile(r"(?:error:\s*)?(?:authentication required|not authenticated|login required|authorization required|credentials? (?:missing|expired))[.!]?", re.I),
)
_TRUSTED_ERROR_KIND = re.compile(
    r'"[A-Za-z0-9_.\-/]*error[_ ]?kind"\s*:\s*"(?:resource_exhausted|quota_exhausted|rate_limited|rate_limit_exceeded|session_limit|unauthenticated|unavailable|service_unavailable)"', re.I,
)
_RETRY_AFTER_SECONDS = re.compile(r"\bretry[- ]after\s*[:=]?\s*(\d+)\s*(?:seconds?|s)?\b", re.I)

_TIMEOUT_MARKERS = (
    "error: timeout waiting for response",
    "timeout waiting for response",
    "timed out",
    "request timed out",
    "connection timed out",
    "gateway timeout",
    "operation timed out",
    "deadline exceeded",
    "timeout after",
)


def trusted_terminal_provider_signal(stdout: str, stderr: str,
                                     provider_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """Return only deterministic terminal provider-control evidence.

    Complete stderr lines and machine error envelopes are provider control
    surfaces.  stdout is accepted only for a complete exact control line,
    which supports terminal-oriented adapters without treating ordinary prose
    as authority.  A partial or embedded phrase is deliberately ignored.
    """
    # PTY applications redraw a control screen with cursor escapes and a
    # changing timer.  Collapse only terminal presentation noise before the
    # narrow control-line match; raw output remains retained by the caller.
    raw = "\n".join((stderr or "", stdout or ""))
    combined = normalize_terminal_text(raw)
    retry = _RETRY_AFTER_SECONDS.search(combined)
    retry_payload = (
        {PROVIDER_RETRY_AFTER_SECONDS_KEY: int(retry.group(1))}
        if retry else {}
    )
    if _TRUSTED_ERROR_KIND.search(combined):
        return {"reason": WATCHDOG_TERMINATION_EXHAUSTION, **retry_payload}
    # Match the original clock before elapsed timers are normalized.
    if provider_id == "claude_code":
        for line in strip_ansi(raw).splitlines():
            if TRUSTED_SESSION_WINDOW_LIMIT_PATTERN.fullmatch(" ".join(line.split())):
                return {"reason": WATCHDOG_TERMINATION_EXHAUSTION, **retry_payload}
    for line in combined.splitlines():
        normalized = " ".join(line.strip().split())
        if normalized and any(pattern.fullmatch(normalized) for pattern in _TRUSTED_TERMINAL_CONTROL_LINES):
            result: Dict[str, Any] = {"reason": WATCHDOG_TERMINATION_EXHAUSTION}
            result.update(retry_payload)
            return result
    return None


_ANSI = re.compile(r"(?:\x1b\[[0-?]*[ -/]*[@-~]|\x1b[@-_])")
_SPINNER = re.compile(r"[⠁⠂⠄⡀⢀⠠⠐⠈⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏]")
_ELAPSED = re.compile(r"\b(?:\d{1,2}:){1,2}\d{2}\b")
_TOOL_EVENT = re.compile(r"(?:tool(?:\s+(?:invocation|call|completion|result))?|(?:writing|wrote|edited|updated|created|modified)\s+(?:file|source)|checkpoint|apply[_ ]patch|running\s+(?:tests?|build)|tests?\s+passed)", re.I)


def normalize_terminal_text(text: str) -> str:
    """Reduce redraw and countdown noise to a stable terminal representation."""
    reduced = _ANSI.sub("", text or "").replace("\b", "").replace("\r", "\n")
    reduced = _SPINNER.sub("", reduced)
    reduced = _ELAPSED.sub("<elapsed>", reduced)
    return "\n".join(" ".join(line.split()) for line in reduced.splitlines() if line.strip())


STALL_DETECTION_ACTIVE = "active"
STALL_DETECTION_SILENT_OUTPUT_MODE = "disabled_silent_output_mode"


class ProviderStreamObserver:
    """Separates process and output liveness from engineering progress.

    A provider whose output mode prints nothing until it exits (Claude with
    ``--output-format json``, agy ``-p``) gives the observer no progress events
    to see, so silence there is not evidence of a stall. For those providers
    ``streams_progress_events=False`` keeps terminal-signal detection and the
    caller's overall deadline but never reports a stall: HP-SELF-30 had Claude
    killed mid-edit after two quiet minutes, and agy after two minutes of no
    output at all (issues.md #30).
    """
    def __init__(self, provider_id: str, stall_timeout_seconds: float,
                 repository_fingerprint: Callable[[], str], clock: Callable[[], float] = time.monotonic,
                 streams_progress_events: bool = True) -> None:
        self.provider_id, self.stall_timeout_seconds, self.repository_fingerprint, self.clock = provider_id, stall_timeout_seconds, repository_fingerprint, clock
        self.streams_progress_events = streams_progress_events
        now = clock()
        self.last_process_activity_at = self.last_output_activity_at = self.last_meaningful_progress_at = now
        self.last_semantic_event, self._stdout_length, self._stderr_length = "provider_started", 0, 0
        self._repository_state = repository_fingerprint()
        self._semantic_fingerprints: Deque[str] = deque(maxlen=32)
        self._terminal_buffer: Deque[str] = deque(maxlen=32)

    def _diagnostics(self, now: float) -> Dict[str, Any]:
        return {"last_process_activity_at": self.last_process_activity_at, "last_output_activity_at": self.last_output_activity_at, "last_meaningful_progress_at": self.last_meaningful_progress_at, "semantic_stall_age_seconds": round(now - self.last_meaningful_progress_at, 3), "last_semantic_event": self.last_semantic_event, "raw_output_activity": self.last_output_activity_at > self.last_meaningful_progress_at, "stall_detection": STALL_DETECTION_ACTIVE if self.streams_progress_events else STALL_DETECTION_SILENT_OUTPUT_MODE}

    def __call__(self, stdout: str, stderr: str, _elapsed: float) -> Optional[Dict[str, Any]]:
        now = self.clock(); self.last_process_activity_at = now
        new_stdout, new_stderr = stdout[self._stdout_length:], stderr[self._stderr_length:]
        self._stdout_length, self._stderr_length = len(stdout), len(stderr)
        # Only text the provider actually wrote counts as output. Joining the
        # two streams with a separator made every poll look like output, so a
        # provider that printed nothing was reported with raw_output=yes.
        new_text = new_stdout + "\n" + new_stderr if (new_stdout or new_stderr) else ""
        if new_text:
            self.last_output_activity_at = now
            normalized = normalize_terminal_text(new_text)
            self._terminal_buffer.extend(normalized.splitlines())
            terminal = trusted_terminal_provider_signal("\n".join(self._terminal_buffer), "")
            if terminal is None and self.provider_id == "claude_code":
                # The observer receives complete cumulative streams. Process only
                # newline-terminated lines so a split suffix cannot gain authority.
                complete_stdout = stdout.rsplit("\n", 33)[-33:-1]
                complete_stderr = stderr.rsplit("\n", 33)[-33:-1]
                terminal = trusted_terminal_provider_signal(
                    "\n".join(complete_stdout),
                    "\n".join(complete_stderr),
                    provider_id=self.provider_id,
                )
            if terminal is not None:
                terminal["diagnostics"] = self._diagnostics(now); return terminal
            semantic = next((f"{self.provider_id}_semantic_output:{line[:160]}" for line in normalized.splitlines() if _TOOL_EVENT.search(line)), None)
            if semantic and semantic not in self._semantic_fingerprints:
                self._semantic_fingerprints.append(semantic); self.last_meaningful_progress_at = now; self.last_semantic_event = semantic
        repository_state = self.repository_fingerprint()
        if repository_state != self._repository_state:
            self._repository_state = repository_state; self.last_meaningful_progress_at = now; self.last_semantic_event = "source_delta_changed"
        if self.streams_progress_events and now - self.last_meaningful_progress_at >= self.stall_timeout_seconds:
            return {"reason": WATCHDOG_TERMINATION_STALL, "diagnostics": self._diagnostics(now)}
        return None

# Fallback phrases for a provider that reports an approval or trust block in
# prose without populating a structured denial record. Deliberately narrow:
# this can only ever demote a claimed success, never manufacture one.
_PERMISSION_BLOCK_MARKERS = (
    "requires approval",
    "require approval",
    "requires permission",
    "needs approval",
    "permission denied by user",
    "not permitted to use",
    "approve bash execution",
    "workspace trust required",
    "trust the current workspace",
    "pass --trust",
)


# Tells a backend to read its execution profile from the operator config
# (`[ai_resources.providers.<id>.execution_profile]`) each time it builds one.
FROM_OPERATOR_CONFIG = object()

READ_ONLY_ROLE_NOTE = (
    "You have read-only file tools (Read, Glob, Grep) and no shell in this role. "
    "Do not try to run commands, tests or git: review from the change shown above and "
    "the repository files. HowlPlane runs the verification plan itself."
)

def _tool_bounds_note(profile: ProviderExecutionProfile) -> str:
    """Tells Claude the tool bounds it actually holds, so it does not spend a run on refusals.

    Without this a reviewer tried to run the tests and an implementer chained `cat`
    calls; each refusal failed the run (Objective 1 dogfood, issues.md #25).
    """
    if not profile.bash_specifiers:
        return READ_ONLY_ROLE_NOTE
    commands = ", ".join(
        f"`{spec[len('Bash('):-1].replace(':*', ' ...')}`" for spec in profile.bash_specifiers
    )
    return (
        "Use Read, Glob and Grep to read files, never `cat`, `ls` or `head`. Your shell is "
        f"limited to: {commands}. Any other command is refused and never runs, so it cannot "
        "check your work; each refusal is recorded against this attempt."
    )


# Metadata key for commands a read-only role asked for and was refused, recorded
# while its verdict is kept.
READ_ONLY_DENIALS_KEY = "read_only_role_denials"


def _verdict_survives_denial(role: str, text: Any, envelope: Dict[str, Any]) -> bool:
    """True when a refused tool call does not invalidate a read-only role's answer.

    Mutating roles keep failing closed: there a denial means work was not done. A
    read-only role was never granted the command, so the refusal is the boundary
    working; what matters is whether it still returned an answer. Whether that
    answer is a valid verdict is decided downstream by the review parser.
    """
    if is_mutating_role(role) or envelope.get("is_error") is True:
        return False
    return isinstance(text, str) and bool(text.strip())


def _parse_claude_result_envelope(stdout: str) -> Optional[Dict[str, Any]]:
    """Returns the `--output-format json` result object, or None if absent."""
    text = (stdout or "").strip()
    if not text.startswith("{"):
        return None
    try:
        parsed = json.loads(text)
    except (ValueError, TypeError):
        return None
    if isinstance(parsed, dict) and parsed.get("type") == "result":
        return parsed
    return None


def _reports_permission_block(text: Optional[str]) -> bool:
    """Returns True when transcript text states a tool was blocked on approval."""
    lowered = (text or "").lower()
    return any(marker in lowered for marker in _PERMISSION_BLOCK_MARKERS)


_SECRET_PATTERNS = (
    re.compile(r"(?i)\b(bearer)\s+\S+"),
    re.compile(r"(?i)(--?(?:password|token|api[-_]?key|secret|auth)[= ])\S+"),
    re.compile(r"(?i)\b([A-Za-z0-9_]*(?:token|secret|passwd|password|api[-_]?key)[A-Za-z0-9_]*=)\S+"),
    re.compile(r"\b(sk-|ghp_|gho_|github_pat_)[A-Za-z0-9_\-]{8,}"),
)

# A denied command is evidence, and evidence is written to the ledger and shown
# to operators. A refused command can carry a credential in its arguments, so
# it is redacted and bounded before it is persisted anywhere.
_MAX_RECORDED_COMMAND_CHARS = 200


def _redact_command(command: str) -> str:
    """Removes credential-shaped arguments from a command before recording it."""
    redacted = command
    for pattern in _SECRET_PATTERNS:
        redacted = pattern.sub(
            lambda m: f"{m.group(1)}<redacted>" if m.lastindex else "<redacted>",
            redacted,
        )
    if len(redacted) > _MAX_RECORDED_COMMAND_CHARS:
        redacted = redacted[:_MAX_RECORDED_COMMAND_CHARS] + "...(truncated)"
    return redacted


def _denied_command(entry: Dict[str, Any]) -> Optional[str]:
    """Extracts the shell command a Bash permission denial actually refused.

    A denial records only `tool_name`, so a refused `gofmt -l .` and a refused
    `rm -rf /` both reduce to "Bash". In HOWLFRAM-SLOPFIX-07 that left the
    denied command recoverable only from the agent's prose, which is not
    evidence a later reader can rely on. The command is part of the denial, so
    it is recorded with it.
    """
    tool_input = entry.get("tool_input")
    if isinstance(tool_input, dict):
        command = tool_input.get("command")
        if isinstance(command, str) and command.strip():
            return _redact_command(command.strip())
    return None

# Local Ollama defaults (milestone #58). Intentionally conservative: a single
# 7B-instruct model, a bounded 8K context window, and one inference at a time
# on modest consumer hardware. See documentation/LOCAL_MODEL.md.
OLLAMA_DEFAULT_MODEL = "qwen2.5-coder:7b-instruct"
OLLAMA_DEFAULT_CONTEXT_LENGTH = 8192
OLLAMA_DEFAULT_MIN_AVAILABLE_RAM_GIB = 8.0
OLLAMA_DEFAULT_HOST = "http://127.0.0.1:11434"
OLLAMA_DEFAULT_TIMEOUT_SECONDS = 300
# Matches Ollama's own implicit default when the field is omitted; sent
# explicitly now that the payload carries a keep_alive key at all (#59
# Phase 17). Overnight-safe campaigns use 0 (unload immediately) instead.
OLLAMA_DEFAULT_KEEP_ALIVE: Union[int, str] = "5m"
# Conservative overnight-safe launch threshold (#59 Phase 16) -- separate
# from OLLAMA_DEFAULT_MIN_AVAILABLE_RAM_GIB, which remains the interactive
# default. Real target-machine evidence from #58 showed ~9.287 GiB before /
# ~8.817 GiB after a local task -- not a huge margin for an unattended
# desktop, hence the higher floor for unattended overnight operation.
OLLAMA_OVERNIGHT_MIN_AVAILABLE_RAM_GIB = 9.0


class OllamaAvailabilityReason:
    """Fine-grained local Ollama availability reasons (#58 Phase 2)."""

    NOT_INSTALLED = "OLLAMA_NOT_INSTALLED"
    SERVICE_UNAVAILABLE = "OLLAMA_SERVICE_UNAVAILABLE"
    MODEL_NOT_INSTALLED = "MODEL_NOT_INSTALLED"
    RESOURCE_CONSTRAINED = "RESOURCE_CONSTRAINED"
    AVAILABLE = "AVAILABLE"


def read_available_memory_gib(meminfo_path: Union[str, Path] = "/proc/meminfo") -> Optional[float]:
    """
    Reads currently available system memory from /proc/meminfo (Linux-native,
    no extra dependency). Returns None if unavailable (e.g. non-Linux host).
    """
    try:
        with open(meminfo_path, "r", encoding="utf-8") as fh:
            for line in fh:
                if line.startswith("MemAvailable:"):
                    kb = int(line.split()[1])
                    return round(kb / (1024 * 1024), 3)
    except Exception:
        return None
    return None


@dataclass
class OllamaDiagnostics:
    """Result of a local Ollama availability probe."""

    reason: str
    available: bool
    available_ram_gib: Optional[float] = None
    detail: str = ""


def _default_ollama_binary_present() -> bool:
    return shutil.which("ollama") is not None


def _default_ollama_service_health(host: str = OLLAMA_DEFAULT_HOST, timeout: float = 2.0) -> bool:
    try:
        req = urllib.request.Request(f"{host}/api/tags", method="GET")
        # fixed local Ollama endpoint
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # nosec B310
            return 200 <= resp.status < 300
    except Exception:
        return False


def _default_ollama_model_installed(
    model: str = OLLAMA_DEFAULT_MODEL, host: str = OLLAMA_DEFAULT_HOST, timeout: float = 3.0
) -> Optional[bool]:
    """Returns True/False if determinable, or None if the service could not be queried."""
    try:
        req = urllib.request.Request(f"{host}/api/tags", method="GET")
        # fixed local Ollama endpoint
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # nosec B310
            data = json.loads(resp.read().decode("utf-8"))
    except Exception:
        return None
    names = {m.get("name") for m in data.get("models", []) if isinstance(m, dict)}
    if model in names:
        return True
    base = model.split(":")[0]
    return any(n and n.split(":")[0] == base for n in names)


def diagnose_ollama(
    model: str = OLLAMA_DEFAULT_MODEL,
    min_available_ram_gib: float = OLLAMA_DEFAULT_MIN_AVAILABLE_RAM_GIB,
    host: str = OLLAMA_DEFAULT_HOST,
    binary_check: Callable[[], bool] = _default_ollama_binary_present,
    service_check: Callable[[str], bool] = _default_ollama_service_health,
    model_check: Callable[[str, str], Optional[bool]] = _default_ollama_model_installed,
    memory_reader: Callable[[], Optional[float]] = read_available_memory_gib,
) -> OllamaDiagnostics:
    """
    Deterministically diagnoses local Ollama availability without ever launching
    inference. Distinguishes "binary missing" from "service down" from "model not
    pulled" from "not enough RAM right now" (#58 Phase 2 / Phase 5).
    """
    if not binary_check():
        return OllamaDiagnostics(
            reason=OllamaAvailabilityReason.NOT_INSTALLED,
            available=False,
            detail="'ollama' binary not found on PATH.",
        )
    if not service_check(host):
        return OllamaDiagnostics(
            reason=OllamaAvailabilityReason.SERVICE_UNAVAILABLE,
            available=False,
            detail=f"Ollama service did not respond at {host}.",
        )
    installed = model_check(model, host)
    if installed is not True:
        return OllamaDiagnostics(
            reason=OllamaAvailabilityReason.MODEL_NOT_INSTALLED,
            available=False,
            detail=f"Model '{model}' is not pulled. Run: ollama pull {model}",
        )
    ram_gib = memory_reader()
    if ram_gib is not None and ram_gib < min_available_ram_gib:
        return OllamaDiagnostics(
            reason=OllamaAvailabilityReason.RESOURCE_CONSTRAINED,
            available=False,
            available_ram_gib=ram_gib,
            detail=f"Available RAM {ram_gib} GiB is below the required minimum {min_available_ram_gib} GiB.",
        )
    return OllamaDiagnostics(reason=OllamaAvailabilityReason.AVAILABLE, available=True, available_ram_gib=ram_gib)


PERMITTED_PLANNING_DATA_CLASSES = frozenset({"public", "synthetic"})


def has_permitted_data_class(metadata: Any) -> bool:
    """True only for an explicit string `public` or `synthetic` classification.

    Any other shape (missing, list, dict, number) is unverified, never an error.
    """
    value = metadata.get("data_class") if isinstance(metadata, dict) else None
    return isinstance(value, str) and value in PERMITTED_PLANNING_DATA_CLASSES


def private_temp_root() -> Optional[str]:
    """A user-owned directory for scratch work, or None for the system default."""
    root = os.environ.get("XDG_RUNTIME_DIR")
    try:
        if root and os.path.isdir(root) and os.access(root, os.W_OK) \
                and os.stat(root).st_uid == os.getuid():
            return root
    except OSError:
        pass
    return None


class AgentExecutionError(RuntimeError):
    """Raised when an agent execution fails or encounters an unrecoverable error."""
    pass


class AgentUnavailableError(AgentExecutionError):
    """Raised when an explicitly requested agent backend is not installed or available."""
    pass


def _launch_metadata(
    launch_outcome: str,
    timeout_source: Optional[str] = None,
    budget_derived: bool = False,
) -> Dict[str, Any]:
    """Builds the structural execution markers classification relies on."""
    metadata: Dict[str, Any] = {LAUNCH_OUTCOME_KEY: launch_outcome}
    if timeout_source:
        metadata[TIMEOUT_SOURCE_KEY] = timeout_source
    if budget_derived:
        metadata[BUDGET_DERIVED_KEY] = True
    return metadata


@dataclass
class AgentExecutionResult(DataClassSerializationMixin):
    """Normalized result of an agent execution invocation."""

    agent_id: str
    role: str
    command: str
    exit_code: int
    stdout: str
    stderr: str
    duration_seconds: float
    success: bool
    timed_out: bool = False
    error_message: Optional[str] = None
    metadata: Dict[str, Any] = field(default_factory=dict)
    timestamp: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    schema: str = AGENT_EXECUTION_SCHEMA_VERSION


class AgentBackend(ABC):
    """Abstract base class for all agent execution backends."""

    # Whether the provider's output mode streams progress (tool calls, edits)
    # while it works. A backend whose CLI prints nothing until it exits sets
    # this False, so the stall watchdog does not read silence as a stall.
    streams_progress_events: bool = True

    # Whether the provider CLI enforces the read-only mode this backend uses
    # for every role `is_mutating_role` refuses (review, planning, acceptance,
    # verification, writing). A backend that cannot enforce it sets this False
    # and is never selected for such a role (issues.md #27).
    enforces_read_only: bool = True

    def probe_readiness(self) -> BackendReadiness:
        """Checks safe runtime readiness without consuming generation capacity."""
        available = self.is_available()
        return BackendReadiness(
            status=(ReadinessStatus.READY if available else ReadinessStatus.UNAVAILABLE),
            installed=available,
            reachable=None,
            authentication=AuthenticationStatus.UNKNOWN,
            reason=None if available else "BACKEND_UNAVAILABLE",
        )

    @abstractmethod
    def is_available(self) -> bool:
        pass

    @abstractmethod
    def execute(
        self,
        task: TaskSpec,
        cwd: Union[str, Path],
        role: str = "implementation",
        prompt_override: Optional[str] = None,
        timeout_seconds: int = 300,
        env_vars: Optional[Dict[str, str]] = None,
        **kwargs,
    ) -> AgentExecutionResult:
        pass


class SubprocessAgentBackend(AgentBackend):
    """Base backend for executing CLI agents via deterministic subprocess execution."""

    process_group_isolation = False
    streaming_launch_required = False
    max_output_bytes: Optional[int] = None

    def __init__(
        self,
        agent_id: str,
        binary_name: str,
        cmd_builder: Optional[Callable[..., List[str]]] = None,
    ):
        self.agent_id = agent_id
        self.binary_name = binary_name
        self._builder = cmd_builder

    def _operator_settings(self) -> Optional[Any]:
        """Resolve local provider settings without granting authority on failure."""
        if getattr(self, "operator_settings", None) is not FROM_OPERATOR_CONFIG:
            return getattr(self, "operator_settings", None)
        try:
            from howlplane.control_plane import config_loader
            return config_loader.get_default_loader().settings.providers.get(self.agent_id)
        except Exception:
            return None

    def build_environment(self, env_vars: Optional[Dict[str, str]]) -> Dict[str, str]:
        """Build the child environment without changing the parent process."""
        env = os.environ.copy()
        if env_vars:
            env.update(env_vars)
        return env

    def _command_for_record(self, cmd_args: List[str]) -> str:
        return _redact_command(" ".join(shlex.quote(c) for c in cmd_args))

    def _terminate_and_wait(self, process: subprocess.Popen) -> None:
        """Stop a direct child or its isolated group and reap the direct child."""
        try:
            if self.process_group_isolation:
                os.killpg(process.pid, signal.SIGTERM)
            else:
                process.terminate()
        except ProcessLookupError:
            return
        try:
            process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            self._kill_and_wait(process)
        if self.process_group_isolation:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass

    def _kill_and_wait(self, process: subprocess.Popen) -> None:
        try:
            if self.process_group_isolation:
                os.killpg(process.pid, signal.SIGKILL)
            else:
                process.kill()
        except ProcessLookupError:
            pass
        process.wait()

    def _build_result(
        self,
        cmd_str: str,
        role: str,
        exit_code: int,
        stdout: str,
        stderr: str,
        elapsed: float,
        *,
        timeout_source: Optional[str] = None,
    ) -> AgentExecutionResult:
        """Normalize a completed subprocess result into a provider execution record."""
        combined_err = f"{stderr}\n{stdout}".lower()
        is_timeout = any(marker in combined_err for marker in _TIMEOUT_MARKERS)
        error_message = None
        if exit_code != 0:
            error_message = (
                stderr.strip()
                if is_timeout and stderr.strip()
                else "Error: timeout waiting for response"
                if is_timeout
                else f"Process exited with code {exit_code}"
            )
        return AgentExecutionResult(
            agent_id=self.agent_id,
            role=role,
            command=cmd_str,
            exit_code=exit_code,
            stdout=stdout,
            stderr=stderr,
            duration_seconds=elapsed,
            success=exit_code == 0,
            timed_out=is_timeout,
            error_message=error_message,
            metadata=_launch_metadata(
                LAUNCH_OUTCOME_LAUNCHED,
                timeout_source if is_timeout else None,
            ),
        )

    def _build_timeout_result(
        self,
        cmd_str: str,
        role: str,
        timeout_seconds: int,
        start_t: float,
        stdout: bytes = b"",
        stderr: bytes = b"",
    ) -> AgentExecutionResult:
        """Build a harness-timeout execution record from captured byte buffers."""
        return AgentExecutionResult(
            agent_id=self.agent_id,
            role=role,
            command=cmd_str,
            exit_code=-1,
            stdout=stdout.decode("utf-8", errors="replace") if stdout else "",
            stderr=stderr.decode("utf-8", errors="replace") + f"\nTimeout after {timeout_seconds}s." if stderr else f"Timeout after {timeout_seconds}s.",
            duration_seconds=round(time.time() - start_t, 3),
            success=False,
            timed_out=True,
            error_message=f"Timeout after {timeout_seconds}s",
            metadata=_launch_metadata(LAUNCH_OUTCOME_LAUNCHED, TIMEOUT_SOURCE_HARNESS),
        )

    def is_available(self) -> bool:
        return shutil.which(self.binary_name) is not None

    def probe_readiness(self) -> BackendReadiness:
        """Reports executable presence without contacting the hosted provider."""
        installed = self.is_available()
        native_support = self.agent_id in {"codex", "agy", "devin_cli"}
        return BackendReadiness(
            status=(
                ReadinessStatus.READY
                if installed
                else ReadinessStatus.MISSING_EXECUTABLE
            ),
            installed=installed,
            reachable=None,
            authentication=AuthenticationStatus.UNKNOWN,
            reason=None if installed else "MISSING_EXECUTABLE",
            evidence=f"executable:{self.binary_name}",
            unattended_mutation_capable=installed if native_support else (False if installed and self.agent_id == "gemini_cli" else None),
            capability_reason="native_role_support" if native_support and installed else (
                "headless non-interactive mutation unsupported" if self.agent_id == "gemini_cli" and installed else (
                    "MISSING_EXECUTABLE" if not installed else None
                )
            ),
        )

    def build_command(
        self,
        task: TaskSpec,
        cwd: Path,
        role: str,
        prompt: str,
        timeout_seconds: int = 300,
    ) -> List[str]:
        if self._builder:
            sig = inspect.signature(self._builder)
            params = sig.parameters
            if "timeout_seconds" in params or any(
                p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()
            ):
                return self._builder(
                    task, cwd, role, prompt, timeout_seconds=timeout_seconds
                )
            return self._builder(task, cwd, role, prompt)
        return [self.binary_name, prompt]

    def _add_model_arguments(self, cmd_args: List[str], model_id: str) -> List[str]:
        return [cmd_args[0], "--model", model_id, *cmd_args[1:]]

    def execute(
        self,
        task: TaskSpec,
        cwd: Union[str, Path],
        role: str = "implementation",
        prompt_override: Optional[str] = None,
        timeout_seconds: int = 300,
        env_vars: Optional[Dict[str, str]] = None,
        **kwargs,
    ) -> AgentExecutionResult:
        target_cwd = Path(cwd).resolve()
        if not self.is_available():
            return AgentExecutionResult(
                agent_id=self.agent_id,
                role=role,
                command=self.binary_name,
                exit_code=127,
                stdout="",
                stderr=f"Agent binary '{self.binary_name}' is not installed or available on PATH.",
                duration_seconds=0.0,
                success=False,
                error_message=f"Agent '{self.agent_id}' unavailable",
                metadata={LAUNCH_OUTCOME_KEY: LAUNCH_OUTCOME_NOT_INSTALLED},
            )

        prompt = prompt_override or f"Execute task {task.task_id}: {task.objective}"
        cmd_args = self.build_command(
            task, target_cwd, role, prompt, timeout_seconds=timeout_seconds
        )
        model_id = kwargs.get("model_id")
        if model_id and model_id != "UNKNOWN" and self.agent_id in {
            "claude_code", "codex", "cursor", "agy", "devin_cli", "opencode"
        }:
            cmd_args = self._add_model_arguments(cmd_args, model_id)
        # Workspace trust policy is resolved in one place and applied here, for
        # every caller. Only an audited vendor flag is ever added (see
        # workspace_trust.ADAPTERS); nothing answers a prompt, and stdin stays closed.
        invocation_policy = kwargs.get("workspace_trust_policy") or workspace_trust.resolve_policy()["policy"]
        cmd_args += workspace_trust.invocation_argv(self.agent_id, invocation_policy)
        result = self._launch(cmd_args, target_cwd, role, timeout_seconds, env_vars, **kwargs)
        if result.metadata is None:
            result.metadata = {}
        result.metadata["workspace_trust"] = {
            "policy": invocation_policy, "mechanism": workspace_trust.mechanism(self.agent_id, invocation_policy)}
        return result

    @staticmethod
    def _pump_pipes(
        selector: selectors.BaseSelector,
        output: Dict[str, bytearray],
        timeout: float,
    ) -> bool:
        """Read one chunk from each ready pipe; False when nothing was ready."""
        ready = selector.select(timeout=timeout)
        for key, _ in ready:
            data = os.read(key.fileobj.fileno(), 65536)
            if data:
                output[key.data].extend(data)
            else:
                selector.unregister(key.fileobj)
        return bool(ready)

    def _drain_pipes(
        self,
        selector: selectors.BaseSelector,
        output: Dict[str, bytearray],
        *,
        isolated: bool,
    ) -> None:
        """Collect pending output; isolated groups are read to EOF within a bound."""
        if not isolated:
            self._pump_pipes(selector, output, 0)
            return
        deadline = time.monotonic() + 2.0
        limit = self.max_output_bytes
        while selector.get_map():
            if not self._pump_pipes(selector, output, max(0.0, deadline - time.monotonic())):
                return
            if limit is not None and len(output["stdout"]) + len(output["stderr"]) > limit:
                return

    def _launch(
        self,
        cmd_args: List[str],
        target_cwd: Path,
        role: str,
        timeout_seconds: int,
        env_vars: Optional[Dict[str, str]],
        **kwargs,
    ) -> AgentExecutionResult:
        cmd_str = self._command_for_record(cmd_args)
        env = self.build_environment(env_vars)

        start_t = time.time()
        watchdog_callback = kwargs.get("watchdog_callback")
        watchdog_interval = max(0.05, float(kwargs.get("watchdog_interval_seconds", 0.25)))
        # Preserve the established blocking path for callers that do not opt
        # into observation (including adapter-level structured-envelope tests).
        # Factory implementation attempts pass a watchdog callback below.
        if watchdog_callback is None and not self.streaming_launch_required:
            try:
                # stdin is closed: an unattended CLI must never wait on a prompt
                # (workspace trust, permissions) typed at the operator's terminal.
                completed = subprocess.run(
                    args=cmd_args, cwd=str(target_cwd), capture_output=True,
                    text=True, env=env, timeout=timeout_seconds, stdin=subprocess.DEVNULL,
                )
                elapsed = round(time.time() - start_t, 3)
                return self._build_result(
                    cmd_str, role, completed.returncode,
                    completed.stdout, completed.stderr, elapsed,
                    timeout_source=TIMEOUT_SOURCE_TRANSCRIPT,
                )
            except subprocess.TimeoutExpired as exc:
                return self._build_timeout_result(
                    cmd_str, role, timeout_seconds, start_t,
                    exc.stdout, exc.stderr,
                )
        process: Optional[subprocess.Popen] = None
        selector: Optional[selectors.BaseSelector] = None
        try:
            # `communicate(timeout=...)` cannot expose a terminal quota screen
            # until the process exits.  Polling pipes lets a trusted watchdog
            # terminate a known-dead session promptly while retaining exactly
            # the output used to make that decision.
            process = subprocess.Popen(
                args=cmd_args, cwd=str(target_cwd), stdout=subprocess.PIPE,
                stderr=subprocess.PIPE, env=env, stdin=subprocess.DEVNULL,
                start_new_session=self.process_group_isolation,
            )
            selector = selectors.DefaultSelector()
            assert process.stdout is not None and process.stderr is not None
            selector.register(process.stdout, selectors.EVENT_READ, "stdout")
            selector.register(process.stderr, selectors.EVENT_READ, "stderr")
            output = {"stdout": bytearray(), "stderr": bytearray()}
            watchdog_result: Optional[Dict[str, Any]] = None
            while process.poll() is None:
                self._pump_pipes(selector, output, watchdog_interval)
                if (
                    self.max_output_bytes is not None
                    and len(output["stdout"]) + len(output["stderr"]) > self.max_output_bytes
                ):
                    watchdog_result = {"reason": "output_limit_exceeded"}
                    self._terminate_and_wait(process)
                    break
                if watchdog_callback is not None:
                    observed = watchdog_callback(
                        output["stdout"].decode("utf-8", errors="replace"),
                        output["stderr"].decode("utf-8", errors="replace"),
                        time.time() - start_t,
                    )
                    if observed:
                        watchdog_result = dict(observed)
                        self._terminate_and_wait(process)
                        break
                if time.time() - start_t >= timeout_seconds:
                    self._kill_and_wait(process)
                    raise subprocess.TimeoutExpired(cmd_args, timeout_seconds,
                                                    output=bytes(output["stdout"]),
                                                    stderr=bytes(output["stderr"]))
            # A standalone CLI must not leave descendants holding pipes or
            # running after its parent has exited. Its session group is unique.
            if self.process_group_isolation and watchdog_result is None:
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            # Drain residual bytes after normal or watchdog termination. An
            # isolated group has been killed, so its pipes reach EOF; read
            # to EOF under the same output bound so a trailing event is never
            # dropped and the limit also holds after the process has exited.
            self._drain_pipes(selector, output, isolated=self.process_group_isolation)
            if (
                watchdog_result is None
                and self.max_output_bytes is not None
                and len(output["stdout"]) + len(output["stderr"]) > self.max_output_bytes
            ):
                watchdog_result = {"reason": "output_limit_exceeded"}
            completed_stdout = output["stdout"].decode("utf-8", errors="replace")
            completed_stderr = output["stderr"].decode("utf-8", errors="replace")
            elapsed = round(time.time() - start_t, 3)
            if watchdog_result is not None:
                metadata = _launch_metadata(LAUNCH_OUTCOME_LAUNCHED)
                metadata[WATCHDOG_TERMINATION_KEY] = watchdog_result["reason"]
                if PROVIDER_RETRY_AFTER_SECONDS_KEY in watchdog_result:
                    metadata[PROVIDER_RETRY_AFTER_SECONDS_KEY] = watchdog_result[PROVIDER_RETRY_AFTER_SECONDS_KEY]
                if isinstance(watchdog_result.get("diagnostics"), dict):
                    metadata["watchdog_diagnostics"] = watchdog_result["diagnostics"]
                return AgentExecutionResult(
                    agent_id=self.agent_id, role=role, command=cmd_str,
                    exit_code=-1, stdout=completed_stdout, stderr=completed_stderr,
                    duration_seconds=elapsed, success=False,
                    error_message=f"Provider watchdog terminated attempt: {watchdog_result['reason']}",
                    metadata=metadata,
                )
            return self._build_result(
                cmd_str, role, process.returncode,
                completed_stdout, completed_stderr, elapsed,
                timeout_source=TIMEOUT_SOURCE_TRANSCRIPT,
            )
        except subprocess.TimeoutExpired as exc:
            return self._build_timeout_result(
                cmd_str, role, timeout_seconds, start_t,
                exc.stdout, exc.stderr,
            )
        except (FileNotFoundError, NotADirectoryError, PermissionError) as exc:
            # The OS refused the spawn, so the executable really is missing or
            # unusable. This is the only in-flight error that means that.
            dur = round(time.time() - start_t, 3)
            return AgentExecutionResult(
                agent_id=self.agent_id,
                role=role,
                command=cmd_str,
                exit_code=127,
                stdout="",
                stderr=str(exc),
                duration_seconds=dur,
                success=False,
                error_message=str(exc),
                metadata={LAUNCH_OUTCOME_KEY: LAUNCH_OUTCOME_SPAWN_FAILED},
            )
        except Exception as exc:
            dur = round(time.time() - start_t, 3)
            return AgentExecutionResult(
                agent_id=self.agent_id,
                role=role,
                command=cmd_str,
                exit_code=-1,
                stdout="",
                stderr=str(exc),
                duration_seconds=dur,
                success=False,
                error_message=str(exc),
            )
        finally:
            if selector is not None:
                selector.close()
            if process is not None:
                if self.process_group_isolation:
                    if process.poll() is None:
                        self._kill_and_wait(process)
                    else:
                        try:
                            os.killpg(process.pid, signal.SIGKILL)
                        except ProcessLookupError:
                            pass
                for stream in (process.stdout, process.stderr):
                    if stream is not None:
                        try:
                            stream.close()
                        except OSError:
                            pass


# Built-in specialized CLI agent backend instances
class ClaudeCodeBackend(SubprocessAgentBackend):
    """Headless Claude Code with bounded, per-invocation tool permissions.

    The invocation used to be a bare `claude -p <prompt>`. In the
    HOWLFRAM-SLOPFIX-04 canary that run diagnosed the defect correctly, reported
    that every Bash attempt "requires approval", produced no repository delta,
    and exited 0 -- which was recorded as a successful implementation.

    Permissions are passed as command-line flags for one invocation only. No
    global Claude Code configuration is written, so interactive sessions are
    unaffected. `--dangerously-skip-permissions` and
    `--permission-mode bypassPermissions` are never emitted.
    """

    # `--output-format json` prints one result object at exit, nothing before.
    streams_progress_events = False

    def __init__(self, operator_settings: Optional[Any] = None):
        super().__init__("claude_code", "claude")
        self.operator_settings = operator_settings

    def build_execution_profile(
        self,
        task: Optional[TaskSpec] = None,
        cwd: Optional[Union[str, Path]] = None,
        role: str = "implementation",
    ) -> ProviderExecutionProfile:
        """Derives this invocation's permissions from the target project."""
        project_context = None
        verification_plan = None
        if cwd is not None:
            try:
                from howlplane.control_plane.project_adapter import ProjectAdapter

                project_context = ProjectAdapter.discover(Path(cwd))
                verification_plan = ProjectAdapter.create_verification_plan(
                    project_context, getattr(task, "task_id", "unknown") if task else "unknown"
                )
            except Exception:
                # Permission derivation must never block execution; without a
                # discovered project the profile degrades to tools plus read-only
                # git, which is bounded rather than broadened.
                pass
        return build_execution_profile(
            role=role,
            task=task,
            project_context=project_context,
            verification_plan=verification_plan,
            operator_settings=self._operator_settings(),
        )

    def probe_readiness(self) -> BackendReadiness:
        readiness = super().probe_readiness()
        if not readiness.installed:
            readiness.unattended_mutation_capable = False
            readiness.capability_reason = "MISSING_EXECUTABLE"
            return readiness
        profile = self.build_execution_profile(None, None, "implementation")
        readiness.unattended_mutation_capable = profile.mutation_capable
        readiness.capability_reason = (
            profile.permission_mode
            if profile.mutation_capable
            else "Mutation tools disallowed by configuration"
        )
        return readiness

    def build_command(
        self,
        task: TaskSpec,
        cwd: Path,
        role: str,
        prompt: str,
        timeout_seconds: int = 300,
        **kwargs,
    ) -> List[str]:
        profile = self.build_execution_profile(task, cwd, role)
        # RoleDispatcher names the role of another domain "domain:role", such as "writing:writer".
        # Its prompt is complete, and there is no change to review and no plan to verify.
        if ":" not in role:
            prompt = f"{prompt}\n\n{_tool_bounds_note(profile)}"
        cmd = ["claude", "-p", prompt, "--output-format", "json"]
        allowed = profile.allowed_tools()
        if allowed:
            cmd += ["--allowedTools", *allowed]
        if profile.disallowed_tools:
            cmd += ["--disallowedTools", *profile.disallowed_tools]
        if profile.permission_mode:
            cmd += ["--permission-mode", profile.permission_mode]
        return cmd

    def execute(self, task: TaskSpec, cwd, role: str = "implementation", **kwargs):
        """Runs Claude Code and interprets its structured result envelope.

        `--output-format json` makes stdout a result object rather than prose.
        The human-readable `result` is restored as stdout so downstream evidence
        and classification see what the agent actually said, and any reported
        `permission_denials` are recorded structurally.
        """
        result = super().execute(task=task, cwd=cwd, role=role, **kwargs)
        envelope = _parse_claude_result_envelope(result.stdout)
        if envelope is None:
            if _reports_permission_block(result.stdout):
                result.metadata[TOOL_PERMISSION_KEY] = TOOL_PERMISSION_DENIED
                result.metadata["denied_tools"] = ["unreported"]
                if result.success:
                    result.success = False
                    result.metadata[REFUSAL_ONLY_FAILURE_KEY] = True
                    result.error_message = (
                        "Required tool permissions were unavailable: unreported"
                    )
            return result

        text = envelope.get("result")
        if isinstance(text, str) and text:
            result.stdout = text
        denials = envelope.get("permission_denials") or []
        result.metadata["claude_session_id"] = envelope.get("session_id")
        result.metadata["claude_subtype"] = envelope.get("subtype")
        if isinstance(envelope.get("is_error"), bool):
            result.metadata["claude_is_error"] = envelope["is_error"]
        if envelope.get("is_error") is True:
            result.success = False
            if isinstance(text, str) and text.strip():
                result.metadata[TERMINAL_PROVIDER_ERROR_KEY] = text.strip()
                result.error_message = text.strip()
            elif not result.error_message:
                result.error_message = "Claude Code reported a terminal error"

        denied_tools = sorted(
            {
                str(entry.get("tool_name") or entry.get("tool") or "unknown")
                for entry in denials
                if isinstance(entry, dict)
            }
        )
        denied_commands = sorted(
            {
                command
                for entry in denials
                if isinstance(entry, dict)
                for command in (_denied_command(entry),)
                if command
            }
        )
        unnamed_denials = sum(
            1
            for entry in denials
            if isinstance(entry, dict) and not _denied_command(entry)
        )

        if not denied_tools and _reports_permission_block(text):
            # The CLI did not populate `permission_denials`, but the agent
            # explicitly said it was blocked on approval. Reported honestly as
            # a permission failure rather than a silent empty success.
            denied_tools = ["unreported"]

        if denied_tools and _verdict_survives_denial(role, text, envelope):
            # A read-only role was refused a command it was never granted, yet still
            # returned its verdict. The refusal is evidence, not a provider failure:
            # failing here discarded every Claude review and benched Claude from
            # review roles (Objective 1 dogfood, 2026-11-07).
            result.metadata[READ_ONLY_DENIALS_KEY] = denied_commands or denied_tools
            denied_tools = []
        if denied_tools:
            result.metadata[TOOL_PERMISSION_KEY] = TOOL_PERMISSION_DENIED
            result.metadata["denied_tools"] = denied_tools
            if denied_commands:
                result.metadata["denied_commands"] = denied_commands
            if unnamed_denials:
                result.metadata["unnamed_denials"] = unnamed_denials
            if result.success:
                result.success = False
                result.metadata[REFUSAL_ONLY_FAILURE_KEY] = True
                # Name the command when one is known: "Bash" alone does not say
                # whether the bound was wrong or the request was illegitimate.
                detail = ", ".join(denied_commands or denied_tools)
                result.error_message = (
                    "Required tool permissions were unavailable: " + detail
                )
        return result


class CodexBackend(SubprocessAgentBackend):
    def __init__(self):
        def _codex_cmd(t, c, r, p, timeout_seconds: int = 300, **kwargs):
            # Codex defaults to a read-only sandbox; only the roles allowed to
            # change the repository (implementation, remediation) get a
            # writable workspace.
            if not is_mutating_role(r):
                return ["codex", "exec", "--skip-git-repo-check", p]
            network = ["-c", "sandbox_workspace_write.network_access=true"] if (getattr(t, "metadata", None) or {}).get("worker_network") else []
            return [
                "codex",
                "exec",
                "--skip-git-repo-check",
                "--sandbox",
                "workspace-write",
                *network,
                p,
            ]
        super().__init__("codex", "codex", _codex_cmd)


class GeminiCLIBackend(SubprocessAgentBackend):
    # The launcher passes no read-only mode for any role: a review runs the same
    # `gemini -p` command as an implementation. Whether that stays read-only
    # depends on the CLI version and the operator's own Gemini settings, which
    # HowlPlane neither sets nor checks, so no role that may not change the
    # repository is given to it (issues.md #38).
    enforces_read_only = False

    def __init__(self):
        def _gemini_cmd(t, c, r, p, timeout_seconds: int = 300, **kwargs):
            return ["gemini", "-p", p]
        super().__init__("gemini_cli", "gemini", _gemini_cmd)


# Wall-clock headroom between agy's own print deadline and the harness kill.
# Handing agy the harness budget verbatim races the two: agy needs time after
# its deadline to emit its timeout message and exit, so subprocess.TimeoutExpired
# normally wins and the run is classified EXECUTION_BUDGET_EXCEEDED (harness)
# instead of by transport (transcript), nondeterministically and with agy's own
# diagnostic output discarded by the kill.
#
# To satisfy both intents (preserving agy's diagnostic transcript without
# misclassifying a budget timeout as a transport failure that benches a healthy
# provider), AgyBackend tags timeouts attributable to this derived print-timeout
# as budget-derived (EXECUTION_BUDGET_EXCEEDED). Genuine provider-reported
# transport errors (e.g. gateway timeout, connection refused) remain classified
# as TRANSPORT_UNAVAILABLE.
AGY_PRINT_TIMEOUT_HEADROOM_SECONDS = 15


class AgyBackend(SubprocessAgentBackend):
    # `agy -p` prints its answer at the end; HP-SELF-30 captured no stdout at
    # all in two minutes of a healthy run.
    streams_progress_events = False
    # `--mode plan` makes no read-only guarantee: as a reviewer agy ran the
    # project's CLI, used the network and rewrote tracked files (DOG-037).
    enforces_read_only = False

    def __init__(self):
        def _agy_cmd(t, c, r, p, timeout_seconds: int = 300, **kwargs):
            print_timeout = max(1, timeout_seconds - AGY_PRINT_TIMEOUT_HEADROOM_SECONDS)
            return [
                "agy",
                "-p", p,
                "--mode", "accept-edits" if is_mutating_role(r) else "plan",
                "--print-timeout", f"{print_timeout}s",
            ]
        super().__init__("agy", "agy", _agy_cmd)

    def execute(
        self,
        task: TaskSpec,
        cwd: Union[str, Path],
        role: str = "implementation",
        timeout_seconds: int = 300,
        env_vars: Optional[Dict[str, str]] = None,
        prompt_override: Optional[str] = None,
        **kwargs,
    ) -> AgentExecutionResult:
        result = super().execute(
            task=task,
            cwd=cwd,
            role=role,
            timeout_seconds=timeout_seconds,
            env_vars=env_vars,
            prompt_override=prompt_override,
            **kwargs,
        )
        # agy can exit zero while its turn is still running. That acknowledges
        # delivery of partial output, not completion of engineering work. Keep
        # the actual exit code, but send this result through the existing
        # timeout salvage/failover path instead of starting review/remediation.
        partial_timeout = next((line.strip() for line in result.stderr.splitlines()
                                if re.fullmatch(
                                    r"\[agy\] print timeout after (?:\d+(?:\.\d+)?(?:ms|h|m|s))+"
                                    r" with turn in progress; returning partial output",
                                    line.strip(),
                                )), None)
        if partial_timeout:
            result.success = False
            result.timed_out = True
            result.error_message = partial_timeout
        if result.timed_out and result.metadata.get(TIMEOUT_SOURCE_KEY) != TIMEOUT_SOURCE_HARNESS:
            combined = f"{result.stderr}\n{result.stdout}".lower()
            genuine_transport_markers = (
                "connection refused",
                "transport unavailable",
                "network unreachable",
                "gateway timeout",
                "read timeout",
                "connection timed out",
                "connection reset",
            )
            if not any(marker in combined for marker in genuine_transport_markers):
                if result.metadata is None:
                    result.metadata = {}
                result.metadata[TIMEOUT_SOURCE_KEY] = TIMEOUT_SOURCE_BUDGET
                result.metadata[BUDGET_DERIVED_KEY] = True
        return result


class DevinCLIBackend(SubprocessAgentBackend):
    def __init__(self):
        def _devin_cmd(t, c, r, p, timeout_seconds: int = 300, **kwargs):
            return ["devin", "-p", p, "--permission-mode", "accept-edits" if is_mutating_role(r) else "auto"]
        super().__init__("devin_cli", "devin", _devin_cmd)


class CursorBackend(SubprocessAgentBackend):
    """Cursor Agent CLI non-interactive adapter.

    Uses the installed ``agent`` executable in print mode, which is Cursor's
    supported non-interactive automation interface. The ``agent`` binary is
    distinct from the IDE launcher (``cursor``) and does not require the IDE.
    Planning uses ``--mode plan``. Every other role that may not change the
    repository (review, the named reviewer roles, acceptance) uses
    ``--mode ask``: both are read-only, but in print mode ``plan`` builds a
    plan instead of answering, so a review came back as a bare newline after
    minutes (DOG-006). Implementation and remediation use the default editing
    mode.
    """

    def __init__(self):
        def _cursor_cmd(task, cwd, role, prompt, **kwargs):
            command = ["agent", "-p", prompt, "--output-format", "text", "--workspace", str(cwd)]
            if role == "planning":
                command += ["--mode", "plan"]
            elif not is_mutating_role(role):
                command += ["--mode", "ask"]
            return command
        super().__init__("cursor", "agent", _cursor_cmd)


class OpenCodeBackend(SubprocessAgentBackend):
    """OpenCode 2.6 standalone, text-only planning with no repository tools."""

    process_group_isolation = True
    streaming_launch_required = True
    max_output_bytes = 4 * 1024 * 1024
    enforces_read_only = True
    supported_cli_version = "2.6.4"

    _ENVIRONMENT_KEYS = (
        "HOME", "PATH", "USER", "LOGNAME", "SHELL", "LANG", "LC_ALL",
        "TERM", "TMPDIR", "XDG_DATA_HOME", "XDG_STATE_HOME",
        "XDG_CACHE_HOME", "XDG_RUNTIME_DIR", "SSL_CERT_FILE",
        "SSL_CERT_DIR", "NODE_EXTRA_CA_CERTS", "HTTP_PROXY",
        "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY", "http_proxy",
        "https_proxy", "all_proxy", "no_proxy",
    )
    _ERROR_CLASSES = {
        "unauthenticated": "AUTHENTICATION_REQUIRED",
        "authentication_required": "AUTHENTICATION_REQUIRED",
        "permission_denied": "AUTHENTICATION_REQUIRED",
        "entitlementerror": "AUTHENTICATION_REQUIRED",
        "forbidden": "AUTHENTICATION_REQUIRED",
        "resource_exhausted": "QUOTA_EXHAUSTED",
        "quota_exhausted": "QUOTA_EXHAUSTED",
        "insufficient_quota": "QUOTA_EXHAUSTED",
        "usage_limit_reached": "SESSION_LIMIT",
        "session_limit": "SESSION_LIMIT",
        "rate_limit_error": "RATE_LIMITED",
        "rate_limit_exceeded": "RATE_LIMITED",
        "too_many_requests": "RATE_LIMITED",
        "provider_no_route": "CAPABILITY_FAILURE",
        "model_unavailable": "CAPABILITY_FAILURE",
        "provider_unavailable": "PROVIDER_UNAVAILABLE",
        "service_unavailable": "PROVIDER_UNAVAILABLE",
        "overloaded_error": "PROVIDER_UNAVAILABLE",
        "network_error": "TRANSPORT_UNAVAILABLE",
        "transport_unavailable": "TRANSPORT_UNAVAILABLE",
        "connection_error": "TRANSPORT_UNAVAILABLE",
    }

    def __init__(self, operator_settings: Optional[Any] = None):
        super().__init__("opencode", "opencode")
        self.operator_settings = operator_settings

    def _model_id(self) -> Optional[str]:
        """The configured selector is the only selector attestations may cover."""
        settings = self._operator_settings()
        return getattr(settings, "model_id", None) if settings else None

    def _run_metadata_command(
        self, argv: List[str], timeout: int = 5, *, require_success: bool = True,
    ) -> Optional[subprocess.CompletedProcess]:
        try:
            with self._isolated_launch_context() as (cwd, launch_env):
                completed = subprocess.run(
                    argv,
                    cwd=cwd,
                    capture_output=True,
                    text=True,
                    timeout=timeout,
                    stdin=subprocess.DEVNULL,
                    env=self.build_environment(launch_env),
                )
        except (OSError, subprocess.TimeoutExpired):
            return None
        return completed if not require_success or completed.returncode == 0 else None

    def _version_supported(self) -> bool:
        """Only the reviewed standalone policy and event contract is eligible."""
        completed = self._run_metadata_command([self.binary_name, "--version"])
        if completed is None:
            return False
        match = re.fullmatch(r"opencode v(\d+\.\d+\.\d+)", completed.stdout.strip())
        return bool(match and match.group(1) == self.supported_cli_version)

    def _configuration_error(self, model_id: Optional[str]) -> Optional[str]:
        settings = self._operator_settings()
        if settings is None:
            return "NOT_CONFIGURED"
        if not getattr(settings, "enabled", False):
            return "OPERATOR_DISABLED"
        return provider_configuration_error(
            AgentRegistry().get_resource(self.agent_id),
            settings,
        )

    def probe_readiness(self) -> BackendReadiness:
        installed = self.is_available()
        if not installed:
            return BackendReadiness(
                status=ReadinessStatus.MISSING_EXECUTABLE,
                installed=False,
                reachable=None,
                authentication=AuthenticationStatus.UNKNOWN,
                reason="MISSING_EXECUTABLE",
                evidence="executable:opencode",
                unattended_mutation_capable=False,
                capability_reason="MISSING_EXECUTABLE",
            )
        error = self._configuration_error(self._model_id())
        if error is None and not self._version_supported():
            error = "UNSUPPORTED_CLI_VERSION"
        return BackendReadiness(
            status=ReadinessStatus.UNAVAILABLE if error else ReadinessStatus.READY,
            installed=True,
            reachable=None,
            authentication=AuthenticationStatus.UNKNOWN,
            reason=error,
            evidence="executable:opencode;text-only-planning",
            unattended_mutation_capable=False,
            capability_reason=error or "text_only_planning",
        )

    def build_command(
        self,
        task: TaskSpec,
        cwd: Path,
        role: str,
        prompt: str,
        timeout_seconds: int = 300,
        **kwargs,
    ) -> List[str]:
        return [
            "opencode", "--standalone", "run", "--format", "json",
            "--archived", "--agent", "plan", "--", prompt,
        ]

    def _add_model_arguments(self, cmd_args: List[str], model_id: str) -> List[str]:
        return [*cmd_args[:3], "--model", model_id, *cmd_args[3:]]

    def _command_for_record(self, cmd_args: List[str]) -> str:
        sanitized = [*cmd_args[:-1], "<redacted>"] if cmd_args else cmd_args
        return _redact_command(" ".join(shlex.quote(c) for c in sanitized))

    def build_environment(self, env_vars: Optional[Dict[str, str]]) -> Dict[str, str]:
        env = {
            key: os.environ[key]
            for key in self._ENVIRONMENT_KEYS
            if key in os.environ
        }
        env.setdefault("PATH", os.defpath)
        env.setdefault("HOME", str(Path.home()))
        # Only the temporary config root is accepted from the launcher. Native
        # auth stays in XDG_DATA_HOME; no provider API key is propagated.
        if env_vars and env_vars.get("XDG_CONFIG_HOME"):
            env["XDG_CONFIG_HOME"] = env_vars["XDG_CONFIG_HOME"]
        env["OPENCODE_DISABLE_FREE_MODELS"] = "1"
        return env

    @staticmethod
    def _policy_document() -> Dict[str, Any]:
        statements = [
            {"action": "provider.use", "resource": "*", "effect": "deny"},
            {"action": "provider.use", "resource": "opencode-go", "effect": "allow"},
        ]
        denied_resources = [
            "read:*", "edit:*", "glob:*", "grep:*", "shell:*",
            "external_directory:*", "subagent:*", "execute:*", "question:*",
            "webfetch:*", "generate_image:*", "generate_video:*",
        ]
        # OpenCode resolves the last matching statement. Deny every tool first,
        # then name the known tools so a catalog change cannot silently widen
        # access if wildcard matching ever differs from the reviewed build.
        statements.append({"action": "tool.use", "resource": "*", "effect": "deny"})
        statements.extend(
            {"action": "tool.use", "resource": resource, "effect": "deny"}
            for resource in denied_resources
        )
        statements.extend(
            {"action": action, "resource": "*", "effect": "deny"}
            for action in ("mcp.use", "skill.use", "plugin.use", "websearch.use")
        )
        return {
            "$schema": "https://opencode.ai/config.json",
            "providers": {
                "opencode-go": {
                    "settings": {"baseURL": "https://opencode.ai/inference/go/openai/v1"}
                }
            },
            "plugins": [],
            "mcp": {"servers": {}},
            "policies": statements,
        }

    @contextmanager
    def _isolated_launch_context(self, env_vars: Optional[Dict[str, str]] = None):
        temp_root = private_temp_root()
        with tempfile.TemporaryDirectory(prefix="howlplane-opencode-", dir=temp_root) as config_root, \
                tempfile.TemporaryDirectory(prefix="howlplane-opencode-cwd-", dir=temp_root) as empty_cwd:
            config_dir = Path(config_root) / "opencode"
            config_dir.mkdir(mode=0o700)
            policy_path = config_dir / "opencode.json"
            policy_path.write_text(json.dumps(self._policy_document(), sort_keys=True), encoding="utf-8")
            policy_path.chmod(0o600)
            launch_env = dict(env_vars or {})
            launch_env["XDG_CONFIG_HOME"] = config_root
            yield empty_cwd, launch_env

    @staticmethod
    def _policy_failure(agent_id: str, role: str, reason: str) -> AgentExecutionResult:
        return AgentExecutionResult(
            agent_id=agent_id,
            role=role,
            command="opencode <not launched>",
            exit_code=2,
            stdout="",
            stderr="",
            duration_seconds=0.0,
            success=False,
            error_message=reason,
            metadata={PROVIDER_FAILURE_CLASS_KEY: "POLICY_FAILURE"},
        )

    def execute(
        self,
        task: TaskSpec,
        cwd: Union[str, Path],
        role: str = "planning",
        prompt_override: Optional[str] = None,
        timeout_seconds: int = 300,
        env_vars: Optional[Dict[str, str]] = None,
        **kwargs,
    ) -> AgentExecutionResult:
        if role != "planning":
            return self._policy_failure(self.agent_id, role, "ROLE_NOT_SUPPORTED")
        metadata = getattr(task, "metadata", None)
        if not has_permitted_data_class(metadata):
            return self._policy_failure(self.agent_id, role, "PRIVACY_UNVERIFIED")
        model_id = self._model_id()
        configuration_error = self._configuration_error(model_id)
        if configuration_error:
            return self._policy_failure(self.agent_id, role, configuration_error)
        requested_model = kwargs.get("model_id")
        if requested_model and requested_model != "UNKNOWN" and requested_model != model_id:
            return self._policy_failure(self.agent_id, role, "MODEL_ID_MISMATCH")
        if not self.is_available():
            # Never launch outside the temporary policy; report the unlaunched fact.
            return AgentExecutionResult(
                agent_id=self.agent_id,
                role=role,
                command="opencode <not launched>",
                exit_code=127,
                stdout="",
                stderr="",
                duration_seconds=0.0,
                success=False,
                error_message="MISSING_EXECUTABLE",
                metadata={
                    LAUNCH_OUTCOME_KEY: LAUNCH_OUTCOME_NOT_INSTALLED,
                    PROVIDER_FAILURE_CLASS_KEY: "MISSING_EXECUTABLE",
                },
            )
        if not self._version_supported():
            return self._policy_failure(self.agent_id, role, "UNSUPPORTED_CLI_VERSION")
        kwargs["model_id"] = model_id
        # A text-only planner needs no repository. It always runs in a fresh
        # empty directory so repository-local OpenCode configuration, plugins
        # or policy files can never apply; the task directory is never its cwd.
        with self._isolated_launch_context(env_vars) as (empty_cwd, launch_env):
            result = super().execute(
                task=task,
                cwd=empty_cwd,
                role=role,
                prompt_override=prompt_override,
                timeout_seconds=timeout_seconds,
                env_vars=launch_env,
                **kwargs,
            )
        if result.metadata is None:
            result.metadata = {}
        result.metadata["model"] = model_id
        result.metadata["requested_model"] = model_id
        raw_stdout = result.stdout
        result.stderr = ""
        result.metadata.pop("watchdog_diagnostics", None)
        # OpenCode capacity and failure hints must originate in its decoded
        # structured events, not inherited transcript/watchdog prose.
        result.metadata.pop(TERMINAL_PROVIDER_ERROR_KEY, None)
        result.metadata.pop(PROVIDER_RETRY_AFTER_SECONDS_KEY, None)
        if result.metadata.get(TIMEOUT_SOURCE_KEY) not in (
            TIMEOUT_SOURCE_HARNESS, TIMEOUT_SOURCE_BUDGET
        ):
            # Generated or provider text never sets timeout evidence: the
            # shared transcript scan is discarded; only the harness may time out.
            result.timed_out = False
            result.metadata.pop(TIMEOUT_SOURCE_KEY, None)
        if result.metadata.get(TIMEOUT_SOURCE_KEY) in (
            TIMEOUT_SOURCE_HARNESS, TIMEOUT_SOURCE_BUDGET
        ):
            result.stdout = ""
            result.metadata[PROVIDER_FAILURE_CLASS_KEY] = "EXECUTION_BUDGET_EXCEEDED"
            return result
        if result.metadata.get(WATCHDOG_TERMINATION_KEY) == "output_limit_exceeded":
            result.stdout = ""
            result.metadata[PROVIDER_FAILURE_CLASS_KEY] = "MALFORMED_OUTPUT"
            return result
        if result.metadata.get(WATCHDOG_TERMINATION_KEY):
            if result.metadata[WATCHDOG_TERMINATION_KEY] == WATCHDOG_TERMINATION_EXHAUSTION:
                result = self._normalize_json_events(result, model_id, raw_stdout)
                if result.metadata.get(TERMINAL_PROVIDER_ERROR_KEY) and not result.success:
                    return result
            result.success = False
            result.stdout = ""
            result.metadata[PROVIDER_FAILURE_CLASS_KEY] = "ENGINEERING_FAILURE"
            return result
        return self._normalize_json_events(result, model_id, raw_stdout)

    _SAFE_TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/@#-]{0,255}")
    _SAFE_SESSION = re.compile(r"ses_[A-Za-z0-9]{1,64}")
    _SAFE_ACTION = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:*-]{0,63}")
    _TOKEN_FIELDS = ("input", "output", "reasoning", "total")
    _MAX_COUNTER = 10 ** 12

    @classmethod
    def _bounded_number(cls, value: Any) -> Optional[Union[int, float]]:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return None
        if value != value or value in (float("inf"), float("-inf")):
            return None
        if value < 0 or value > cls._MAX_COUNTER:
            return None
        return value

    @classmethod
    def _allowlisted_tokens(cls, usage: Any) -> Optional[Dict[str, Any]]:
        """Keep only bounded numeric counters; provider keys and strings are dropped."""
        if not isinstance(usage, dict):
            return None
        clean: Dict[str, Any] = {}
        for key in cls._TOKEN_FIELDS:
            number = cls._bounded_number(usage.get(key))
            if number is not None:
                clean[key] = number
        cache = usage.get("cache")
        if isinstance(cache, dict):
            kept = {
                key: number
                for key in ("read", "write")
                if (number := cls._bounded_number(cache.get(key))) is not None
            }
            if kept:
                clean["cache"] = kept
        return clean or None

    @classmethod
    def _error_kind(cls, error: Dict[str, Any]) -> str:
        kind = error.get("type")
        if not isinstance(kind, str):
            return ""
        return kind.strip().lower().replace("-", "_").replace(".", "_")

    @classmethod
    def _classify_provider_error(cls, error: Dict[str, Any]) -> str:
        status = error.get("status")
        if status in (401, 403):
            return "AUTHENTICATION_REQUIRED"
        kind = cls._error_kind(error)
        if kind in cls._ERROR_CLASSES:
            return cls._ERROR_CLASSES[kind]
        if status == 429:
            return "RATE_LIMITED"
        if status == 408:
            return "TRANSPORT_UNAVAILABLE"
        if type(status) is int and 500 <= status <= 599:
            return "PROVIDER_UNAVAILABLE"
        return "ENGINEERING_FAILURE"

    @classmethod
    def _model_selector_from_ref(cls, model: Any) -> Optional[str]:
        provider = model.get("providerID") if isinstance(model, dict) else None
        name = model.get("id") if isinstance(model, dict) else None
        variant = model.get("variant") if isinstance(model, dict) else None
        if (
            not isinstance(provider, str) or not isinstance(name, str)
            or (variant is not None and not (
                isinstance(variant, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}", variant)
            ))
        ):
            return None
        observed = f"{provider}/{name}"
        if variant:
            observed += f"#{variant}"
        return observed if cls._SAFE_TOKEN.fullmatch(observed) else None

    @staticmethod
    def _fail_model_mismatch(result: AgentExecutionResult) -> AgentExecutionResult:
        result.success = False
        result.error_message = "OpenCode selected a different model than configured"
        result.metadata[PROVIDER_FAILURE_CLASS_KEY] = "CAPABILITY_FAILURE"
        result.metadata["model_mismatch"] = True
        if result.metadata.get("model_observed"):
            result.metadata.setdefault("mismatched_model", result.metadata["model_observed"])
        return result

    @classmethod
    def _record_usage(cls, result: AgentExecutionResult, usage: Any, cost: Any) -> None:
        tokens = cls._allowlisted_tokens(usage)
        if tokens:
            result.metadata["tokens"] = tokens
        bounded_cost = cls._bounded_number(cost)
        if bounded_cost is not None:
            result.metadata["cost"] = bounded_cost

    @staticmethod
    def _append_text_content(content: Any, text_parts: List[str]) -> bool:
        if not isinstance(content, list):
            return True
        for item in content:
            if isinstance(item, dict) and item.get("type") == "text" and isinstance(item.get("text"), str):
                text_parts.append(item["text"])
        return False

    def _observed_model_from_session(self, session_id: str) -> Optional[str]:
        """Read model identity from the documented session API without inference."""
        if not self._SAFE_SESSION.fullmatch(session_id):
            return None
        completed = self._run_metadata_command(
            ["opencode", "api", "get", f"/api/session/{session_id}"]
        )
        if completed is None:
            return None
        try:
            document = json.loads(completed.stdout)
            data = document.get("data") if isinstance(document, dict) else None
            if isinstance(data, list):
                data = next((item for item in data if item.get("id") == session_id), None)
            if not isinstance(data, dict):
                return None
            return self._model_selector_from_ref(data.get("model"))
        except (ValueError, TypeError, AttributeError):
            return None

    def _normalize_json_events(
        self,
        result: AgentExecutionResult,
        model_id: str,
        raw_stdout: str,
    ) -> AgentExecutionResult:
        """Decode, then drop generated text from any result that is not a success."""
        result = self._decode_json_events(result, model_id, raw_stdout)
        if not result.success:
            result.stdout = ""
        return result

    _CONTENT_EVENTS = frozenset({
        "text", "session.text.delta", "session.text.ended", "model",
        "session.model.selected", "step_finish", "session.execution.succeeded",
        "assistant", "message", "session.message.content.updated", "session.idle",
    })

    def _decode_json_events(
        self,
        result: AgentExecutionResult,
        model_id: str,
        raw_stdout: str,
    ) -> AgentExecutionResult:
        text_parts: List[str] = []
        terminal_completed = False
        incomplete_finish = False
        malformed = False
        text_format: Optional[str] = None
        delta_buffer: List[str] = []
        model_mismatch = False
        model_observed: Optional[str] = None
        session_id: Optional[str] = None
        events_without_session = False
        structured_error: Optional[Dict[str, Any]] = None
        structured_class: Optional[str] = None
        denied_tools = set()
        result.stdout = ""

        def observe_model(model: Any) -> None:
            nonlocal model_observed, model_mismatch
            observed_full = self._model_selector_from_ref(model)
            if observed_full is None:
                return
            model_observed = observed_full
            if observed_full != model_id:
                model_mismatch = True
                result.metadata.setdefault("mismatched_model", observed_full)

        for line in raw_stdout.splitlines():
            if not line.strip():
                continue
            try:
                event = json.loads(line)
            except (ValueError, RecursionError):
                # Includes nesting too deep for the parser: bounded, not fatal.
                malformed = True
                continue
            event_type = event.get("type") if isinstance(event, dict) else None
            if not isinstance(event_type, str):
                malformed = True
                continue
            if any(
                event.get(key) is not None and not isinstance(event.get(key), dict)
                for key in ("part", "data")
            ):
                malformed = True
                continue
            part = event.get("part") or {}
            data = event.get("data") or {}
            seen_ids = [
                value for value in (
                    event.get("sessionID"), data.get("sessionID"), part.get("sessionID")
                )
                if value is not None
            ]
            if any(
                not isinstance(value, str) or not self._SAFE_SESSION.fullmatch(value)
                for value in seen_ids
            ):
                malformed = True
                continue
            if len(set(seen_ids)) > 1:
                malformed = True
                continue
            if seen_ids:
                if session_id is None:
                    session_id = seen_ids[0]
                elif seen_ids[0] != session_id:
                    malformed = True
                    continue
            elif event_type in self._CONTENT_EVENTS:
                events_without_session = True
            nested_part = data.get("part")
            event_names = (event_type, part.get("type"), data.get("type"),
                           nested_part.get("type") if isinstance(nested_part, dict) else None)
            if any(
                isinstance(name, str) and any(
                    segment.startswith("tool") for segment in name.lower().replace("-", "_").split(".")
                )
                for name in event_names
            ):
                # Any tool activity is a denied-tool attempt, whatever its finish.
                denied_tools.add("tool")
            # Nothing but usage and error evidence may follow completion.
            elif terminal_completed and event_type in self._CONTENT_EVENTS:
                malformed = True
                continue
            elif event_type == "text":
                if not isinstance(part.get("text"), str) or text_format == "v2":
                    malformed = True
                else:
                    text_format = "v1"
                    text_parts.append(part["text"])
            elif event_type == "session.text.delta":
                if not isinstance(data.get("delta"), str) or text_format == "v1":
                    malformed = True
                else:
                    text_format = "v2"
                    delta_buffer.append(data["delta"])
            elif event_type == "session.text.ended":
                completed = data.get("text")
                if not isinstance(completed, str) or text_format == "v1":
                    malformed = True
                else:
                    text_format = "v2"
                    # A completed text must equal the deltas streamed for it.
                    if delta_buffer and "".join(delta_buffer) != completed:
                        malformed = True
                    text_parts.append(completed)
                    delta_buffer = []
            elif event_type == "model":
                observed = event.get("model")
                if not isinstance(observed, str) or not self._SAFE_TOKEN.fullmatch(observed):
                    malformed = True
                else:
                    model_observed = observed
                    if observed != model_id:
                        model_mismatch = True
                        result.metadata.setdefault("mismatched_model", observed)
            elif event_type == "session.model.selected":
                observe_model(data.get("model"))
            elif event_type in {"assistant", "message"}:
                message = event.get("info") if isinstance(event.get("info"), dict) else event
                if message.get("type") != "user":
                    observe_model(message.get("model"))
                    content = message.get("content") or message.get("parts") or []
                    if self._append_text_content(content, text_parts):
                        malformed = True
                    finish = message.get("finish")
                    if finish == "stop":
                        terminal_completed = True
                    elif finish == "error":
                        error = message.get("error")
                        structured_error = error if isinstance(error, dict) else {}
                        structured_class = self._classify_provider_error(structured_error)
                    elif finish:
                        incomplete_finish = True
                    self._record_usage(result, message.get("tokens"), message.get("cost"))
            elif event_type == "session.message.content.updated":
                if self._append_text_content(data.get("content") or [], text_parts):
                    malformed = True
            elif event_type == "session.idle":
                if data.get("outcome") == "succeeded" or event.get("outcome") == "succeeded":
                    terminal_completed = True
            elif event_type == "step_finish":
                reason = part.get("finishReason", part.get("reason"))
                if reason == "stop":
                    terminal_completed = True
                else:
                    incomplete_finish = True
            elif event_type == "session.execution.succeeded":
                terminal_completed = True
            elif event_type == "permission.asked":
                action = data.get("action")
                denied_tools.add(
                    action if isinstance(action, str) and self._SAFE_ACTION.fullmatch(action)
                    else "unknown"
                )
            elif event_type in {"error", "session.execution.failed", "session.step.failed",
                                "session.execution.interrupted"}:
                if event_type == "error":
                    error = event.get("error")
                elif isinstance(data.get("error"), dict):
                    error = data["error"]
                else:
                    error = {"type": event_type}
                if not isinstance(error, dict):
                    error = {}
                failure = self._classify_provider_error(error)
                # A specific class is never replaced by a later generic one.
                if structured_error is None or (
                    structured_class == "ENGINEERING_FAILURE" and failure != structured_class
                ):
                    structured_error, structured_class = error, failure

            self._record_usage(
                result,
                part.get("tokens") if event_type == "step_finish" else data.get("tokens"),
                part.get("cost") if event_type == "step_finish" else data.get("cost"),
            )

        if delta_buffer:
            # v2 text is only trusted once a completed text confirms it.
            malformed = True
        if session_id and events_without_session:
            # Once any identity appears, every content event must carry it.
            malformed = True
        # A terminal event must be preceded by generated content.
        if terminal_completed and not text_parts:
            malformed = True

        if session_id:
            result.metadata["opencode_session_id"] = session_id
        if text_parts:
            result.stdout = "".join(text_parts)
        if model_observed:
            result.metadata["model_observed"] = model_observed
        if model_mismatch:
            result.metadata["model_mismatch"] = True
        if denied_tools:
            result.metadata[TOOL_PERMISSION_KEY] = TOOL_PERMISSION_DENIED
            result.metadata["denied_tools"] = sorted(denied_tools)
        if structured_error is not None:
            # Provider prose is never retained: the class and bounded numbers
            # are the evidence, not the provider's message.
            result.success = False
            result.error_message = f"OpenCode provider error: {structured_class}"
            result.metadata[TERMINAL_PROVIDER_ERROR_KEY] = result.error_message
            kind = self._error_kind(structured_error)
            if kind in self._ERROR_CLASSES:
                result.metadata["provider_error_type"] = kind
            result.metadata["provider_failure_class"] = structured_class
            status = structured_error.get("status")
            if isinstance(status, int) and not isinstance(status, bool) and 100 <= status <= 599:
                result.metadata["provider_error_status"] = status
            retry_ms = self._bounded_number(structured_error.get("retryAfterMs"))
            max_retry_seconds = (
                OPENCODE_SUBSCRIPTION_RETRY_MAX_SECONDS
                if structured_class in ("SESSION_LIMIT", "QUOTA_EXHAUSTED")
                else OPENCODE_TRANSIENT_RETRY_MAX_SECONDS
            )
            if (
                structured_class in (
                    "SESSION_LIMIT", "QUOTA_EXHAUSTED", "RATE_LIMITED",
                    "PROVIDER_UNAVAILABLE", "TRANSPORT_UNAVAILABLE",
                )
                and retry_ms is not None and retry_ms <= max_retry_seconds * 1000
            ):
                # The pool only honours an integer number of seconds.
                result.metadata[PROVIDER_RETRY_AFTER_SECONDS_KEY] = math.ceil(retry_ms / 1000)
            return result
        if denied_tools:
            result.success = False
            result.error_message = "OpenCode requested a denied tool"
            result.metadata[TOOL_PERMISSION_KEY] = TOOL_PERMISSION_DENIED
            result.metadata["denied_tools"] = sorted(denied_tools)
            result.metadata[PROVIDER_FAILURE_CLASS_KEY] = "EXECUTION_PERMISSION_REQUIRED"
            return result
        if model_mismatch:
            return self._fail_model_mismatch(result)
        if result.exit_code != 0:
            result.success = False
            result.error_message = f"Process exited with code {result.exit_code}"
            result.metadata[PROVIDER_FAILURE_CLASS_KEY] = "ENGINEERING_FAILURE"
            return result
        if (
            malformed or incomplete_finish or not terminal_completed
            or not result.stdout.strip()
        ):
            result.success = False
            result.stdout = ""
            result.error_message = "OpenCode returned incomplete or malformed JSON events"
            result.metadata[PROVIDER_FAILURE_CLASS_KEY] = "MALFORMED_OUTPUT"
            return result
        if not model_observed and session_id:
            observed = self._observed_model_from_session(session_id)
            if observed:
                model_observed = observed
                result.metadata["model_observed"] = observed
                if observed != model_id:
                    model_mismatch = True
        if model_mismatch:
            return self._fail_model_mismatch(result)
        if not model_observed:
            result.success = False
            result.error_message = "OpenCode did not report its model identity"
            result.metadata[PROVIDER_FAILURE_CLASS_KEY] = "CAPABILITY_FAILURE"
            return result
        result.success = True
        result.error_message = None
        return result


class OllamaLocalBackend(AgentBackend):
    """
    Real local inference backend for the canonical Tier-3 local model
    (qwen2.5-coder:7b-instruct) via Ollama's HTTP API (#58 Phase 4).

    Truthful attribution: this backend only reports `implementing_provider =
    local_ollama` when actual local inference executed. Unavailability,
    resource constraints, and concurrency contention are returned as
    distinct, non-exhaustion failure classifications (see provider_pool.py's
    `detect_exhaustion` special-casing of local providers).
    """

    agent_id = "local_ollama"

    def __init__(
        self,
        model: str = OLLAMA_DEFAULT_MODEL,
        context_length: int = OLLAMA_DEFAULT_CONTEXT_LENGTH,
        min_available_ram_gib: float = OLLAMA_DEFAULT_MIN_AVAILABLE_RAM_GIB,
        host: str = OLLAMA_DEFAULT_HOST,
        repo_root: Union[str, Path] = ".",
        diagnostics_fn: Optional[Callable[[], "OllamaDiagnostics"]] = None,
        http_generate: Optional[Callable[[Dict[str, Any], float], Dict[str, Any]]] = None,
        memory_reader: Callable[[], Optional[float]] = read_available_memory_gib,
        keep_alive: Union[int, str] = OLLAMA_DEFAULT_KEEP_ALIVE,
    ):
        self.model = model
        self.context_length = context_length
        self.min_available_ram_gib = min_available_ram_gib
        self.host = host
        self.repo_root = Path(repo_root).resolve()
        self._memory_reader = memory_reader
        # Ollama's own implicit default keep_alive is "5m" when the field is
        # omitted entirely -- the prior implementation never sent this key
        # at all, so "5m" here preserves that behavior explicitly rather
        # than changing it. Overnight-safe campaigns construct a separate
        # instance with keep_alive=0 (unload immediately after each
        # inference, #59 Phase 17) rather than changing this default, which
        # would also affect normal interactive/local development use.
        self.keep_alive = keep_alive
        self._diagnostics_fn = diagnostics_fn or (
            lambda: diagnose_ollama(
                model=self.model,
                min_available_ram_gib=self.min_available_ram_gib,
                host=self.host,
                memory_reader=self._memory_reader,
            )
        )
        self._http_generate = http_generate or self._default_http_generate

    def diagnose(self) -> OllamaDiagnostics:
        return self._diagnostics_fn()

    def is_available(self) -> bool:
        return self.diagnose().available

    def probe_readiness(self) -> BackendReadiness:
        """Checks the local runtime, model tag, and memory without generation."""
        diag = self.diagnose()
        status_by_reason = {
            OllamaAvailabilityReason.NOT_INSTALLED: ReadinessStatus.MISSING_EXECUTABLE,
            OllamaAvailabilityReason.SERVICE_UNAVAILABLE: ReadinessStatus.UNREACHABLE,
            OllamaAvailabilityReason.MODEL_NOT_INSTALLED: ReadinessStatus.UNAVAILABLE,
            OllamaAvailabilityReason.RESOURCE_CONSTRAINED: ReadinessStatus.UNAVAILABLE,
            OllamaAvailabilityReason.AVAILABLE: ReadinessStatus.READY,
        }
        return BackendReadiness(
            status=status_by_reason.get(diag.reason, ReadinessStatus.UNKNOWN),
            installed=(diag.reason != OllamaAvailabilityReason.NOT_INSTALLED),
            reachable=diag.reason not in (
                OllamaAvailabilityReason.NOT_INSTALLED,
                OllamaAvailabilityReason.SERVICE_UNAVAILABLE,
            ),
            authentication=AuthenticationStatus.NOT_APPLICABLE,
            reason=None if diag.available else diag.reason,
            evidence="local_ollama_diagnostics",
        )

    def _default_http_generate(self, payload: Dict[str, Any], timeout: float) -> Dict[str, Any]:
        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            f"{self.host}/api/generate", data=data,
            headers={"Content-Type": "application/json"}, method="POST",
        )
        # fixed local Ollama endpoint
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # nosec B310
            return json.loads(resp.read().decode("utf-8"))

    def execute(
        self,
        task: TaskSpec,
        cwd: Union[str, Path],
        role: str = "implementation",
        prompt_override: Optional[str] = None,
        timeout_seconds: int = OLLAMA_DEFAULT_TIMEOUT_SECONDS,
        env_vars: Optional[Dict[str, str]] = None,
        **kwargs,
    ) -> AgentExecutionResult:
        start_iso = datetime.now(timezone.utc).isoformat()
        task_id = task.task_id if task else "unknown"
        command_repr = f"ollama_local:{self.model}"

        # 1. Memory safety FIRST: never launch inference before confirming headroom.
        diag = self.diagnose()
        if not diag.available:
            return AgentExecutionResult(
                agent_id=self.agent_id, role=role, command=command_repr,
                exit_code=-2, stdout="", stderr=diag.detail,
                duration_seconds=0.0, success=False,
                error_message=diag.reason,
                metadata={
                    "provider": self.agent_id, "model": self.model, "task_id": task_id,
                    "availability_reason": diag.reason, "available_ram_gib": diag.available_ram_gib,
                    "start_time": start_iso,
                },
            )

        prompt = prompt_override or f"Task {task_id}: {task.objective if task else ''}"

        # 2. Context budget: curated prompts only, never silently widened (#58 Phase 8).
        approx_tokens = len(prompt) // 4
        if approx_tokens > self.context_length:
            return AgentExecutionResult(
                agent_id=self.agent_id, role=role, command=command_repr,
                exit_code=-3, stdout="", stderr=(
                    f"Prompt (~{approx_tokens} tokens) exceeds the local context budget "
                    f"({self.context_length} tokens)."
                ),
                duration_seconds=0.0, success=False,
                error_message="LOCAL_CONTEXT_INSUFFICIENT",
                metadata={"provider": self.agent_id, "model": self.model, "task_id": task_id, "start_time": start_iso},
            )

        # 3. Single-flight concurrency: one local inference at a time, machine-wide.
        lock = LocalInferenceLock(self.repo_root, task_id, command=command_repr)
        try:
            lock.acquire()
        except LockError as exc:
            return AgentExecutionResult(
                agent_id=self.agent_id, role=role, command=command_repr,
                exit_code=-4, stdout="", stderr=str(exc),
                duration_seconds=0.0, success=False,
                error_message="LOCAL_PROVIDER_BUSY",
                metadata={"provider": self.agent_id, "model": self.model, "task_id": task_id, "start_time": start_iso},
            )

        ram_before = self._memory_reader()
        t0 = time.time()
        try:
            try:
                result = self._http_generate(
                    {
                        "model": self.model,
                        "prompt": prompt,
                        "stream": False,
                        "options": {"num_ctx": self.context_length},
                        "keep_alive": self.keep_alive,
                    },
                    timeout_seconds,
                )
            except Exception as exc:
                elapsed = round(time.time() - t0, 3)
                ram_after = self._memory_reader()
                return AgentExecutionResult(
                    agent_id=self.agent_id, role=role, command=command_repr,
                    exit_code=-1, stdout="", stderr=str(exc),
                    duration_seconds=elapsed, success=False,
                    error_message="LOCAL_PROVIDER_UNAVAILABLE",
                    metadata={
                        "provider": self.agent_id, "model": self.model, "task_id": task_id,
                        "start_time": start_iso, "finish_time": datetime.now(timezone.utc).isoformat(),
                        "ram_before_gib": ram_before, "ram_after_gib": ram_after,
                    },
                )

            elapsed = round(time.time() - t0, 3)
            ram_after = self._memory_reader()
            # Best-effort: Ollama unloads asynchronously after the response,
            # so this measurement may lag the actual unload (#59 Phase 17).
            # Recorded regardless of keep_alive value so the two are
            # directly comparable in evidence; only meaningful when
            # keep_alive == 0 requested an immediate unload.
            ram_after_unload = self._memory_reader() if self.keep_alive == 0 else None
            output_text = result.get("response", "") if isinstance(result, dict) else ""
            done = bool(result.get("done", True)) if isinstance(result, dict) else False
            success = done and bool(output_text.strip())

            return AgentExecutionResult(
                agent_id=self.agent_id, role=role, command=command_repr,
                exit_code=0 if success else 1,
                stdout=output_text,
                stderr="" if success else "Local model returned an empty or incomplete response.",
                duration_seconds=elapsed, success=success,
                error_message=None if success else "ENGINEERING_FAILURE",
                metadata={
                    "provider": self.agent_id, "model": self.model, "task_id": task_id,
                    "task_class": getattr(task, "task_class", None) if task else None,
                    "start_time": start_iso, "finish_time": datetime.now(timezone.utc).isoformat(),
                    "context_length": self.context_length,
                    "keep_alive": self.keep_alive,
                    "ram_before_gib": ram_before, "ram_after_gib": ram_after,
                    "ram_after_unload_gib": ram_after_unload,
                    "output_sha256": hashlib.sha256(output_text.encode("utf-8")).hexdigest() if output_text else None,
                },
            )
        finally:
            lock.release()


# Backward-compatible alias: earlier scaffolding referred to this class by this name.
LocalOllamaBackend = OllamaLocalBackend


class FakeAgentBackend(AgentBackend):
    """Deterministic programmable agent backend for automated tests and CI fixtures."""

    def __init__(
        self,
        agent_id: str = "fake_agent",
        default_exit_code: int = 0,
        default_stdout: str = "Fake implementation completed successfully. No issues found.",
        default_stderr: str = "",
        side_effect: Optional[Callable[[TaskSpec, Path, str], None]] = None,
        duration: float = 0.05,
        default_timed_out: bool = False,
        default_metadata: Optional[Dict[str, Any]] = None,
    ):
        self.agent_id = agent_id
        self.default_exit_code = default_exit_code
        self.default_stdout = default_stdout
        self.default_stderr = default_stderr
        self.side_effect = side_effect
        self.duration = duration
        self.default_timed_out = default_timed_out
        self.default_metadata = dict(default_metadata or {})
        self.executed_calls: List[Dict[str, Any]] = []

    def is_available(self) -> bool:
        return True

    def probe_readiness(self) -> BackendReadiness:
        return BackendReadiness(
            status=ReadinessStatus.READY,
            installed=True,
            reachable=True,
            authentication=AuthenticationStatus.UNKNOWN,
            evidence="deterministic_fake_backend",
        )

    def execute(
        self,
        task: TaskSpec,
        cwd: Union[str, Path],
        role: str = "implementation",
        prompt_override: Optional[str] = None,
        timeout_seconds: int = 300,
        env_vars: Optional[Dict[str, str]] = None,
        **kwargs,
    ) -> AgentExecutionResult:
        target_cwd = Path(cwd).resolve()
        prompt = prompt_override or f"Fake execute: {task.objective}"
        self.executed_calls.append({
            "task_id": task.task_id if task else "unknown",
            "role": role,
            "prompt": prompt,
            "cwd": str(target_cwd),
        })

        if self.side_effect:
            try:
                self.side_effect(task, target_cwd, prompt)
            except Exception as exc:
                return AgentExecutionResult(
                    agent_id=self.agent_id,
                    role=role,
                    command=f"fake_agent({self.agent_id})",
                    exit_code=1,
                    stdout="",
                    stderr=f"Side effect error: {exc}",
                    duration_seconds=self.duration,
                    success=False,
                    error_message=str(exc),
                )

        ok = (self.default_exit_code == 0)
        return AgentExecutionResult(
            agent_id=self.agent_id,
            role=role,
            command=f"fake_agent({self.agent_id})",
            exit_code=self.default_exit_code,
            stdout=self.default_stdout,
            stderr=self.default_stderr,
            duration_seconds=self.duration,
            success=ok,
            timed_out=self.default_timed_out,
            error_message=None if ok else f"Exit code {self.default_exit_code}",
            metadata=dict(self.default_metadata),
        )


class AgentBackendRegistry:
    """Registry providing backend instances by agent_id."""

    _instances: Dict[str, AgentBackend] = {
        "claude_code": ClaudeCodeBackend(operator_settings=FROM_OPERATOR_CONFIG),
        "codex": CodexBackend(),
        "gemini_cli": GeminiCLIBackend(),
        "agy": AgyBackend(),
        "opencode": OpenCodeBackend(operator_settings=FROM_OPERATOR_CONFIG),
        "cursor": CursorBackend(),
        "devin_cli": DevinCLIBackend(),
        "local_ollama": OllamaLocalBackend(),
    }

    _ALIASES: Dict[str, str] = {
        "claude": "claude_code",
        "devin": "devin_cli",
        "gemini": "gemini_cli",
        "ollama": "local_ollama",
        "ollama_local": "local_ollama",
    }

    @classmethod
    def normalize_agent_id(cls, agent_id: str) -> str:
        return cls._ALIASES.get(agent_id, agent_id)

    @classmethod
    def get_backend(cls, agent_id: str, custom_backend: Optional[AgentBackend] = None) -> AgentBackend:
        if custom_backend is not None:
            return custom_backend
        canonical_id = cls.normalize_agent_id(agent_id)
        if canonical_id in cls._instances:
            return cls._instances[canonical_id]
        return SubprocessAgentBackend(agent_id=agent_id, binary_name=agent_id)

    @classmethod
    def read_only_unenforced(cls) -> frozenset:
        """Registered agent ids whose CLI does not enforce read-only operation."""
        return frozenset(agent_id for agent_id, backend in cls._instances.items()
                         if not getattr(backend, "enforces_read_only", True))

    @classmethod
    def register_backend(cls, agent_id: str, backend: AgentBackend) -> None:
        canonical_id = cls.normalize_agent_id(agent_id)
        cls._instances[canonical_id] = backend
