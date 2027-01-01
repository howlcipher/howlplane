#!/usr/bin/env python3
"""Shared configurable AI resource pool, capacity, and selection authority."""

from collections import OrderedDict
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
from enum import Enum
from pathlib import Path
import hashlib
import os
import re
import time
from typing import Any, Callable, Dict, Iterable, List, Optional, Set, Tuple, Union

from howlplane.control_plane.agent_execution import (
    AgentBackend,
    AgentBackendRegistry,
    AgentExecutionResult,
    BUDGET_DERIVED_KEY,
    LAUNCH_OUTCOME_KEY,
    LAUNCH_OUTCOME_LAUNCHED,
    LAUNCH_OUTCOME_NOT_INSTALLED,
    LAUNCH_OUTCOME_SPAWN_FAILED,
    TIMEOUT_SOURCE_BUDGET,
    TIMEOUT_SOURCE_HARNESS,
    TIMEOUT_SOURCE_KEY,
    TERMINAL_PROVIDER_ERROR_KEY,
    TOOL_PERMISSION_DENIED,
    TOOL_PERMISSION_KEY,
    TRUSTED_SESSION_WINDOW_LIMIT_PATTERN,
    strip_ansi,
    claude_window_reset_at,
    WATCHDOG_TERMINATION_KEY,
    WATCHDOG_TERMINATION_STALL,
    PROVIDER_RETRY_AFTER_SECONDS_KEY,
    PROVIDER_FAILURE_CLASS_KEY,
    has_permitted_data_class,
)
from howlplane.control_plane.agent_registry import AgentProfile, AgentRegistry
from howlplane.control_plane.provider_execution_profile import is_mutating_role
from howlplane.control_plane.atomic_io import atomic_write_json, safe_load_json, state_file_lock
from howlplane.control_plane.resource_models import (
    AuthenticationStatus,
    BackendReadiness,
    CognitiveRecommendation,
    EconomicClass,
    ProviderFailureClass,
    ReadinessStatus,
    ResourceExclusion,
    ResourceIdentity,
    ResourceLocality,
    ResourceSelectionDecision,
    ResourceSelectionStatus,
)
from howlplane.control_plane.semantic.factory import build_semantic_recommender
from howlplane.control_plane.semantic.models import (
    INTEGRITY_FAILURES,
    RecommendationContext,
    SemanticMode,
    SemanticRecommendation,
    SemanticStatus,
)
from howlplane.control_plane.semantic.policy import apply_policy
from howlplane.control_plane.semantic.recommender import (
    DisabledSemanticRecommender,
    SemanticRecommender,
    candidate_ids,
)
from howlplane.control_plane.task_spec import DataClassSerializationMixin, TaskSpec
from howlplane.control_plane.workspace_trust import result_is_trust_refusal
from howlplane.control_plane.config_loader import (
    ProviderPolicySettings,
    ProviderResourceSettings,
    SemanticRecommendationSettings,
    provider_configuration_error,
)

PROVIDER_POOL_SCHEMA_VERSION = "howlplane.provider_pool/v2"
PROVIDER_CAPACITY_SCHEMA_VERSION = "howlplane.provider_capacity/v1"


def default_capacity_path() -> Path:
    """Where the operator's shared provider capacity state lives.

    ``HOWLPLANE_CAPACITY_PATH`` overrides it, the way ``HOWLPLANE_LOCAL_CONFIG``
    overrides the local config file; the test suite uses it to keep the
    operator's file out of reach. Otherwise ``~/.config/howlplane/provider_capacity.json``.
    """
    override = os.environ.get("HOWLPLANE_CAPACITY_PATH")
    if override:
        return Path(override).expanduser()
    return Path.home() / ".config" / "howlplane" / "provider_capacity.json"

LOCAL_PROVIDER_IDS = {"local_ollama", "ollama_local"}
LOCAL_INELIGIBLE_TASK_CLASSES = {"security_patch", "infrastructure"}
LOCAL_INELIGIBLE_SKILLS = {
    "cyber_security",
    "blue_team",
    "red_team",
    "bug_bounty_hunter",
    "database_management",
    "devops_sre",
    "network_engineering",
}
LOCAL_INELIGIBLE_REVIEWER_ROLES = {"security-reviewer"}

TASK_SUITABILITY_PREFERENCES: Dict[str, List[str]] = {
    # Cursor joined last among hosted agents so existing preferences are unchanged.
    "routine": ["agy", "codex", "devin_cli", "claude_code", "cursor", "local_ollama"],
    "code_heavy": ["codex", "agy", "devin_cli", "claude_code", "cursor", "local_ollama"],
    "large_autonomous": ["devin_cli", "codex", "agy", "claude_code", "cursor"],
    "architecture_security": ["claude_code", "codex", "agy", "devin_cli", "cursor"],
}

EXHAUSTION_PATTERNS: Dict[str, List[str]] = {
    "claude_code": [
        "usage limit reached",
        # Weekly and daily limits are matched as complete control lines by TRUSTED_SESSION_WINDOW_LIMIT_PATTERN;
        # as substrings they also matched prose that only quoted them.
        "you've hit your limit",
        "rate limit exceeded",
        "quota exceeded",
        "credit limit",
        "429 too many requests",
        "overloaded_error",
        "insufficient_quota",
    ],
    "codex": [
        "session limit reached",
        "rate_limit_exceeded",
        "insufficient_quota",
        "quota exceeded",
        "out of capacity",
        "usage limit",
    ],
    "agy": [
        "quota exhausted",
        "rate limit",
        "resource exhausted",
        "resource_exhausted",
        "token limit",
        "exceeded your current quota",
        "individual quota reached",
    ],
    "devin_cli": [
        "session limit",
        "quota unavailable",
        "rate limited",
        "credits exhausted",
        "insufficient funds",
        # Devin says "Your weekly usage quota has been exhausted", which none
        # of the shared markers match: they look for "quota exhausted" as an
        # adjacent pair. agy already carries both spellings of the structured
        # token; devin_cli did not (issues.md #15).
        "resource_exhausted",
        "resource exhausted",
        "usage quota has been exhausted",
        "weekly usage quota",
    ],
    "cursor": [
        "usage limit",
        "rate limit",
        "quota exceeded",
    ],
    "local_ollama": ["connection refused", "not running", "server unavailable"],
}

_TERMINAL_HARD_FAILURE_PATTERNS = (
    (
        ProviderFailureClass.AUTHENTICATION_REQUIRED,
        (
            re.compile(
                r"(?:error:\s*)?(?:authentication required|not authenticated|"
                r"login required|unauthorized|invalid api key)[.!]?",
                re.IGNORECASE,
            ),
            re.compile(
                r"(?:error:\s*)?(?:authentication|api key|credentials?) expired"
                r"(?:\.\s*(?:please\s+)?(?:log|sign) in again\.?)?",
                re.IGNORECASE,
            ),
            re.compile(
                r"(?:error:\s*)?failed to authenticate: OAuth session expired"
                r" and could not be refreshed[.!]?",
                re.IGNORECASE,
            ),
        ),
    ),
    (
        ProviderFailureClass.RATE_LIMITED,
        (
            re.compile(
                r"(?:error:\s*)?(?:429 too many requests|rate_limit_exceeded|"
                r"rate limit(?: exceeded)?|rate limited)[.!]?",
                re.IGNORECASE,
            ),
        ),
    ),
    (
        ProviderFailureClass.QUOTA_EXHAUSTED,
        (
            re.compile(
                r"(?:error:\s*)?(?:quota exhausted|quota exceeded|"
                r"insufficient_quota|credits exhausted|insufficient funds|"
                r"resource exhausted)[.!]?",
                re.IGNORECASE,
            ),
        ),
    ),
    (
        ProviderFailureClass.SESSION_LIMIT,
        (
            re.compile(
                r"(?:error:\s*)?you(?:\'|’)ve hit your (?:session |monthly )?limit"
                r"(?:\s*·\s*resets? .+)?[.!]?",
                re.IGNORECASE,
            ),
            TRUSTED_SESSION_WINDOW_LIMIT_PATTERN,
            # Codex: "ERROR: You've hit your usage limit. Upgrade to Pro (...) or try again
            # at 8:01 PM." The line carries a vendor upsell and reset time after the stop
            # sentence; read as auth because the transcript said "unauthorized" (DOG-039).
            re.compile(
                r"(?:error:\s*)?you(?:\'|’)ve hit your usage limit\..*",
                re.IGNORECASE,
            ),
            re.compile(
                r"(?:error:\s*)?(?:usage limit reached|session limit(?: reached)?|"
                r"individual quota reached|quota reached|out of capacity|"
                r"upgrade your subscription)[.!]?",
                re.IGNORECASE,
            ),
        ),
    ),
)


# Normalized error kinds a provider reports in a structured envelope beside its
# human-readable message. Devin emits
# `{"cognition.ai/errorKind": "resource_exhausted", ...}` on stderr; the key is
# vendor-prefixed, so the prefix is matched loosely and the *value* is what is
# mapped. This is structural evidence in the sense the classifier already
# documents -- a machine-emitted key/value pair, not transcript prose -- so it
# outranks the substring scan below (issues.md #15).
_ERROR_KIND_PATTERN = re.compile(
    r'"[A-Za-z0-9_.\-/]*error[_ ]?kind"\s*:\s*"([A-Za-z0-9_.\-]+)"',
    re.IGNORECASE,
)

_ERROR_KIND_CLASSES: Dict[str, ProviderFailureClass] = {
    "resource_exhausted": ProviderFailureClass.QUOTA_EXHAUSTED,
    "quota_exhausted": ProviderFailureClass.QUOTA_EXHAUSTED,
    "insufficient_quota": ProviderFailureClass.QUOTA_EXHAUSTED,
    "rate_limited": ProviderFailureClass.RATE_LIMITED,
    "rate_limit_exceeded": ProviderFailureClass.RATE_LIMITED,
    "too_many_requests": ProviderFailureClass.RATE_LIMITED,
    "session_limit": ProviderFailureClass.SESSION_LIMIT,
    "unauthenticated": ProviderFailureClass.AUTHENTICATION_REQUIRED,
    "permission_denied": ProviderFailureClass.AUTHENTICATION_REQUIRED,
    "unavailable": ProviderFailureClass.PROVIDER_UNAVAILABLE,
    "service_unavailable": ProviderFailureClass.PROVIDER_UNAVAILABLE,
}


def _classify_structured_error_envelope(
    result: AgentExecutionResult,
) -> Optional[ProviderFailureClass]:
    """Classifies a provider's machine-readable error envelope, if it emits one.

    Read only from the provider's own error channels -- structured metadata,
    `error_message`, and `stderr` -- never from `stdout`, which is an agent
    transcript and therefore arbitrary third-party content that could contain
    such a pair by coincidence or by injection.

    Returns None when no recognized envelope is present, so providers that emit
    none keep exactly their previous classification path.
    """
    metadata = result.metadata or {}
    sources = [metadata.get(TERMINAL_PROVIDER_ERROR_KEY), result.error_message, result.stderr]
    for text in sources:
        if not isinstance(text, str) or not text:
            continue
        match = _ERROR_KIND_PATTERN.search(text)
        if match:
            kind = match.group(1).strip().lower().replace("-", "_")
            mapped = _ERROR_KIND_CLASSES.get(kind)
            if mapped is not None:
                return mapped
    return None


def _last_nonempty_line(text: Optional[str]) -> Optional[str]:
    lines = [line.strip() for line in (text or "").splitlines() if line.strip()]
    return lines[-1] if lines else None


def _terminal_text_candidates(result: AgentExecutionResult) -> List[str]:
    """Returns bounded exact terminal texts, strongest source first."""
    candidates: List[str] = []
    structured = (result.metadata or {}).get(TERMINAL_PROVIDER_ERROR_KEY)
    if isinstance(structured, str) and structured.strip():
        candidates.append(structured.strip())
    for text in (result.error_message, result.stderr, result.stdout):
        terminal_line = _last_nonempty_line(text)
        if terminal_line and terminal_line not in candidates:
            candidates.append(terminal_line)
    return candidates


def claude_result_reset_at(result: AgentExecutionResult, finished_at: str) -> Optional[str]:
    """Read the same bounded terminal evidence used by failure classification."""
    if result.success:
        return None
    if (result.metadata or {}).get(TOOL_PERMISSION_KEY) == TOOL_PERMISSION_DENIED:
        structured = (result.metadata or {}).get(TERMINAL_PROVIDER_ERROR_KEY)
        candidates = [structured] if isinstance(structured, str) else []
        if result.exit_code != 0:
            candidates.extend(_last_nonempty_line(text) for text in (result.error_message, result.stderr))
    else:
        candidates = _terminal_text_candidates(result)
    for line in candidates:
        if line:
            normalized = " ".join(strip_ansi(line).split())
            if any(pattern.fullmatch(normalized) for _, patterns in _TERMINAL_HARD_FAILURE_PATTERNS
                   for pattern in patterns):
                return claude_window_reset_at(line, finished_at)
    return None


def _classify_structured_terminal_hard_failure(
    result: AgentExecutionResult,
) -> Optional[ProviderFailureClass]:
    """Classifies authenticated structured terminal error metadata or non-zero stderr.
    Never checks unstructured stdout.
    """
    envelope = _classify_structured_error_envelope(result)
    if envelope is not None:
        return envelope
    structured = (result.metadata or {}).get(TERMINAL_PROVIDER_ERROR_KEY)
    if isinstance(structured, str) and structured.strip():
        normalized = " ".join(strip_ansi(structured).split())
        for failure_class, patterns in _TERMINAL_HARD_FAILURE_PATTERNS:
            if any(pattern.fullmatch(normalized) for pattern in patterns):
                return failure_class
    if result.exit_code != 0:
        for text in (result.error_message, result.stderr):
            line = _last_nonempty_line(text)
            if line:
                normalized = " ".join(strip_ansi(line).split())
                for failure_class, patterns in _TERMINAL_HARD_FAILURE_PATTERNS:
                    if any(pattern.fullmatch(normalized) for pattern in patterns):
                        return failure_class
    return None


def _classify_terminal_hard_failure(
    result: AgentExecutionResult,
) -> Optional[ProviderFailureClass]:
    """Classifies only anchored provider stop signals, never transcript prose."""
    for text in _terminal_text_candidates(result):
        normalized = " ".join(strip_ansi(text).split())
        for failure_class, patterns in _TERMINAL_HARD_FAILURE_PATTERNS:
            if any(pattern.fullmatch(normalized) for pattern in patterns):
                return failure_class
    return None


def is_task_local_eligible(task: Optional[TaskSpec]) -> bool:
    """Returns whether existing low risk local participation policy permits a task."""
    if task is None or task.risk_level != "low":
        return False
    if task.task_class in LOCAL_INELIGIBLE_TASK_CLASSES:
        return False
    return not set(task.required_skills or []).intersection(LOCAL_INELIGIBLE_SKILLS)


class ProviderAvailabilityStatus(str, Enum):
    """Shared current capacity and availability states."""

    AVAILABLE = "AVAILABLE"
    DEGRADED = "DEGRADED"
    RATE_LIMITED = "RATE_LIMITED"
    SESSION_EXHAUSTED = "SESSION_EXHAUSTED"
    QUOTA_EXHAUSTED = "QUOTA_EXHAUSTED"
    AUTH_REQUIRED = "AUTH_REQUIRED"
    MISSING_EXECUTABLE = "MISSING_EXECUTABLE"
    UNREACHABLE = "UNREACHABLE"
    UNAVAILABLE = "UNAVAILABLE"
    DISABLED = "DISABLED"
    RESOURCE_CONSTRAINED = "RESOURCE_CONSTRAINED"
    UNKNOWN = "UNKNOWN"


class ProviderConfigurationError(ValueError):
    """Raised when operator resource configuration is invalid."""


@dataclass
class ProviderExhaustionEvent(DataClassSerializationMixin):
    """Observed availability failure retained for legacy and new consumers."""

    agent_id: str
    failure_type: str
    raw_error: str
    detected_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    task_id: Optional[str] = None


@dataclass
class ProviderStatus(DataClassSerializationMixin):
    """Durable state for one configured resource identity."""

    agent_id: str
    name: str
    provider_id: Optional[str] = None
    interface_id: Optional[str] = None
    resource_id: Optional[str] = None
    model_id: Optional[str] = None
    status: ProviderAvailabilityStatus = ProviderAvailabilityStatus.UNKNOWN
    readiness: ReadinessStatus = ReadinessStatus.NOT_PROBED
    authentication: AuthenticationStatus = AuthenticationStatus.UNKNOWN
    last_checked: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    observed_at: Optional[str] = None
    consecutive_failures: int = 0
    exhaustion_event: Optional[ProviderExhaustionEvent] = None
    success_count: int = 0
    metered_invocation_count: int = 0
    total_duration_seconds: float = 0.0
    unavailable_reason: Optional[str] = None
    normalized_failure_class: Optional[str] = None
    evidence: Optional[str] = None
    retry_after: Optional[str] = None
    cooldown_observed_at: Optional[str] = None
    reset_at: Optional[str] = None
    operator_reset_at: Optional[str] = None
    last_success_at: Optional[str] = None
    last_failure_at: Optional[str] = None
    unattended_mutation_capable: Optional[bool] = None
    capability_reason: Optional[str] = None
    role_exclusions: Dict[str, str] = field(default_factory=dict)
    role_exclusion_set_at: Dict[str, str] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "ProviderStatus":
        payload = dict(data)
        payload["status"] = ProviderAvailabilityStatus(
            payload.get("status", ProviderAvailabilityStatus.UNKNOWN)
        )
        payload["readiness"] = ReadinessStatus(
            payload.get("readiness", ReadinessStatus.NOT_PROBED)
        )
        payload["authentication"] = AuthenticationStatus(
            payload.get("authentication", AuthenticationStatus.UNKNOWN)
        )
        event = payload.get("exhaustion_event")
        if isinstance(event, dict):
            payload["exhaustion_event"] = ProviderExhaustionEvent.from_dict(event)
        exclusions = payload.get("role_exclusions")
        if not isinstance(exclusions, dict):
            payload["role_exclusions"] = {}
        timestamps = payload.get("role_exclusion_set_at")
        timestamps = dict(timestamps) if isinstance(timestamps, dict) else {}
        for role in payload.get("role_exclusions", {}):
            timestamps.setdefault(role, payload.get("last_failure_at") or "")
        payload["role_exclusion_set_at"] = timestamps
        valid = cls.__dataclass_fields__
        return cls(**{key: value for key, value in payload.items() if key in valid})


class ProviderCapacityStore:
    """Atomic shared capacity state used across commands and orchestration roles."""

    def __init__(self, path: Union[str, Path]):
        self.path = Path(path).expanduser().resolve()

    def load(self) -> Dict[str, ProviderStatus]:
        if not self.path.is_file():
            return {}
        payload = safe_load_json(self.path)
        if payload.get("schema") != PROVIDER_CAPACITY_SCHEMA_VERSION:
            raise ProviderConfigurationError("Unsupported provider capacity schema.")
        resources = payload.get("resources", {})
        if not isinstance(resources, dict):
            raise ProviderConfigurationError("Provider capacity resources must be a mapping.")
        return {
            resource_id: ProviderStatus.from_dict(status)
            for resource_id, status in resources.items()
            if isinstance(status, dict)
        }

    @staticmethod
    def merge_opencode_recovery(state: ProviderStatus, durable: ProviderStatus) -> None:
        """Retain a known reset window until a real post-deadline probe or explicit operator reset."""
        from howlplane.control_plane.agent_readiness import parse_time

        local_op_reset = parse_time(state.operator_reset_at)
        durable_op_reset = parse_time(durable.operator_reset_at)
        effective_op_reset = max((t for t in (local_op_reset, durable_op_reset) if t), default=None)
        if effective_op_reset:
            state.operator_reset_at = effective_op_reset.isoformat()

        def _valid_cooldown(s: ProviderStatus):
            dl = parse_time(s.retry_after)
            if not dl:
                return None, None
            obs = parse_time(s.cooldown_observed_at) or parse_time(s.last_failure_at)
            if effective_op_reset and (not obs or effective_op_reset >= obs):
                return None, obs
            return dl, obs

        local_dl, local_obs = _valid_cooldown(state)
        durable_dl, durable_obs = _valid_cooldown(durable)

        if state.retry_after and local_dl is None:
            state.retry_after = None
            state.cooldown_observed_at = None
            if durable_dl is None:
                if state.status != ProviderAvailabilityStatus.DISABLED:
                    state.status = durable.status
                    state.readiness = durable.readiness
                    state.authentication = durable.authentication
                    state.unavailable_reason = durable.unavailable_reason
                state.normalized_failure_class = durable.normalized_failure_class
                state.exhaustion_event = durable.exhaustion_event
            else:
                if state.status != ProviderAvailabilityStatus.DISABLED:
                    state.status = ProviderAvailabilityStatus.UNKNOWN
                    state.unavailable_reason = None
                state.normalized_failure_class = None
                state.exhaustion_event = None
            if durable_op_reset and (not local_op_reset or durable_op_reset >= local_op_reset):
                state.reset_at = durable.reset_at

        if durable_dl and (not local_dl or durable_dl > local_dl):
            reset = parse_time(state.reset_at)
            if not reset or reset < durable_dl:
                state.retry_after = durable.retry_after
                state.cooldown_observed_at = durable.cooldown_observed_at or durable.last_failure_at
                if state.status != ProviderAvailabilityStatus.DISABLED:
                    state.status = durable.status
                    state.unavailable_reason = durable.unavailable_reason
                state.normalized_failure_class = durable.normalized_failure_class
                state.exhaustion_event = durable.exhaustion_event
                state.last_failure_at = durable.last_failure_at
        elif local_dl and not durable_dl:
            durable_reset = parse_time(durable.reset_at)
            if durable_reset and durable_reset >= local_dl and (not local_obs or durable_reset >= local_obs):
                state.retry_after = None
                state.cooldown_observed_at = None
                if state.status != ProviderAvailabilityStatus.DISABLED:
                    state.status = durable.status
                    state.readiness = durable.readiness
                    state.authentication = durable.authentication
                    state.unavailable_reason = durable.unavailable_reason
                state.normalized_failure_class = durable.normalized_failure_class
                state.exhaustion_event = durable.exhaustion_event
                state.reset_at = durable.reset_at

    def save(self, states: Dict[str, ProviderStatus]) -> Path:
        with state_file_lock(self.path):
            durable = self.load()
            if "opencode" in states and "opencode" in durable:
                self.merge_opencode_recovery(states["opencode"], durable["opencode"])
            saved = dict(states)
            if "opencode" not in saved and "opencode" in durable and durable["opencode"].retry_after:
                saved["opencode"] = durable["opencode"]
            return atomic_write_json(
                self.path,
                {
                    "schema": PROVIDER_CAPACITY_SCHEMA_VERSION,
                    "resources": {
                        key: value.to_dict() for key, value in sorted(saved.items())
                    },
                }
            )


class ProviderPoolManager:
    """Single owner for resource readiness, capacity, and final selection."""

    def __init__(
        self,
        registry: Optional[AgentRegistry] = None,
        avoid_provider: Optional[str] = None,
        fallback_provider: Optional[str] = None,
        resources: Optional[Dict[str, ProviderResourceSettings]] = None,
        policy: Optional[ProviderPolicySettings] = None,
        operating_mode: str = "connected",
        backend_resolver: Optional[Callable[[str], AgentBackend]] = None,
        state_path: Optional[Union[str, Path]] = None,
        probe_on_start: bool = True,
        read_only: bool = False,
        semantic_recommender: Optional[SemanticRecommender] = None,
        semantic_settings: Optional[SemanticRecommendationSettings] = None,
        role_exclusion_cooldown_seconds: float = 24 * 60 * 60,
    ):
        if not 0 <= role_exclusion_cooldown_seconds < float("inf"):
            raise ValueError("Role exclusion cooldown must be finite and nonnegative.")
        self.role_exclusion_cooldown_seconds = role_exclusion_cooldown_seconds
        self.registry = registry or AgentRegistry()
        self.avoid_provider = avoid_provider
        self.fallback_provider = fallback_provider
        self.policy = policy or ProviderPolicySettings()
        self.operating_mode = operating_mode
        self._backend_resolver = backend_resolver or AgentBackendRegistry.get_backend
        self._legacy_mode = resources is None
        configured = resources if resources is not None else {
            profile.resource_id: ProviderResourceSettings(enabled=True)
            for profile in self.registry.list_resources()
            if not profile.requires_explicit_configuration
        }
        self.resources = self._normalize_resources(configured)
        self.read_only = read_only
        self.semantic_settings = semantic_settings or SemanticRecommendationSettings()
        self._semantic_recommender: SemanticRecommender = (
            semantic_recommender or DisabledSemanticRecommender()
        )
        self._semantic_cache: "OrderedDict[Tuple, SemanticRecommendation]" = OrderedDict()
        self._semantic_retry_after = 0.0
        self._store = ProviderCapacityStore(state_path) if state_path else None
        self._provider_states: Dict[str, ProviderStatus] = (
            self._store.load() if self._store else {}
        )
        self._validate_configuration()
        self._initialize_states(probe_on_start=probe_on_start)
        opencode = self._provider_states.get("opencode")
        if opencode and opencode.status != ProviderAvailabilityStatus.DISABLED:
            self._sync_opencode_smoke_recovery(opencode)

    @classmethod
    def from_settings(
        cls,
        settings: Any,
        *,
        registry: Optional[AgentRegistry] = None,
        state_path: Optional[Union[str, Path]] = None,
        read_only: bool = False,
        probe_on_start: bool = True,
    ) -> "ProviderPoolManager":
        """Builds the production pool with deterministic legacy migration."""
        actual_registry = registry or AgentRegistry()
        configured = dict(settings.providers)
        # Explicit-configuration resources (planning-only providers) do not
        # replace the legacy defaults: migrate unless a legacy-eligible
        # provider has been configured by the operator.
        explicit_only = {
            profile.resource_id
            for profile in actual_registry.list_resources()
            if profile.requires_explicit_configuration
        }
        legacy_configured = {
            AgentBackendRegistry.normalize_agent_id(key)
            for key in configured
        } - explicit_only
        if not legacy_configured:
            if settings.operating_mode == "local_only":
                defaults = {"local_ollama": ProviderResourceSettings(enabled=True)}
            else:
                defaults = {
                    profile.resource_id: ProviderResourceSettings(enabled=True)
                    for profile in actual_registry.list_resources()
                    if not profile.requires_explicit_configuration
                }
            configured = {**defaults, **configured}
        return cls(
            registry=actual_registry,
            resources=configured,
            policy=settings.provider_policy,
            operating_mode=settings.operating_mode,
            state_path=state_path,
            read_only=read_only,
            probe_on_start=probe_on_start,
            semantic_recommender=build_semantic_recommender(settings.semantic_recommendation),
            semantic_settings=settings.semantic_recommendation,
        )

    @classmethod
    def from_config(
        cls,
        *,
        read_only: bool = False,
        probe_on_start: bool = True,
    ) -> "ProviderPoolManager":
        """Builds a pool from canonical plus operator-local configuration."""
        from howlplane.control_plane.config_loader import default_loader

        return cls.from_settings(
            default_loader.settings,
            state_path=default_capacity_path(),
            read_only=read_only,
            probe_on_start=probe_on_start,
        )

    def _normalize(self, resource_id: str) -> str:
        return AgentBackendRegistry.normalize_agent_id(resource_id)

    def _normalize_resources(
        self,
        resources: Dict[str, ProviderResourceSettings],
    ) -> Dict[str, ProviderResourceSettings]:
        normalized: Dict[str, ProviderResourceSettings] = {}
        for supplied_id, resource_config in resources.items():
            resource_id = self._normalize(supplied_id)
            if resource_id in normalized:
                raise ProviderConfigurationError(
                    f"Duplicate resource definition after alias normalization: {resource_id}"
                )
            normalized[resource_id] = (
                resource_config
                if isinstance(resource_config, ProviderResourceSettings)
                else ProviderResourceSettings.model_validate(resource_config)
            )
        return normalized

    def _validate_configuration(self) -> None:
        if self.operating_mode not in ("local_only", "connected"):
            raise ProviderConfigurationError(
                f"Invalid operating mode: {self.operating_mode}"
            )
        known = {
            profile.resource_id or profile.agent_id
            for profile in self.registry.list_resources()
        }
        unknown = sorted(set(self.resources).difference(known))
        if unknown:
            raise ProviderConfigurationError(
                f"Unknown configured resource ID(s): {', '.join(unknown)}"
            )
        preferences = self.policy.preferred_external + self.policy.preferred_local
        unknown_preferences = sorted(
            {self._normalize(item) for item in preferences}.difference(known)
        )
        if unknown_preferences:
            raise ProviderConfigurationError(
                "Unknown preferred resource ID(s): " + ", ".join(unknown_preferences)
            )
        for resource_id, resource_config in self.resources.items():
            profile = self.registry.get_resource(resource_id)
            if profile is None:
                continue
            if (
                resource_config.interface_id
                and resource_config.interface_id != profile.interface_id
            ):
                raise ProviderConfigurationError(
                    f"Invalid interface reference for resource '{resource_id}'."
                )
            if resource_config.model_id:
                if profile.model_id and resource_config.model_id != profile.model_id:
                    if not profile.model_configurable:
                        raise ProviderConfigurationError(
                            f"Invalid model reference for resource '{resource_id}'."
                        )
                elif profile.model_id is None and not profile.model_configurable:
                    raise ProviderConfigurationError(
                        f"Model identity is not configurable for resource '{resource_id}'."
                    )

    def _new_status(self, profile: AgentProfile) -> ProviderStatus:
        identity = profile.resource_identity()
        return ProviderStatus(
            agent_id=profile.agent_id,
            name=profile.name,
            provider_id=identity.provider_id,
            interface_id=identity.interface_id,
            resource_id=identity.resource_id,
            model_id=identity.model_id,
        )

    def _resource_identity(self, profile: AgentProfile) -> ResourceIdentity:
        """Returns configured/observed identity without mutating the profile."""
        base = profile.resource_identity()
        state = self._provider_states.get(base.resource_id)
        return ResourceIdentity(
            provider_id=base.provider_id,
            interface_id=base.interface_id,
            resource_id=base.resource_id,
            model_id=state.model_id if state is not None else base.model_id,
        )

    @staticmethod
    def _configuration_exclusion(
        profile: AgentProfile,
        resource_config: ProviderResourceSettings,
    ) -> Optional[str]:
        """Return a launch block that applies even when readiness is not probed."""
        return provider_configuration_error(profile, resource_config)

    def _initialize_states(self, *, probe_on_start: bool) -> None:
        known_ids: Set[str] = set()
        for profile in self.registry.list_resources():
            resource_id = profile.resource_id or profile.agent_id
            known_ids.add(resource_id)
            state = self._provider_states.get(resource_id) or self._new_status(profile)
            self._provider_states[resource_id] = state
            resource_config = self.resources.get(resource_id)
            if resource_config is None:
                self._disable_without_probe(state, "NOT_CONFIGURED")
                continue
            if not resource_config.enabled:
                self._disable_without_probe(state, "OPERATOR_DISABLED")
                continue
            configuration_exclusion = self._configuration_exclusion(profile, resource_config)
            if configuration_exclusion:
                self._disable_without_probe(state, configuration_exclusion)
                continue
            if self._egress_forbidden(profile):
                self._disable_without_probe(state, "EGRESS_FORBIDDEN")
                continue
            if state.status == ProviderAvailabilityStatus.DISABLED:
                # DISABLED is only ever set by _disable_without_probe above, and
                # the persisted copy outlives the configuration that caused it.
                # A resource that is now configured, enabled and egress-allowed
                # must not stay parked by that stale record (a run started
                # without probing would otherwise wait for it forever).
                state.status = ProviderAvailabilityStatus.UNKNOWN
                state.readiness = ReadinessStatus.NOT_PROBED
                state.unavailable_reason = None
            if resource_config.model_id:
                state.model_id = resource_config.model_id
            if probe_on_start:
                self._apply_readiness(resource_id, profile, state)
        self._provider_states = {
            key: value for key, value in self._provider_states.items() if key in known_ids
        }
        self._persist()

    def _disable_without_probe(self, state: ProviderStatus, reason: str) -> None:
        state.status = ProviderAvailabilityStatus.DISABLED
        state.readiness = ReadinessStatus.NOT_PROBED
        state.unavailable_reason = reason
        state.observed_at = datetime.now(timezone.utc).isoformat()

    def _egress_forbidden(self, profile: AgentProfile) -> bool:
        return (
            self.operating_mode == "local_only"
            and profile.locality != ResourceLocality.LOCAL.value
        )

    def _apply_readiness(
        self,
        resource_id: str,
        profile: AgentProfile,
        state: ProviderStatus,
    ) -> BackendReadiness:
        backend = self._backend_resolver(resource_id)
        readiness = backend.probe_readiness()
        now = datetime.now(timezone.utc).isoformat()
        state.readiness = ReadinessStatus(readiness.status)
        state.authentication = AuthenticationStatus(readiness.authentication)
        state.unavailable_reason = readiness.reason
        state.evidence = readiness.evidence
        state.unattended_mutation_capable = readiness.unattended_mutation_capable
        state.capability_reason = readiness.capability_reason
        state.last_checked = now
        state.observed_at = now
        failure_states = {
            ReadinessStatus.MISSING_EXECUTABLE: ProviderAvailabilityStatus.MISSING_EXECUTABLE,
            ReadinessStatus.AUTH_REQUIRED: ProviderAvailabilityStatus.AUTH_REQUIRED,
            ReadinessStatus.UNREACHABLE: ProviderAvailabilityStatus.UNREACHABLE,
            ReadinessStatus.UNAVAILABLE: ProviderAvailabilityStatus.UNAVAILABLE,
        }
        if readiness.status in failure_states:
            state.status = failure_states[readiness.status]
        elif readiness.status == ReadinessStatus.READY:
            retained = {
                ProviderAvailabilityStatus.SESSION_EXHAUSTED,
                ProviderAvailabilityStatus.QUOTA_EXHAUSTED,
                ProviderAvailabilityStatus.RATE_LIMITED,
            }
            if state.status not in retained:
                if self._legacy_mode or profile.locality == ResourceLocality.LOCAL.value:
                    state.status = ProviderAvailabilityStatus.AVAILABLE
                else:
                    state.status = ProviderAvailabilityStatus.UNKNOWN
        return readiness

    def _recheck_missing_executable(
        self,
        resource_id: str,
        profile: AgentProfile,
        state: ProviderStatus,
    ) -> None:
        """Re-probes a resource whose saved state says its executable is missing.

        Two records say so, and neither expires. A probe sets readiness: pools
        built without probing on start (``howlplane route``, Factory runs) trusted
        it forever, and a probe from a process whose PATH lacked the CLIs, such as a
        test run, excluded every worker. A launch that found no binary sets the
        status and leaves readiness ``READY`` (issues.md #22), so the worker stayed
        excluded after it was reinstalled. The readiness probe is local (executable
        lookup, local runtime diagnostics) and never contacts a hosted provider.
        Callers apply egress policy first. Authentication and capacity records are
        left alone.
        """
        if (
            state.readiness != ReadinessStatus.MISSING_EXECUTABLE
            and state.status != ProviderAvailabilityStatus.MISSING_EXECUTABLE
        ):
            return
        self._apply_readiness(resource_id, profile, state)
        self._persist()

    def _persist(self) -> None:
        if self._store and not self.read_only:
            self._store.save(self._provider_states)

    def get_status(self, agent_id: str) -> ProviderAvailabilityStatus:
        resource_id = self._normalize(agent_id)
        state = self._provider_states.get(resource_id)
        return state.status if state else ProviderAvailabilityStatus.UNKNOWN

    def get_resource_status(self, resource_id: str) -> Optional[ProviderStatus]:
        return self._provider_states.get(self._normalize(resource_id))

    def set_status(
        self,
        agent_id: str,
        status: ProviderAvailabilityStatus,
        event: Optional[ProviderExhaustionEvent] = None,
    ) -> None:
        resource_id = self._normalize(agent_id)
        state = self._provider_states.get(resource_id)
        if state is None:
            profile = self.registry.get_resource(resource_id)
            state = self._new_status(profile) if profile else ProviderStatus(
                agent_id=resource_id,
                name=resource_id,
                resource_id=resource_id,
            )
            self._provider_states[resource_id] = state
        state.status = ProviderAvailabilityStatus(status)
        if state.status == ProviderAvailabilityStatus.AVAILABLE:
            state.readiness = ReadinessStatus.READY
            state.unavailable_reason = None
        state.last_checked = datetime.now(timezone.utc).isoformat()
        state.observed_at = state.last_checked
        if event:
            state.exhaustion_event = event
        self._persist()

    def get_all_statuses(self) -> Dict[str, str]:
        return {
            resource_id: state.status.value
            for resource_id, state in sorted(self._provider_states.items())
        }

    def routable_resource_ids(self) -> Set[str]:
        """Resources routing may choose at all: configured, enabled and allowed by the egress policy.

        These are what `_initialize_states` leaves out of `DISABLED`. Readiness,
        capacity and role still decide each selection.
        """
        return {
            resource_id for resource_id, state in self._provider_states.items()
            if state.status != ProviderAvailabilityStatus.DISABLED
        }

    def is_routable(self, agent_id: str) -> bool:
        """True when `agent_id`, under any of its aliases, names a routable resource."""
        return self._normalize(agent_id) in self.routable_resource_ids()

    def inventory(self) -> List[Dict[str, Any]]:
        """Returns registered, configured, readiness, and capacity distinctions."""
        rows = []
        for profile in self.registry.list_resources():
            resource_id = profile.resource_id or profile.agent_id
            resource_config = self.resources.get(resource_id)
            state = self._provider_states[resource_id]
            rows.append({
                "identity": self._resource_identity(profile).to_dict(),
                "name": profile.name,
                "registered": True,
                "configured": resource_config is not None,
                "enabled": bool(resource_config and resource_config.enabled),
                "locality": profile.locality,
                "economic_class": profile.economic_class,
                "readiness": state.readiness.value,
                "authentication": state.authentication.value,
                "unattended_mutation_capable": state.unattended_mutation_capable,
                "capability_reason": state.capability_reason,
                "capacity": state.status.value,
                "reason": state.unavailable_reason,
                "observed_at": state.observed_at,
                "last_success_at": state.last_success_at,
                "last_failure_at": state.last_failure_at,
                "metered_invocation_count": state.metered_invocation_count,
                "retry_after": state.retry_after,
                "reset_at": state.reset_at,
                "entitlement_observed_at": (
                    resource_config.entitlement_observed_at.isoformat()
                    if resource_config and resource_config.entitlement_observed_at
                    else None
                ),
                "entitlement_evidence": (
                    "operator_attested"
                    if resource_config and resource_config.included_entitlement_confirmed
                    else "unknown"
                ),
                "paid_overflow": (
                    "disabled"
                    if resource_config and resource_config.paid_overflow_disabled
                    else "unknown"
                ),
                "privacy_evidence": (
                    "operator_attested"
                    if resource_config and resource_config.privacy_confirmed
                    else "unknown"
                ),
                "privacy_observed_at": (
                    resource_config.privacy_observed_at.isoformat()
                    if resource_config and resource_config.privacy_observed_at
                    else None
                ),
                "data_region": resource_config.data_region if resource_config else "unknown",
            })
        return rows

    def _implementation_states(self) -> List[ProviderStatus]:
        """States of resources that can carry general work.

        Explicit-selection-only (planning) providers are never fallback or
        implementation capacity, so they cannot mask exhaustion.
        """
        planning_only = {
            profile.resource_id or profile.agent_id
            for profile in self.registry.list_resources()
            if profile.requires_explicit_resource_selection
        }
        return [
            state for resource_id, state in self._provider_states.items()
            if resource_id not in planning_only
        ]

    def has_available_providers(self) -> bool:
        usable = {
            ProviderAvailabilityStatus.AVAILABLE,
            ProviderAvailabilityStatus.DEGRADED,
            ProviderAvailabilityStatus.UNKNOWN,
        }
        return any(state.status in usable for state in self._implementation_states())

    def is_all_cloud_exhausted(self) -> bool:
        cloud = []
        for profile in self.registry.list_resources():
            if profile.locality == ResourceLocality.LOCAL.value:
                continue
            if profile.requires_explicit_resource_selection:
                continue
            state = self._provider_states.get(profile.resource_id or profile.agent_id)
            if state and state.status != ProviderAvailabilityStatus.DISABLED:
                cloud.append(state.status)
        unavailable = {
            ProviderAvailabilityStatus.SESSION_EXHAUSTED,
            ProviderAvailabilityStatus.QUOTA_EXHAUSTED,
            ProviderAvailabilityStatus.RATE_LIMITED,
            ProviderAvailabilityStatus.AUTH_REQUIRED,
            ProviderAvailabilityStatus.MISSING_EXECUTABLE,
            ProviderAvailabilityStatus.UNREACHABLE,
            ProviderAvailabilityStatus.UNAVAILABLE,
        }
        return not cloud or all(status in unavailable for status in cloud)

    def is_all_exhausted(self) -> bool:
        active = [
            state.status
            for state in self._implementation_states()
            if state.status != ProviderAvailabilityStatus.DISABLED
        ]
        exhausted = {
            ProviderAvailabilityStatus.SESSION_EXHAUSTED,
            ProviderAvailabilityStatus.QUOTA_EXHAUSTED,
            ProviderAvailabilityStatus.RATE_LIMITED,
        }
        return bool(active) and all(status in exhausted for status in active)

    def classify_failure(
        self,
        agent_id: str,
        result: AgentExecutionResult,
    ) -> ProviderFailureClass:
        """Retains the pool's instance classification contract."""
        return ProviderPoolManager.classify_result(self._normalize(agent_id), result)

    @staticmethod
    def classify_result(
        agent_id: str,
        result: AgentExecutionResult,
    ) -> ProviderFailureClass:
        """Normalizes availability separately from engineering results."""
        if result.success:
            return ProviderFailureClass.UNKNOWN
        resource_id = AgentBackendRegistry.normalize_agent_id(agent_id)
        combined = "\n".join(
            [result.error_message or "", result.stderr or "", result.stdout or ""]
        ).lower()
        # Structural execution evidence outranks transcript text. A long agent
        # transcript is arbitrary third-party content that routinely contains the
        # very phrases these markers look for, so where the harness observed the
        # process directly, that observation wins (SLOPFIX-03).
        metadata = result.metadata or {}
        if metadata.get(WATCHDOG_TERMINATION_KEY) == WATCHDOG_TERMINATION_STALL:
            return ProviderFailureClass.PROVIDER_STALLED
        launch_outcome = metadata.get(LAUNCH_OUTCOME_KEY)
        if launch_outcome in (LAUNCH_OUTCOME_NOT_INSTALLED, LAUNCH_OUTCOME_SPAWN_FAILED):
            return ProviderFailureClass.MISSING_EXECUTABLE
        # A harness-sourced or budget-derived timeout is this process stopping
        # the provider at our own budget (either directly via harness kill or
        # via a harness-derived print timeout). Nothing was observed about
        # reachability, so it is an execution budget result, not a transport
        # failure. Transcript-sourced timeouts without budget derivation still
        # fall through to the transport branch below, where a provider genuinely
        # reporting that it could not reach its service is classified as
        # TRANSPORT_UNAVAILABLE and benched (HOWLFRAM-SLOPFIX-05).
        # A vendor trust refusal opens the output before any work happens. It
        # outranks a deadline only when positively identified for this CLI: a
        # session that sat on its own trust prompt until our budget expired was
        # blocked by the folder, not slow (see workspace_trust).
        if result_is_trust_refusal(resource_id, result):
            return ProviderFailureClass.WORKSPACE_TRUST_REQUIRED
        if (
            metadata.get(TIMEOUT_SOURCE_KEY) in (TIMEOUT_SOURCE_HARNESS, TIMEOUT_SOURCE_BUDGET)
            or metadata.get(BUDGET_DERIVED_KEY) is True
        ):
            return ProviderFailureClass.EXECUTION_BUDGET_EXCEEDED
        if launch_outcome != LAUNCH_OUTCOME_LAUNCHED and result.exit_code == 127:
            return ProviderFailureClass.MISSING_EXECUTABLE
        normalized_failure = metadata.get(PROVIDER_FAILURE_CLASS_KEY)
        if normalized_failure:
            try:
                return ProviderFailureClass(normalized_failure)
            except ValueError:
                return ProviderFailureClass.UNKNOWN

        # A provider's exact terminal error is stronger than evidence collected
        # earlier in its session. In particular, a hard capacity stop must not
        # be hidden by an earlier denied tool. However, arbitrary trailing prose
        # in stdout must NEVER override a structured denial: only authenticated
        # structured metadata or explicit non-zero exit stderr can outrank it.
        if metadata.get(TOOL_PERMISSION_KEY) == TOOL_PERMISSION_DENIED:
            structured_terminal = _classify_structured_terminal_hard_failure(result)
            if structured_terminal is not None:
                return structured_terminal
            return ProviderFailureClass.EXECUTION_PERMISSION_REQUIRED

        # A machine-readable error envelope is the strongest signal a provider
        # can give about why it stopped, and it does not depend on where the
        # message happens to sit in the output. Devin's quota error is a
        # multi-line JSON blob whose last non-empty line is "}", so the
        # anchored line matching below cannot see it at all, whatever patterns
        # are added (issues.md #15).
        envelope_failure = _classify_structured_error_envelope(result)
        if envelope_failure is not None:
            return envelope_failure

        terminal_hard_failure = _classify_terminal_hard_failure(result)
        if terminal_hard_failure is not None:
            return terminal_hard_failure

        # A provider that demonstrably started cannot be a missing executable,
        # whatever its session log says about commands that were not found.
        # Backends that stamp no markers keep the older text-based behavior, with
        # one correction: a timeout verdict is the more specific signal and so
        # outranks the substring scan. Exit 127 remains a legacy launch verdict
        # only when no structural launched marker contradicts it.
        if launch_outcome != LAUNCH_OUTCOME_LAUNCHED and (
            not result.timed_out and any(marker in combined for marker in (
                "command not found", "binary not found", "not installed",
            ))
        ):
            return ProviderFailureClass.MISSING_EXECUTABLE
        if any(marker in combined for marker in (
            "requires approval", "require approval", "permission denied",
            "requires permission", "execution permission required", "execution_permission_required",
            "needs approval", "approve bash execution",
            # Trust prose that is not a positively identified refusal (above)
            # keeps its conservative, pre-existing permission classification.
            "workspace trust required", "trust the current workspace", "pass --trust",
            "untrusted workspace",
        )):
            return ProviderFailureClass.EXECUTION_PERMISSION_REQUIRED
        if any(marker in combined for marker in (
            # Not the bare word "unauthorized": rules text such as "prevent unauthorized
            # commands" is routinely in a transcript and turned a usage limit into an auth
            # failure (DOG-039). An anchored "Unauthorized" stop line is still caught above.
            "authentication required", "not authenticated", "login required",
            "401 unauthorized", "invalid api key",
        )):
            return ProviderFailureClass.AUTHENTICATION_REQUIRED
        if any(marker in combined for marker in (
            "429 too many requests", "rate_limit", "rate limit", "rate limited",
        )):
            return ProviderFailureClass.RATE_LIMITED
        if any(marker in combined for marker in (
            "quota exhausted", "quota exceeded", "insufficient_quota",
            "credits exhausted", "insufficient funds", "resource exhausted",
        )):
            return ProviderFailureClass.QUOTA_EXHAUSTED
        session_patterns = EXHAUSTION_PATTERNS.get(resource_id, []) + [
            "usage limit",
            "session limit",
            "individual quota reached",
            "quota reached",
            "upgrade your subscription",
            "out of capacity",
        ]
        if any(marker in combined for marker in session_patterns):
            return ProviderFailureClass.SESSION_LIMIT
        if any(marker in combined for marker in (
            "malformed", "invalid json", "invalid yaml", "parse error",
        )):
            return ProviderFailureClass.MALFORMED_OUTPUT
        if result.timed_out or any(marker in combined for marker in (
            "connection refused", "transport unavailable", "network unreachable",
            "timed out", "timeout waiting for response", "request timed out",
            "connection timed out", "gateway timeout", "read timeout",
            "operation timed out", "deadline exceeded", "timeout after",
        )):
            return ProviderFailureClass.TRANSPORT_UNAVAILABLE
        if any(marker in combined for marker in (
            "provider unavailable", "service unavailable", "overloaded_error", "outage",
        )):
            return ProviderFailureClass.PROVIDER_UNAVAILABLE
        return ProviderFailureClass.ENGINEERING_FAILURE

    def record_result(
        self,
        agent_id: str,
        result: AgentExecutionResult,
        task_id: Optional[str] = None,
        role: Optional[str] = None,
    ) -> ProviderFailureClass:
        """Updates shared state only when the observed result warrants it."""
        resource_id = self._normalize(agent_id)
        state = self._provider_states.get(resource_id)
        if state is None:
            raise KeyError(f"Unknown resource '{resource_id}'.")
        now = datetime.now(timezone.utc)
        profile = self.registry.get_resource(resource_id)
        if (
            profile is not None
            and profile.economic_class == EconomicClass.METERED_API.value
        ):
            state.metered_invocation_count += 1
            self._persist()
        if result.success:
            state.status = ProviderAvailabilityStatus.AVAILABLE
            state.normalized_failure_class = None
            state.unavailable_reason = None
            state.exhaustion_event = None
            state.success_count += 1
            state.total_duration_seconds += result.duration_seconds
            state.last_success_at = now.isoformat()
            state.last_checked = now.isoformat()
            state.observed_at = now.isoformat()
            state.retry_after = None
            state.cooldown_observed_at = None
            cleared_roles = {role} if role else set()
            if role and self._is_review_role(role):
                cleared_roles.add("review")
            for cleared_role in cleared_roles:
                state.role_exclusions.pop(cleared_role, None)
                state.role_exclusion_set_at.pop(cleared_role, None)
            self._persist()
            return ProviderFailureClass.UNKNOWN

        failure_class = self.classify_failure(resource_id, result)
        metadata = result.metadata or {}
        if failure_class is ProviderFailureClass.WORKSPACE_TRUST_REQUIRED:
            # One untrusted folder says nothing about the resource anywhere
            # else: availability, cooldowns, and role eligibility are unchanged.
            state.last_checked = now.isoformat()
            state.observed_at = now.isoformat()
            self._persist()
            return failure_class

        # No clock is backfilled here: a stored exclusion gets its clock when it
        # is loaded (ProviderStatus.from_dict), and one without a clock counts
        # as expired, so an unrelated failure can never revive it (issues.md #42).
        state.consecutive_failures += 1
        state.last_failure_at = now.isoformat()
        state.last_checked = now.isoformat()
        state.observed_at = now.isoformat()
        state.normalized_failure_class = failure_class.value
        state.unavailable_reason = failure_class.value

        if failure_class is ProviderFailureClass.EXECUTION_PERMISSION_REQUIRED:
            target_role = role or "unknown"
            state.role_exclusions[target_role] = failure_class.value
            state.role_exclusion_set_at[target_role] = now.isoformat()
            if target_role != "review" and self._is_review_role(target_role):
                state.role_exclusions["review"] = failure_class.value
                state.role_exclusion_set_at["review"] = now.isoformat()
            self._persist()
            return failure_class

        # EXECUTION_BUDGET_EXCEEDED previously stayed out of this map to avoid
        # penalizing a healthy resource for our own harness deadline. The live
        # incident showed repeatedly burning ~10-minute slots on the same provider
        # while another was available, so a bounded DEGRADED cooldown is recorded
        # instead. DEGRADED still leaves the provider eligible, just deprioritized,
        # and expires after the normal transient cooldown.
        availability_map = {
            ProviderFailureClass.EXECUTION_BUDGET_EXCEEDED: ProviderAvailabilityStatus.DEGRADED,
            ProviderFailureClass.QUOTA_EXHAUSTED: ProviderAvailabilityStatus.QUOTA_EXHAUSTED,
            ProviderFailureClass.SESSION_LIMIT: ProviderAvailabilityStatus.SESSION_EXHAUSTED,
            ProviderFailureClass.RATE_LIMITED: ProviderAvailabilityStatus.RATE_LIMITED,
            ProviderFailureClass.AUTHENTICATION_REQUIRED: ProviderAvailabilityStatus.AUTH_REQUIRED,
            ProviderFailureClass.PROVIDER_UNAVAILABLE: ProviderAvailabilityStatus.UNAVAILABLE,
            ProviderFailureClass.TRANSPORT_UNAVAILABLE: ProviderAvailabilityStatus.UNREACHABLE,
            ProviderFailureClass.MISSING_EXECUTABLE: ProviderAvailabilityStatus.MISSING_EXECUTABLE,
            ProviderFailureClass.PROVIDER_STALLED: ProviderAvailabilityStatus.UNAVAILABLE,
        }
        if failure_class in availability_map:
            state.status = availability_map[failure_class]
            # Every capacity condition expires. QUOTA_EXHAUSTED was absent from
            # this set, so a quota event had no `retry_after` at all and the
            # resource stayed unavailable until someone called reset_resource --
            # a single historical quota event permanently removing a provider
            # from the pool. It now expires on its own, longer clock: a quota is
            # billed over a day or a week, so re-probing it on the transient
            # cooldown would spend attempts proving what is already known
            # (issues.md #15).
            transient = {
                ProviderFailureClass.RATE_LIMITED,
                ProviderFailureClass.TRANSPORT_UNAVAILABLE,
                ProviderFailureClass.PROVIDER_UNAVAILABLE,
                ProviderFailureClass.PROVIDER_STALLED,
                ProviderFailureClass.EXECUTION_BUDGET_EXCEEDED,
            }
            cooldown = None
            if failure_class is ProviderFailureClass.SESSION_LIMIT:
                cooldown = getattr(
                    self.policy, "session_cooldown_seconds", None
                ) or 14400
            elif failure_class in transient:
                cooldown = self.policy.cooldown_seconds
            elif failure_class is ProviderFailureClass.QUOTA_EXHAUSTED:
                cooldown = getattr(
                    self.policy, "quota_cooldown_seconds", None
                ) or self.policy.cooldown_seconds
            explicit_retry_seconds = metadata.get(PROVIDER_RETRY_AFTER_SECONDS_KEY)
            if isinstance(explicit_retry_seconds, int) and explicit_retry_seconds >= 0:
                state.retry_after = (now + timedelta(seconds=explicit_retry_seconds)).isoformat()
                state.cooldown_observed_at = now.isoformat()
            elif cooldown:
                state.retry_after = (now + timedelta(seconds=cooldown)).isoformat()
                state.cooldown_observed_at = now.isoformat()
            state.exhaustion_event = ProviderExhaustionEvent(
                agent_id=resource_id,
                failure_type={
                    ProviderFailureClass.SESSION_LIMIT: "session_limit",
                    ProviderFailureClass.RATE_LIMITED: "rate_limit",
                    ProviderFailureClass.QUOTA_EXHAUSTED: "quota_exhausted",
                    ProviderFailureClass.AUTHENTICATION_REQUIRED: "authentication_required",
                    ProviderFailureClass.PROVIDER_STALLED: "stalled",
                }.get(failure_class, "unavailable"),
                raw_error=(result.stderr or result.error_message or failure_class.value).strip(),
                task_id=task_id,
            )
            self._persist()
        return failure_class

    def detect_exhaustion(
        self,
        agent_id: str,
        result: AgentExecutionResult,
        task_id: Optional[str] = None,
        role: Optional[str] = None,
    ) -> Optional[ProviderExhaustionEvent]:
        """Compatibility wrapper returning events only for availability failures."""
        resource_id = self._normalize(agent_id)
        if resource_id in LOCAL_PROVIDER_IDS:
            reason = (result.error_message or "").upper()
            if reason == "RESOURCE_CONSTRAINED":
                event = ProviderExhaustionEvent(
                    agent_id=resource_id,
                    failure_type="unavailable",
                    raw_error=result.stderr or reason,
                    task_id=task_id,
                )
                self.set_status(
                    resource_id,
                    ProviderAvailabilityStatus.RESOURCE_CONSTRAINED,
                    event,
                )
                return event
        failure_class = self.record_result(agent_id, result, task_id=task_id, role=role)
        availability_classes = {
            ProviderFailureClass.QUOTA_EXHAUSTED,
            ProviderFailureClass.SESSION_LIMIT,
            ProviderFailureClass.RATE_LIMITED,
            ProviderFailureClass.AUTHENTICATION_REQUIRED,
            ProviderFailureClass.PROVIDER_UNAVAILABLE,
            ProviderFailureClass.TRANSPORT_UNAVAILABLE,
            ProviderFailureClass.MISSING_EXECUTABLE,
        }
        if failure_class not in availability_classes:
            return None
        return self._provider_states[self._normalize(agent_id)].exhaustion_event

    def reset_resource(
        self,
        resource_id: str,
        *,
        reprobe: bool = True,
        operator_reset: bool = True,
    ) -> ProviderStatus:
        """Clears only current availability state for one configured resource."""
        normalized = self._normalize(resource_id)
        profile = self.registry.get_resource(normalized)
        config = self.resources.get(normalized)
        if profile is None or config is None:
            raise ProviderConfigurationError(f"Resource '{resource_id}' is not configured.")
        if not config.enabled:
            raise ProviderConfigurationError(f"Resource '{resource_id}' is operator disabled.")
        state = self._provider_states[normalized]
        blocked = self._configuration_exclusion(profile, config)
        if blocked:
            # Missing or stale attestations are not transient exhaustion.
            self._disable_without_probe(state, blocked)
            self._persist()
            return state
        now_iso = datetime.now(timezone.utc).isoformat()
        state.status = ProviderAvailabilityStatus.UNKNOWN
        state.normalized_failure_class = None
        state.exhaustion_event = None
        state.retry_after = None
        state.cooldown_observed_at = None
        state.reset_at = now_iso
        if operator_reset:
            state.operator_reset_at = now_iso
            if normalized == "opencode" and not self.read_only and self._store is not None:
                from howlplane.control_plane.agent_readiness import record_opencode_operator_reset

                record_opencode_operator_reset(now_iso)
        state.unavailable_reason = None
        state.role_exclusions.clear()
        state.role_exclusion_set_at.clear()
        if reprobe and not self._egress_forbidden(profile):
            self._apply_readiness(normalized, profile, state)
        self._persist()
        return state

    def reset_transient_exhaustion(self) -> None:
        """Re-probe on campaign resume without erasing an active cooldown."""
        for resource_id, resource_config in self.resources.items():
            if resource_config.enabled:
                profile = self.registry.get_resource(resource_id)
                state = self._provider_states[resource_id]
                if resource_id == "opencode":
                    self._sync_opencode_smoke_recovery(state)
                if state.retry_after and not self._capacity_retry_due(state):
                    continue
                if profile and not self._egress_forbidden(profile):
                    self.reset_resource(resource_id, reprobe=True, operator_reset=False)

    def _task_forbids_egress(self, task: TaskSpec) -> bool:
        if task.metadata.get("allow_egress") is False:
            return True
        combined = " ".join(task.constraints).lower()
        return "no egress" in combined or "zero external" in combined

    def _required_capabilities(self, task: TaskSpec, role: str) -> List[str]:
        required = set(task.metadata.get("required_resource_capabilities", []))
        if role in ("implementation", "remediation"):
            required.update({"file_editing", "repository_access"})
        elif self._is_review_role(role):
            required.add("code_review")
        else:
            required.add("code_generation")
        if "terminal_execution" in task.allowed_tools:
            required.add("command_execution")
        return sorted(required)

    def _enforces_read_only(self, resource_id: str) -> bool:
        """Whether the resource's CLI enforces the read-only mode non-mutating roles use."""
        try:
            backend = self._backend_resolver(resource_id)
        except Exception:
            # No backend can be resolved, so nothing can be launched either.
            return True
        return bool(getattr(backend, "enforces_read_only", True))

    @staticmethod
    def _is_review_role(role: str) -> bool:
        return (
            role == "review"
            or role.endswith("-reviewer")
            or role == "test-falsifier"
        )

    @staticmethod
    def _has_capability(profile: AgentProfile, capability: str) -> bool:
        facts = {
            "repository_access": profile.supports_repository_access,
            "command_execution": profile.supports_command_execution,
            "structured_output": profile.supports_structured_output,
            "tool_calling": profile.supports_tool_calling,
        }
        return facts.get(capability, capability in profile.capabilities)

    @staticmethod
    def _capacity_exclusion(status: ProviderAvailabilityStatus) -> Optional[str]:
        blocked = {
            ProviderAvailabilityStatus.RATE_LIMITED,
            ProviderAvailabilityStatus.SESSION_EXHAUSTED,
            ProviderAvailabilityStatus.QUOTA_EXHAUSTED,
            ProviderAvailabilityStatus.AUTH_REQUIRED,
            ProviderAvailabilityStatus.MISSING_EXECUTABLE,
            ProviderAvailabilityStatus.UNREACHABLE,
            ProviderAvailabilityStatus.UNAVAILABLE,
            ProviderAvailabilityStatus.RESOURCE_CONSTRAINED,
        }
        return status.value if status in blocked else None

    def _role_exclusion_active(self, state: ProviderStatus, role: str) -> bool:
        """Offer expired roles again without changing permission or failure facts."""
        if role not in state.role_exclusions:
            return False
        set_at = state.role_exclusion_set_at.get(role)
        if not set_at:
            return False
        try:
            observed = datetime.fromisoformat(set_at)
            if observed.tzinfo is None:
                observed = observed.replace(tzinfo=timezone.utc)
        except (TypeError, ValueError):
            return False
        age = (datetime.now(timezone.utc) - observed).total_seconds()
        return 0 <= age < self.role_exclusion_cooldown_seconds

    def check_capacity_exclusion(
        self,
        resource_id: str,
        role: Optional[str] = None,
    ) -> Optional[str]:
        """Returns the capacity block or role exclusion reason for a resource, if any."""
        normalized = self._normalize(resource_id)
        state = self._provider_states.get(normalized)
        if state is None:
            return "UNKNOWN_RESOURCE"
        general = self._capacity_exclusion(state.status)
        if general:
            return general
        if state.retry_after and (not self._capacity_retry_due(state) or (normalized == "opencode" and self.read_only)):
            # A metadata probe may have replaced the availability label without
            # proving that the recorded subscription window has reset.
            retained = {
                "SESSION_LIMIT": "SESSION_EXHAUSTED",
                "QUOTA_EXHAUSTED": "QUOTA_EXHAUSTED",
                "RATE_LIMITED": "RATE_LIMITED",
                "PROVIDER_UNAVAILABLE": "UNAVAILABLE",
                "TRANSPORT_UNAVAILABLE": "UNREACHABLE",
                "PROVIDER_STALLED": "UNAVAILABLE",
            }.get(state.normalized_failure_class)
            if retained:
                return retained
        if role:
            if self._role_exclusion_active(state, role):
                return f"ROLE_EXCLUDED:{state.role_exclusions[role]}"
            if (
                role != "review"
                and self._is_review_role(role)
                and self._role_exclusion_active(state, "review")
            ):
                return f"ROLE_EXCLUDED:{state.role_exclusions['review']}"
        return None

    @staticmethod
    def _capacity_retry_due(state: ProviderStatus) -> bool:
        if not state.retry_after:
            return False
        try:
            due = datetime.fromisoformat(state.retry_after)
        except (TypeError, ValueError):
            return False
        return due.tzinfo is not None and datetime.now(timezone.utc) >= due

    def _sync_opencode_smoke_recovery(self, state: ProviderStatus) -> None:
        """Import typed smoke and independent execution recovery evidence."""
        if self._store:
            durable = self._store.load().get("opencode")
            if durable:
                self._store.merge_opencode_recovery(state, durable)
        from howlplane.control_plane.agent_readiness import load_cache, opencode_smoke_recovery, parse_time

        evidence = opencode_smoke_recovery(load_cache().get("opencode", {}))
        if evidence is None:
            return
        expires = parse_time(evidence["expires_at"])
        observed = parse_time(evidence.get("observed_at"))
        op_reset = parse_time(state.operator_reset_at)
        if op_reset and (not observed or op_reset >= observed):
            return
        last_reset = parse_time(state.reset_at)
        if last_reset and last_reset >= expires:
            return
        if state.retry_after:
            existing = parse_time(state.retry_after)
            if existing is None or existing >= expires:
                return
        state.retry_after = evidence["expires_at"]
        state.cooldown_observed_at = evidence["observed_at"]
        state.status = ProviderAvailabilityStatus(evidence["state"])
        state.normalized_failure_class = evidence["reason"]
        state.unavailable_reason = evidence["reason"]
        state.last_failure_at = evidence["observed_at"]
        self._persist()

    def _recover_capacity_if_due(
        self,
        resource_id: str,
        profile: AgentProfile,
        state: ProviderStatus,
    ) -> None:
        """Performs at most one safe re-probe after an observed cooldown."""
        if not self._capacity_retry_due(state):
            return
        if self.read_only:
            if resource_id == "opencode":
                return
            state.retry_after = None
            state.cooldown_observed_at = None
            state.exhaustion_event = None
            state.normalized_failure_class = None
            state.status = ProviderAvailabilityStatus.UNKNOWN
            state.readiness = ReadinessStatus.NOT_PROBED
            return
        state.retry_after = None
        state.cooldown_observed_at = None
        state.exhaustion_event = None
        state.normalized_failure_class = None
        state.status = ProviderAvailabilityStatus.UNKNOWN
        self._apply_readiness(resource_id, profile, state)
        state.reset_at = datetime.now(timezone.utc).isoformat()
        self._persist()

    def _recommend(
        self,
        task: TaskSpec,
        role: str,
        candidates: List[AgentProfile],
    ) -> CognitiveRecommendation:
        from howlplane.control_plane.router import TaskRouter

        preferences = [
            self._normalize(item)
            for item in self.policy.preferred_external + self.policy.preferred_local
        ]
        return TaskRouter(self.registry).recommend_resource(
            task,
            candidates,
            role=role,
            operator_preferences=preferences,
        )

    def configure_semantic(
        self,
        settings: SemanticRecommendationSettings,
        recommender: Optional[SemanticRecommender] = None,
    ) -> None:
        """Replaces semantic policy, for example from a CLI override."""
        self.semantic_settings = settings
        self._semantic_recommender = recommender or build_semantic_recommender(settings)
        self._semantic_cache.clear()
        self._semantic_retry_after = 0.0

    def _semantic_assess(
        self,
        task: TaskSpec,
        role: str,
        candidates: List[AgentProfile],
        *,
        explicit_override: bool,
        task_forbids_egress: bool,
        deterministic: CognitiveRecommendation,
    ) -> Optional[SemanticRecommendation]:
        """Asks System 1 about already-eligible candidates and applies Plane policy.

        Returns None when the feature is off so that evidence for existing
        installations is unchanged. The candidates are exactly the survivors of
        hard filtering; this method cannot add or remove one.
        """
        settings = self.semantic_settings
        mode = settings.mode
        if mode == SemanticMode.OFF.value:
            return None
        ids = candidate_ids(candidates)

        def skipped(reason: str) -> SemanticRecommendation:
            return SemanticRecommendation(
                status=SemanticStatus.NOT_APPLICABLE,
                mode=mode,
                reason=reason,
                candidate_ids=ids,
                deterministic_recommendation=deterministic.resource_id,
            )

        if role not in settings.decision_roles:
            return skipped("role is not a configured semantic decision role")
        if explicit_override:
            return skipped("an explicit resource override is authoritative")
        if len(ids) < 2:
            return skipped("fewer than two eligible candidates")
        if task_forbids_egress:
            return skipped("task forbids egress")
        if self.operating_mode == "local_only" and not settings.allow_in_local_only:
            return skipped("operating mode is local_only")

        digest = hashlib.sha256(
            f"{task.objective}|{task.task_class}|{task.risk_level}".encode("utf-8")
        ).hexdigest()
        key = (task.task_id, role, mode, tuple(ids), digest)
        cached = self._semantic_cache.get(key)
        if cached is not None:
            self._semantic_cache.move_to_end(key)
            return cached
        if time.monotonic() < self._semantic_retry_after:
            return SemanticRecommendation(
                status=SemanticStatus.UNAVAILABLE,
                mode=mode,
                reason="recent failure; HowlInstinct not retried yet",
                candidate_ids=ids,
                deterministic_recommendation=deterministic.resource_id,
            )

        raw = self._semantic_recommender.recommend(
            task=task,
            candidates=sorted(candidates, key=lambda p: p.resource_id or p.agent_id),
            role=role,
            context=RecommendationContext(
                capacity=self.get_all_statuses(),
                timeout_seconds=settings.timeout_seconds,
            ),
        )
        # Defence in depth: a judge may never name a resource Plane did not offer.
        if raw.selected_resource_id is not None and raw.selected_resource_id not in ids:
            raw = SemanticRecommendation(
                status=SemanticStatus.UNKNOWN_RESOURCE,
                mode=mode,
                attempted=True,
                reason="the judgment named a resource Plane did not offer",
                candidate_ids=ids,
            )
        result = apply_policy(
            replace(raw, mode=mode, candidate_ids=ids),
            minimum_instinct_margin=settings.minimum_instinct_margin,
        )
        result = replace(
            result,
            deterministic_recommendation=deterministic.resource_id,
            applied=(
                mode == SemanticMode.ACTIVE.value
                and result.status is SemanticStatus.ACCEPTED
            ),
        )
        if result.status in (SemanticStatus.ACCEPTED, SemanticStatus.LOW_CONFIDENCE):
            self._semantic_cache[key] = result
            while len(self._semantic_cache) > 256:
                self._semantic_cache.popitem(last=False)
        elif result.status in (SemanticStatus.UNAVAILABLE, SemanticStatus.TIMEOUT):
            self._semantic_retry_after = time.monotonic() + 30.0
        return result

    def _ranking_key(
        self,
        profile: AgentProfile,
        recommendation: CognitiveRecommendation,
        avoid_resource_id: Optional[str],
    ) -> Tuple[int, int, int, int, str]:
        economic = EconomicClass(profile.economic_class or EconomicClass.UNKNOWN)
        if self.policy.subscription_first:
            economic_rank = {
                EconomicClass.SUBSCRIPTION: 0,
                EconomicClass.LOCAL: 1,
                EconomicClass.UNKNOWN: 2,
                EconomicClass.METERED_API: 3,
            }[economic]
        elif self.policy.external_before_local:
            economic_rank = 1 if economic == EconomicClass.LOCAL else 0
        else:
            economic_rank = 0
        state = self._provider_states[profile.resource_id or profile.agent_id]
        capacity_rank = {
            ProviderAvailabilityStatus.AVAILABLE: 0,
            ProviderAvailabilityStatus.DEGRADED: 1,
            ProviderAvailabilityStatus.UNKNOWN: 2,
        }.get(state.status, 3)
        cognitive_rank = 0 if profile.resource_id == recommendation.resource_id else 1
        avoid_rank = 1 if profile.resource_id == avoid_resource_id else 0
        return (
            economic_rank,
            capacity_rank if self.policy.prefer_existing_capacity else 0,
            cognitive_rank,
            avoid_rank,
            profile.resource_id or profile.agent_id,
        )

    def select_resource(
        self,
        task: TaskSpec,
        *,
        role: str,
        explicit_resource_id: Optional[str] = None,
        avoid_resource_id: Optional[str] = None,
        exclude_resource_ids: Optional[Iterable[str]] = None,
    ) -> ResourceSelectionDecision:
        """Applies hard filtering, economics, recommendation, and stable tie break.

        ``avoid_resource_id`` is a soft preference that only demotes a resource in
        the ranking. ``exclude_resource_ids`` is a hard prohibition, used by
        bounded failover so a resource whose cooldown elapsed mid-attempt cannot
        be re-offered and dead-end the loop.
        """
        required = self._required_capabilities(task, role)
        excluded_ids = {
            self._normalize(item) for item in (exclude_resource_ids or []) if item
        }
        registered = [
            self._resource_identity(profile) for profile in self.registry.list_resources()
        ]
        exclusions: List[ResourceExclusion] = []
        candidates: List[AgentProfile] = []
        task_forbids_egress = self._task_forbids_egress(task)
        supplied_explicit = explicit_resource_id or task.preferred_agent
        explicit_id = self._normalize(supplied_explicit) if supplied_explicit else None

        def exclude(profile: AgentProfile, reason: str, stage: str, detail=None):
            exclusions.append(ResourceExclusion(
                resource_id=profile.resource_id or profile.agent_id,
                reason=reason,
                stage=stage,
                detail=detail,
            ))

        for profile in self.registry.list_resources():
            resource_id = profile.resource_id or profile.agent_id
            resource_config = self.resources.get(resource_id)
            state = self._provider_states[resource_id]
            if resource_config is None:
                exclude(profile, "NOT_CONFIGURED", "operator_permission")
                continue
            if not resource_config.enabled:
                exclude(profile, "OPERATOR_DISABLED", "operator_permission")
                continue
            configuration_exclusion = self._configuration_exclusion(profile, resource_config)
            if configuration_exclusion:
                exclude(profile, configuration_exclusion, "operator_permission")
                continue
            if self._egress_forbidden(profile):
                exclude(profile, "EGRESS_FORBIDDEN", "egress_policy")
                continue
            if task_forbids_egress and profile.locality != ResourceLocality.LOCAL.value:
                exclude(profile, "TASK_EGRESS_FORBIDDEN", "egress_policy")
                continue
            if resource_id == "opencode":
                self._sync_opencode_smoke_recovery(state)
            self._recover_capacity_if_due(resource_id, profile, state)
            self._recheck_missing_executable(resource_id, profile, state)
            if state.readiness in {
                ReadinessStatus.MISSING_EXECUTABLE,
                ReadinessStatus.AUTH_REQUIRED,
                ReadinessStatus.UNREACHABLE,
                ReadinessStatus.UNAVAILABLE,
            }:
                exclude(profile, state.readiness.value, "runtime_readiness")
                continue
            if role not in profile.roles and not (
                self._is_review_role(role) and "review" in profile.roles
            ):
                exclude(profile, "ROLE_NOT_SUPPORTED", "capability")
                continue
            if profile.requires_explicit_resource_selection and explicit_id != resource_id:
                exclude(profile, "EXPLICIT_SELECTION_REQUIRED", "operator_permission")
                continue
            if profile.requires_explicit_data_policy and not has_permitted_data_class(
                getattr(task, "metadata", None)
            ):
                exclude(profile, "PRIVACY_UNVERIFIED", "egress_policy")
                continue
            missing = [cap for cap in required if not self._has_capability(profile, cap)]
            if missing:
                exclude(
                    profile,
                    "MISSING_REQUIRED_CAPABILITY",
                    "capability",
                    ",".join(missing),
                )
                continue
            if not is_mutating_role(role) and not self._enforces_read_only(resource_id):
                # A role that may not change the repository runs only on a CLI
                # that enforces read-only operation (issues.md #27, DOG-037).
                exclude(profile, "READ_ONLY_NOT_ENFORCED", "authority")
                continue
            if role in LOCAL_INELIGIBLE_REVIEWER_ROLES and profile.locality == ResourceLocality.LOCAL.value:
                exclude(profile, "LOCAL_REVIEW_AUTHORITY_FORBIDDEN", "authority")
                continue
            capacity_reason = self.check_capacity_exclusion(resource_id, role)
            if capacity_reason:
                exclude(profile, capacity_reason, "capacity")
                continue
            if resource_id in excluded_ids:
                exclude(profile, "ALREADY_ATTEMPTED", "failover_policy")
                continue
            trust_block = self._workspace_trust_block(resource_id, task)
            if trust_block:
                # Scoped to this task's workspace: the resource stays eligible elsewhere.
                exclude(profile, "WORKSPACE_TRUST_REQUIRED", "workspace_trust", trust_block)
                continue
            economics = EconomicClass(profile.economic_class or EconomicClass.UNKNOWN)
            if economics == EconomicClass.METERED_API and not self.policy.allow_paid_api:
                exclude(profile, "PAID_API_FORBIDDEN", "economic_policy")
                continue
            if (
                economics == EconomicClass.METERED_API
                and self.policy.max_metered_invocations is not None
                and state.metered_invocation_count
                >= self.policy.max_metered_invocations
            ):
                exclude(profile, "METERED_BUDGET_EXHAUSTED", "economic_policy")
                continue
            candidates.append(profile)

        recommendation = self._recommend(task, role, candidates)
        semantic = self._semantic_assess(
            task,
            role,
            candidates,
            explicit_override=explicit_id is not None,
            task_forbids_egress=task_forbids_egress,
            deterministic=recommendation,
        )
        rank_recommendation = recommendation
        semantic_blocked = False
        if semantic is not None:
            if semantic.applied and semantic.selected_resource_id:
                rank_recommendation = CognitiveRecommendation(
                    resource_id=semantic.selected_resource_id,
                    reason=f"HowlInstinct judgment accepted by Plane policy: {semantic.reason}",
                    strategy_id="howlinstinct_semantic/v1",
                )
            if self.semantic_settings.strict and semantic.status in INTEGRITY_FAILURES:
                semantic_blocked = True
        avoid_id = self._normalize(avoid_resource_id) if avoid_resource_id else None
        candidates.sort(
            key=lambda profile: self._ranking_key(profile, rank_recommendation, avoid_id)
        )
        if semantic_blocked:
            candidates = []
        selected: Optional[AgentProfile] = None
        if explicit_id:
            selected = next(
                (profile for profile in candidates if profile.resource_id == explicit_id),
                None,
            )
            if selected is None:
                # The request pins one resource, so the others are not offered. Say so:
                # dropping them silently printed "eligible: none" next to two healthy
                # workers, and hid that `--agent` also pins failover.
                for profile in candidates:
                    exclude(profile, "EXPLICIT_AGENT_REQUESTED", "operator_override", explicit_id)
                candidates = []
        elif candidates:
            selected = candidates[0]

        status = (
            ResourceSelectionStatus.SELECTED
            if selected is not None
            else ResourceSelectionStatus.BLOCKED
        )
        identities = [self._resource_identity(profile) for profile in candidates]
        selected_identity = self._resource_identity(selected) if selected else None
        if selected_identity is not None:
            identities = [selected_identity] + [
                identity for identity in identities
                if identity.resource_id != selected_identity.resource_id
            ]
        if semantic is not None:
            semantic = replace(
                semantic,
                final_selection=selected_identity.resource_id if selected_identity else None,
                # Disagreement is semantic vs deterministic, so active mode
                # (where the final pick follows System 1) does not hide it.
                disagreement=(
                    None
                    if semantic.selected_resource_id is None or recommendation.resource_id is None
                    else semantic.selected_resource_id != recommendation.resource_id
                ),
            )
        blocked_reason = None
        if selected is None:
            blocked_reason = (
                "SEMANTIC_RECOMMENDATION_FAILED"
                if semantic_blocked
                else "NO_ELIGIBLE_AI_RESOURCE"
            )
        return ResourceSelectionDecision(
            task_class=task.task_class,
            role=role,
            required_capabilities=required,
            status=status,
            registered_resources=registered,
            eligible_resources=identities,
            exclusions=exclusions,
            selected=selected_identity,
            selection_policy=self.policy.strategy,
            economic_policy=self.policy.model_dump(),
            cognitive_recommendation=recommendation,
            capacity_before=self.get_all_statuses(),
            explicit_override=explicit_id is not None,
            blocked_reason=blocked_reason,
            semantic_recommendation=semantic.to_dict() if semantic is not None else None,
        )

    @staticmethod
    def _workspace_trust_block(resource_id: str, task: TaskSpec) -> Optional[str]:
        workspace = getattr(task, "repository", None)
        if not workspace or not Path(str(workspace)).is_absolute():
            return None
        from howlplane.control_plane.agent_readiness import workspace_blocked
        return workspace_blocked(resource_id, workspace)

    def select_candidates(
        self,
        task_category: str = "code_heavy",
        avoid_provider: Optional[str] = None,
        preferred_agent: Optional[str] = None,
        task: Optional[TaskSpec] = None,
        role: str = "implementation",
    ) -> List[str]:
        """Compatibility API returning the new pipeline's ordered candidates.

        `role` is the role the candidates are actually for. It used to be
        hardcoded to "implementation", so reviewer failover picked its fallback
        pool using implementation capability requirements rather than the review
        role's -- the wrong question for the candidate it was choosing.
        """
        if task is None or self._legacy_mode:
            preference = TASK_SUITABILITY_PREFERENCES.get(
                task_category,
                TASK_SUITABILITY_PREFERENCES["code_heavy"],
            )
            result = []
            for agent_id in preference:
                normalized = self._normalize(agent_id)
                if (
                    task is not None
                    and normalized in LOCAL_PROVIDER_IDS
                    and not is_task_local_eligible(task)
                ):
                    continue
                if not is_mutating_role(role) and not self._enforces_read_only(normalized):
                    continue
                if self.get_status(normalized) in {
                    ProviderAvailabilityStatus.AVAILABLE,
                    ProviderAvailabilityStatus.UNKNOWN,
                    ProviderAvailabilityStatus.DEGRADED,
                }:
                    result.append(normalized)
            if preferred_agent:
                preferred = self._normalize(preferred_agent)
                if preferred in result:
                    result.remove(preferred)
                    result.insert(0, preferred)
            if avoid_provider:
                avoided = self._normalize(avoid_provider)
                if avoided in result:
                    result.remove(avoided)
                    result.append(avoided)
            return list(dict.fromkeys(result))
        decision = self.select_resource(
            task,
            role=role,
            explicit_resource_id=preferred_agent,
            avoid_resource_id=avoid_provider,
        )
        return [identity.resource_id for identity in decision.eligible_resources]

    def select_reviewers(
        self,
        implementing_agent_id: str,
        required_roles: List[str],
        allow_same_provider: bool = False,
        task: Optional[TaskSpec] = None,
    ) -> Tuple[Dict[str, str], bool]:
        """Selects role-capable reviewers and reports identity diversity honestly."""
        implementation_id = self._normalize(implementing_agent_id)
        if self._legacy_mode:
            available = [
                profile.resource_id or profile.agent_id
                for profile in self.registry.list_resources()
                if self.get_status(profile.resource_id or profile.agent_id)
                == ProviderAvailabilityStatus.AVAILABLE
                and self._enforces_read_only(profile.resource_id or profile.agent_id)
            ]
            distinct = [item for item in available if item != implementation_id]
            mapping: Dict[str, str] = {}
            diversity = True
            for index, role in enumerate(required_roles):
                role_candidates = distinct
                if role in LOCAL_INELIGIBLE_REVIEWER_ROLES:
                    role_candidates = [
                        item for item in role_candidates if item not in LOCAL_PROVIDER_IDS
                    ]
                if role_candidates:
                    mapping[role] = role_candidates[index % len(role_candidates)]
                else:
                    mapping[role] = implementation_id
                    diversity = False
            return mapping, diversity
        implementation = self.registry.get_resource(implementation_id)
        review_task = task or TaskSpec(
            task_id="REVIEW-SELECTION",
            repository="unknown",
            objective="Review an implementation diff",
            task_class="other",
            risk_level="medium",
        )
        mapping: Dict[str, str] = {}
        diversity = True
        used: Set[str] = set()
        for role in required_roles:
            decision = self.select_resource(
                review_task,
                role=role,
                avoid_resource_id=implementation_id,
            )
            eligible = [
                self.registry.get_resource(identity.resource_id)
                for identity in decision.eligible_resources
            ]
            eligible = [profile for profile in eligible if profile is not None]
            distinct = [
                profile for profile in eligible
                if profile.resource_id != implementation_id
                and implementation is not None
                and profile.provider_id != implementation.provider_id
            ]
            choices = distinct or [
                profile for profile in eligible if profile.resource_id != implementation_id
            ]
            if choices:
                unused = [profile for profile in choices if profile.resource_id not in used]
                chosen = (unused or choices)[0]
                mapping[role] = chosen.resource_id or chosen.agent_id
                used.add(chosen.resource_id or chosen.agent_id)
                if chosen not in distinct:
                    diversity = False
            elif implementation is not None:
                mapping[role] = implementation_id
                diversity = False
            elif allow_same_provider and decision.selected:
                mapping[role] = decision.selected.resource_id
                diversity = False
        return mapping, diversity
