#!/usr/bin/env python3
"""
authority_envelope.py

Durable, tamper-evident, campaign-bound instantiation of an AuthorityProfile
(#59 Phase 8). Where an AuthorityProfile is a static, code-defined policy
template, an AuthorityEnvelope is the concrete, expiring authorization that a
specific campaign actually holds -- created exactly once, at explicit
operator-invoked campaign start (or explicit reauthorization on resume), and
never mutated afterward.

Tamper evidence uses a native SHA-256 canonical-digest scheme, not HMAC:
genuine HMAC signing in this codebase only exists inside the external,
out-of-repo HowlChangeOps binary (see executor.py), which is not extendable
from within howlplane. This module instead reuses the same pattern already
established by proposed_action.py / human_boundary.py's
RepositoryStateFingerprint: canonical JSON -> SHA-256, verified on every
read, write-once persistence, fail closed on any mismatch.

Mechanical non-self-expansion guarantees:
  - create_envelope() is the sole constructor path. It is only ever invoked
    from cli.py's `ai dogfood --authority-profile <id>` dispatch, driven by a
    value that arrives from the operator's shell invocation, never from
    AI-generated text or task output.
  - save_envelope() refuses to overwrite an existing envelope file for the
    same campaign. No code in marathon.py, git_integration.py, or any
    agent-invoked module calls it a second time mid-campaign.
  - Every consumer calls load_envelope() fresh from disk (never a long-lived
    cached in-process object an agent's output could have mutated), which
    re-verifies the digest on every single call.
"""

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from enum import Enum
import hashlib
import hmac
import json
import math
import os
from pathlib import Path
import stat
from typing import Any, Dict, List, Optional, Tuple, Union

from howlplane.control_plane.atomic_io import atomic_write_json
from howlplane.control_plane.authority_profile import AuthorityProfile
from howlplane.control_plane.task_spec import DataClassSerializationMixin

AUTHORITY_ENVELOPE_SCHEMA_VERSION = "howlplane.authority_envelope/v1"
ENVELOPE_FILENAME = "authority_envelope.json"
MAX_ENVELOPE_BYTES = 1 * 1024 * 1024

# Fields excluded from the policy digest computation because they are not
# part of the granted policy itself (the digest binds the POLICY, and is
# recomputed from those fields to check for drift).
_DIGEST_EXCLUDED_FIELDS = {"policy_digest", "schema"}

_STRING_FIELDS = (
    "campaign_id",
    "profile_id",
    "profile_version",
    "created_at",
    "expires_at",
    "operator_origin",
    "policy_digest",
    "schema",
)
_STRING_LIST_FIELDS = (
    "authorized_repositories",
    "allowed_action_classes",
    "denied_action_classes",
)


class EnvelopeError(Exception):
    """Base exception for authority envelope errors."""
    pass


class EnvelopeAlreadyExistsError(EnvelopeError):
    """Raised when attempting to save an envelope over an existing one (write-once)."""
    pass


class TamperedEnvelopeError(EnvelopeError):
    """Raised when a loaded envelope fails file, schema, or integrity verification."""
    pass


class EnvelopeNotFoundError(EnvelopeError):
    """Raised when no envelope file exists for a campaign."""
    pass


@dataclass
class AuthorityEnvelope(DataClassSerializationMixin):
    """Durable, campaign-bound, tamper-evident delegated authority grant."""

    campaign_id: str
    profile_id: str
    profile_version: str
    created_at: str
    expires_at: str
    authorized_repositories: List[str] = field(default_factory=list)
    allowed_action_classes: List[str] = field(default_factory=list)
    denied_action_classes: List[str] = field(default_factory=list)
    max_merges: int = 0
    external_spend_usd_limit: float = 0.0
    local_ram_threshold_gib: float = 8.0
    local_keep_alive: Union[int, str] = "5m"
    local_only_iteration_limit: int = 10
    operator_origin: str = ""
    policy_digest: str = ""
    schema: str = AUTHORITY_ENVELOPE_SCHEMA_VERSION


def _is_valid_non_negative_amount(value: Any) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        numeric = float(value)
    except OverflowError:
        return False
    return math.isfinite(numeric) and numeric >= 0.0


def _is_valid_non_negative_count(value: Any) -> bool:
    return not isinstance(value, bool) and isinstance(value, int) and value >= 0


def _invalid_budget_field(
    envelope: AuthorityEnvelope,
    *,
    merges_so_far: Any = 0,
    spend_so_far: Any = 0.0,
) -> Optional[str]:
    if not _is_valid_non_negative_count(envelope.max_merges):
        return "max_merges"
    if not _is_valid_non_negative_amount(envelope.external_spend_usd_limit):
        return "external_spend_usd_limit"
    if not _is_valid_non_negative_count(merges_so_far):
        return "merges_so_far"
    if not _is_valid_non_negative_amount(spend_so_far):
        return "spend_so_far"
    return None


def _validate_envelope_fields(envelope: AuthorityEnvelope) -> Optional[str]:
    for field_name in _STRING_FIELDS:
        if not isinstance(getattr(envelope, field_name), str):
            return f"TAMPERED_ENVELOPE: field '{field_name}' must be a string."
    for field_name in _STRING_LIST_FIELDS:
        value = getattr(envelope, field_name)
        if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
            return f"TAMPERED_ENVELOPE: field '{field_name}' must be a list of strings."
    if not _is_valid_non_negative_count(envelope.max_merges):
        return "TAMPERED_ENVELOPE: field 'max_merges' must be a non-negative integer."
    if not _is_valid_non_negative_amount(envelope.external_spend_usd_limit):
        return "TAMPERED_ENVELOPE: field 'external_spend_usd_limit' must be a finite non-negative number."
    if not _is_valid_non_negative_amount(envelope.local_ram_threshold_gib):
        return "TAMPERED_ENVELOPE: field 'local_ram_threshold_gib' must be a finite non-negative number."
    if not _is_valid_non_negative_count(envelope.local_only_iteration_limit):
        return "TAMPERED_ENVELOPE: field 'local_only_iteration_limit' must be a non-negative integer."
    keep_alive = envelope.local_keep_alive
    if not (isinstance(keep_alive, str) or (isinstance(keep_alive, int) and not isinstance(keep_alive, bool))):
        return "TAMPERED_ENVELOPE: field 'local_keep_alive' must be a string or integer."
    return None


def canonical_json(data: Dict[str, Any]) -> bytes:
    """Deterministic canonical serialization used for digest computation."""
    return json.dumps(
        data,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")


def _digest_fields(envelope_dict: Dict[str, Any]) -> Dict[str, Any]:
    return {k: v for k, v in envelope_dict.items() if k not in _DIGEST_EXCLUDED_FIELDS}


def compute_policy_digest(envelope_dict: Dict[str, Any]) -> str:
    """SHA-256 hex digest over the canonicalized policy fields of an envelope."""
    return hashlib.sha256(canonical_json(_digest_fields(envelope_dict))).hexdigest()


def create_envelope(
    profile: AuthorityProfile,
    campaign_id: str,
    operator_origin: str,
    now: Optional[datetime] = None,
) -> AuthorityEnvelope:
    """
    Sole constructor for a durable AuthorityEnvelope. Binds `profile` to
    `campaign_id` for exactly `profile.ttl_hours` from `now`, and stamps a
    SHA-256 policy digest over the resulting fields.
    """
    now = now or datetime.now(timezone.utc)
    expires_at = now + timedelta(hours=profile.ttl_hours)

    envelope = AuthorityEnvelope(
        campaign_id=campaign_id,
        profile_id=profile.profile_id,
        profile_version=profile.version,
        created_at=now.isoformat(),
        expires_at=expires_at.isoformat(),
        authorized_repositories=list(profile.authorized_repositories),
        allowed_action_classes=list(profile.allowed_action_classes),
        denied_action_classes=list(profile.denied_action_classes),
        max_merges=profile.max_merges,
        external_spend_usd_limit=profile.external_spend_usd_limit,
        local_ram_threshold_gib=profile.local_ram_threshold_gib,
        local_keep_alive=profile.local_keep_alive,
        local_only_iteration_limit=profile.local_only_iteration_limit,
        operator_origin=operator_origin,
        policy_digest="",
    )
    envelope.policy_digest = compute_policy_digest(envelope.to_dict())
    return envelope


def verify_envelope_integrity(envelope: AuthorityEnvelope) -> Tuple[bool, Optional[str]]:
    """
    Recomputes the policy digest from the envelope's current field values and
    compares it to the stored digest. Any drift -- whether from a bug, an
    agent shelling out to edit the file, or manual tampering -- fails closed.
    """
    stored = envelope.policy_digest
    if not isinstance(stored, str) or not stored:
        return False, (
            f"TAMPERED_ENVELOPE: stored policy digest is missing or non-string "
            f"for campaign '{envelope.campaign_id}'"
        )
    try:
        expected = compute_policy_digest(envelope.to_dict())
        matched = hmac.compare_digest(expected, stored)
    except (TypeError, ValueError) as exc:
        return False, (
            f"TAMPERED_ENVELOPE: failed to verify policy digest for campaign "
            f"'{envelope.campaign_id}': {exc}"
        )
    if not matched:
        return False, (
            f"TAMPERED_ENVELOPE: recomputed policy digest '{expected}' does not match "
            f"stored digest '{stored}' for campaign '{envelope.campaign_id}'"
        )
    return True, None


def is_expired(envelope: AuthorityEnvelope, now: Optional[datetime] = None) -> bool:
    if not isinstance(envelope.expires_at, str):
        return True
    try:
        expires_at = datetime.fromisoformat(envelope.expires_at)
    except (TypeError, ValueError):
        # Unparseable expiry is treated as already expired -- fail closed.
        return True
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    if now is None:
        now = datetime.now(timezone.utc)
    elif now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    return now >= expires_at


def _envelope_path(campaign_dir: Union[str, Path]) -> Path:
    return Path(campaign_dir).resolve() / ENVELOPE_FILENAME


def _reject_json_constant(constant: str) -> Any:
    raise ValueError(f"Non-standard JSON constant {constant!r} is not allowed.")


def _parse_strict_float(raw: str) -> float:
    value = float(raw)
    if not math.isfinite(value):
        raise ValueError(f"Non-finite JSON float {raw!r} is not allowed.")
    return value


def _load_envelope_json(path: Path, max_bytes: int = MAX_ENVELOPE_BYTES) -> Dict[str, Any]:
    """Read a bounded regular-file strict JSON object without following symlinks."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    fd = os.open(path, flags)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError(f"Authority envelope at '{path}' is not a regular file.")
        chunks: List[bytes] = []
        total = 0
        limit = max_bytes + 1
        while total < limit:
            chunk = os.read(fd, min(65536, limit - total))
            if not chunk:
                break
            chunks.append(chunk)
            total += len(chunk)
    finally:
        os.close(fd)

    if total > max_bytes:
        raise ValueError(f"Authority envelope at '{path}' exceeds {max_bytes} byte limit.")

    text = b"".join(chunks).decode("utf-8")
    try:
        parsed = json.loads(
            text,
            parse_constant=_reject_json_constant,
            parse_float=_parse_strict_float,
        )
    except RecursionError as exc:
        raise ValueError(f"Authority envelope at '{path}' exceeded JSON nesting depth.") from exc

    if not isinstance(parsed, dict):
        raise ValueError(f"Authority envelope at '{path}' must be a JSON object.")
    return parsed


def save_envelope(envelope: AuthorityEnvelope, campaign_dir: Union[str, Path]) -> Path:
    """
    Atomically persists a newly created envelope. Write-once: refuses to
    overwrite an existing path (including live or dangling symlinks) for this
    campaign. Explicit reauthorization (#59 Phase 15) must go through a fresh
    campaign_dir layout or an explicit, operator-driven overwrite path --
    never an implicit one.
    """
    target = _envelope_path(campaign_dir)
    exists_msg = (
        f"An authority envelope already exists at {target}; refusing to overwrite. "
        "Explicit reauthorization must use a new campaign or an explicit operator action."
    )
    if os.path.lexists(target):
        raise EnvelopeAlreadyExistsError(exists_msg)
    try:
        return atomic_write_json(target, envelope.to_dict(), create_only=True)
    except FileExistsError as exc:
        raise EnvelopeAlreadyExistsError(exists_msg) from exc


def load_envelope(campaign_dir: Union[str, Path]) -> AuthorityEnvelope:
    """
    Loads, validates, and integrity-verifies the envelope for a campaign.
    Raises EnvelopeNotFoundError if absent, and fails closed with
    TamperedEnvelopeError on symlinks, non-regular files (such as FIFOs or
    directories), oversized files, invalid or non-strict JSON, non-object
    JSON, malformed or incomplete fields, or digest mismatch.
    """
    target = _envelope_path(campaign_dir)
    try:
        data = _load_envelope_json(target)
    except FileNotFoundError as exc:
        raise EnvelopeNotFoundError(f"No authority envelope found at {target}") from exc
    except (OSError, ValueError) as exc:
        raise TamperedEnvelopeError(
            f"TAMPERED_ENVELOPE: unable to load authority envelope at {target}: {exc}"
        ) from exc

    try:
        envelope = AuthorityEnvelope.from_dict(data)
    except TypeError as exc:
        raise TamperedEnvelopeError(
            f"TAMPERED_ENVELOPE: incomplete authority envelope at {target}: {exc}"
        ) from exc

    field_error = _validate_envelope_fields(envelope)
    if field_error is not None:
        raise TamperedEnvelopeError(field_error)

    ok, reason = verify_envelope_integrity(envelope)
    if not ok:
        raise TamperedEnvelopeError(reason)
    return envelope


class AuthorityDecision(str, Enum):
    DELEGATED_AUTHORITY_ALLOW = "DELEGATED_AUTHORITY_ALLOW"
    DENIED_BY_ENVELOPE = "DENIED_BY_ENVELOPE"
    OUTSIDE_ENVELOPE_SCOPE = "OUTSIDE_ENVELOPE_SCOPE"
    ENVELOPE_EXPIRED = "ENVELOPE_EXPIRED"
    ENVELOPE_TAMPERED = "ENVELOPE_TAMPERED"
    ENVELOPE_ABSENT = "ENVELOPE_ABSENT"


def _invalid_budget_decision(field_name: str) -> Tuple[AuthorityDecision, str]:
    return (
        AuthorityDecision.OUTSIDE_ENVELOPE_SCOPE,
        f"invalid_budget: '{field_name}' must be a valid non-negative value.",
    )


def evaluate_action_against_envelope(
    envelope: Optional[AuthorityEnvelope],
    action_class: str,
    repo_slug: str,
    merges_so_far: int = 0,
    spend_so_far: float = 0.0,
    now: Optional[datetime] = None,
) -> Tuple[AuthorityDecision, str]:
    """
    THE single deterministic choke point for "is this action delegated?".
    Pure function: no side effects, no AI call, no I/O beyond what the caller
    already loaded. Every consumer (HumanBoundaryGate, GitIntegrationExecutor,
    the marathon loop) must call this rather than re-deriving its own
    judgment of what the envelope permits.

    Denies always win over allows. Fails closed on any absence/tamper/expiry
    or malformed budget counter/limit.
    """
    if envelope is None:
        return AuthorityDecision.ENVELOPE_ABSENT, "No authority envelope is bound to this campaign."

    ok, reason = verify_envelope_integrity(envelope)
    if not ok:
        invalid_field = _invalid_budget_field(envelope)
        if invalid_field is not None:
            return _invalid_budget_decision(invalid_field)
        return AuthorityDecision.ENVELOPE_TAMPERED, reason or "Envelope failed integrity verification."

    if is_expired(envelope, now=now):
        return (
            AuthorityDecision.ENVELOPE_EXPIRED,
            f"Authority envelope for campaign '{envelope.campaign_id}' expired at {envelope.expires_at}.",
        )

    if action_class in envelope.denied_action_classes:
        return (
            AuthorityDecision.DENIED_BY_ENVELOPE,
            f"Action class '{action_class}' is explicitly denied by profile '{envelope.profile_id}'.",
        )

    if repo_slug not in envelope.authorized_repositories:
        return (
            AuthorityDecision.OUTSIDE_ENVELOPE_SCOPE,
            f"Repository '{repo_slug}' is not in the authorized repository allowlist "
            f"{envelope.authorized_repositories}.",
        )

    if action_class not in envelope.allowed_action_classes:
        return (
            AuthorityDecision.OUTSIDE_ENVELOPE_SCOPE,
            f"Action class '{action_class}' is not in the allowed action classes for "
            f"profile '{envelope.profile_id}'.",
        )

    invalid_field = _invalid_budget_field(
        envelope,
        merges_so_far=merges_so_far,
        spend_so_far=spend_so_far,
    )
    if invalid_field is not None:
        return _invalid_budget_decision(invalid_field)

    if action_class == "merge_pull_request" and merges_so_far >= envelope.max_merges:
        return (
            AuthorityDecision.OUTSIDE_ENVELOPE_SCOPE,
            f"merge_budget_reached: {merges_so_far}/{envelope.max_merges} merges already used "
            f"this campaign.",
        )

    if spend_so_far > envelope.external_spend_usd_limit:
        return (
            AuthorityDecision.OUTSIDE_ENVELOPE_SCOPE,
            f"spend_budget_reached: ${spend_so_far} exceeds the ${envelope.external_spend_usd_limit} "
            f"limit for profile '{envelope.profile_id}'.",
        )

    return AuthorityDecision.DELEGATED_AUTHORITY_ALLOW, f"Action class '{action_class}' is delegated by envelope."
