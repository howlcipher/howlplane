#!/usr/bin/env python3
"""Redacted, durable Factory status snapshots for remote operators.

The snapshot is a Git-readable projection of supervisor state. It is not a
second campaign, and it is not the supervisor's private state directory.
Callers on the Factory host publish it; remote roles only read the file.
"""

from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Optional, Sequence, Union

from howlplane.control_plane.atomic_io import atomic_write_text
from howlplane.control_plane.backlog_source import DEFAULT_BACKLOG_FILES, pending_projection
from howlplane.control_plane.git_env import git_stdout

logger = logging.getLogger(__name__)


STATUS_SCHEMA = "howlplane.factory.status/v1"
DEFAULT_RELATIVE_PATH = Path("factory") / "status" / "remote-snapshot.json"
MARKER_NAME = "status_publish.path"
READ_SCHEMA = "howlplane.factory.snapshot_read/v1"
# Reader-side default. A snapshot older than this is STALE; Board may pass its own.
DEFAULT_FRESH_SECONDS = 1800
_CLOCK_SKEW_SECONDS = 300
FRESH = "FRESH"
STALE = "STALE"
SNAPSHOT_ABSENT = "SNAPSHOT_ABSENT"
SNAPSHOT_INVALID = "SNAPSHOT_INVALID"
OWNER_REQUIRED = "OWNER_REQUIRED"
_MAX_TEXT = 500
_MAX_BLOCKERS = 40
_MAX_PENDING_ROWS = 40
_PENDING_ITEM_ID = re.compile(r"^[0-9]{1,9}$")
_PENDING_TASK_ID = re.compile(r"^[A-Z]{1,20}-(?:BUG|IMP)-[0-9]{1,9}$")
_MISSION_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,80}$")
_AUTHORITY_VALUES = frozenset({
    "strict",
    "overnight-safe",
    "howlframe-overnight",
    "safe",
    "standard",
    "autonomous",
    "not configured",
})

_URL = re.compile(r"https?://[^\s\"'<>]+", re.IGNORECASE)
_USERINFO = re.compile(r"(?i)(https?://)[^/\s@]+@")
_QUERY_SECRET = re.compile(
    r"(?i)([?&][^=&\s]*(?:token|key|secret|password|passwd|cookie)[^=&\s]*)=[^&\s]+"
)
_ASSIGNMENT = re.compile(
    r"(?i)\b(?:authorization|api[_-]?key|access[_-]?token|refresh[_-]?token|"
    r"password|passwd|secret|cookie|session|token)\b\s*[:=]\s*\S+"
)
_BEARER = re.compile(r"(?i)\bBearer\s+\S+")
_GITHUB_TOKEN = re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b")
_GITHUB_PAT = re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b")
_SK_TOKEN = re.compile(r"\bsk-[A-Za-z0-9]{16,}\b")
_SLACK_TOKEN = re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b")
_AWS_KEY = re.compile(r"\bAKIA[0-9A-Z]{16}\b")
_JWT = re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b")
_POSIX_ABS = re.compile(r"(?<![:\w])(?:/(?:[\w.@+-]+))+")
_WINDOWS_ABS = re.compile(r"[A-Za-z]:\\(?:[^\\\s\"']+\\)*[^\\\s\"']+")
_SECRET_VALUE_PATTERNS = (
    _ASSIGNMENT,
    _BEARER,
    _GITHUB_TOKEN,
    _GITHUB_PAT,
    _SK_TOKEN,
    _SLACK_TOKEN,
    _AWS_KEY,
    _JWT,
)


def default_publish_path(start: Optional[Union[str, Path]] = None) -> Path:
    """Snapshot path relative to a checkout. Default is the process cwd."""
    root = Path(start) if start is not None else Path.cwd()
    return root / DEFAULT_RELATIVE_PATH


def repository_slug(status: Mapping[str, Any]) -> Optional[str]:
    """Prefer an owner/name slug over a filesystem path."""
    for key in ("project", "target_repository"):
        slug = _slug_from(status.get(key))
        if slug is not None:
            return slug
    return None


def redact_text(value: str, repository: Optional[str] = None) -> str:
    """Strip credentials and absolute host paths from one free-text field."""
    urls: list[str] = []

    def _stash(match: re.Match) -> str:
        urls.append(_redact_url(match.group(0)))
        return f"\x00URL{len(urls) - 1}\x00"

    text = _URL.sub(_stash, value)
    for pattern in _SECRET_VALUE_PATTERNS:
        text = pattern.sub("[redacted]", text)
    text = _replace_paths(text, repository)
    for index, url in enumerate(urls):
        text = text.replace(f"\x00URL{index}\x00", url)
    text = text.replace("\x00", "")
    if len(text) > _MAX_TEXT:
        text = text[:_MAX_TEXT] + "..."
    return text


def build_redacted_status(
    status: Mapping[str, Any],
    *,
    mission_campaign_id: Optional[str] = None,
    published_at: Optional[str] = None,
    pending: Optional[Mapping[str, Any]] = None,
) -> dict:
    """Project supervisor status onto the public snapshot shape.

    `pending` is a `backlog_source.pending_projection`; only its identity
    fields reach the snapshot.
    """
    repository = repository_slug(status)
    dispatch = status.get("current_dispatch_id")
    if isinstance(dispatch, str) and dispatch.strip():
        current_dispatch = redact_text(dispatch.strip(), repository)
    else:
        current_dispatch = "idle"
    blockers = _blockers(status, repository)
    state = _plain(status.get("state")) or "unknown"
    if state == "waiting_for_authority" and not any(
        item.get("class") == OWNER_REQUIRED for item in blockers
    ):
        blockers.append({
            "class": OWNER_REQUIRED,
            "summary": "supervisor is waiting for authority",
        })
    authority = status.get("authority")
    if authority == "not configured":
        blockers.append({
            "class": OWNER_REQUIRED,
            "summary": "authority envelope is not configured",
        })
    blockers = blockers[:_MAX_BLOCKERS]
    owner_required = any(item.get("class") == OWNER_REQUIRED for item in blockers)
    mission = mission_campaign_id if _safe_mission_id(mission_campaign_id) else None
    return {
        "schema": STATUS_SCHEMA,
        "redacted": True,
        "published_at": published_at or datetime.now(timezone.utc).isoformat(),
        "campaign_id": _plain(status.get("campaign_id")),
        "mission_campaign_id": mission,
        "repository": repository,
        "state": state,
        "current_dispatch": current_dispatch,
        "current_work_item_id": _plain(status.get("current_work_item_id")),
        "blockers": blockers,
        "owner_required": owner_required,
        "last_tick_at": _plain(status.get("last_tick_at")),
        "last_successful_tick_at": _plain(status.get("last_successful_tick_at")),
        "last_error": _optional_text(status.get("last_error"), repository),
        "failure_count": _count(status.get("failure_count")),
        "backoff": {
            "reason": _plain(status.get("backoff_reason")),
            "attempt": status.get("backoff_attempt") if isinstance(status.get("backoff_attempt"), int) else None,
            "delay_seconds": status.get("backoff_delay_seconds")
            if isinstance(status.get("backoff_delay_seconds"), int) else None,
        },
        "stopped_reason": _optional_text(status.get("stopped_reason"), repository),
        "objective": _optional_text(status.get("objective"), repository),
        "target_mode": _plain(status.get("target_mode")),
        "run_mode": _plain(status.get("run_mode")),
        "authority": authority if authority in _AUTHORITY_VALUES else None,
        "operator": _operator_summary(status),
        "pending": _pending_summary(pending),
    }


def _pending_summary(projection: Optional[Mapping[str, Any]]) -> Optional[dict]:
    """Identity-only view of the admit path's Pending rows, or None.

    Each listed row carries the identity a validation record also carries, so
    the snapshot, `factory pending` and `--validate` can be compared from Git.
    Titles stay out. An exclusion reason embeds the row's status cell, which is
    free text, so excluded rows are only counted.
    """
    if not isinstance(projection, Mapping) or not isinstance(projection.get("rows"), list):
        return None
    rows = [row for row in projection["rows"] if isinstance(row, Mapping)]
    kept = [summary for summary in (_pending_row(row) for row in rows if row.get("eligible") is True)
            if summary is not None]
    files = projection.get("files_read")
    return {
        "files_read": [name for name in files if name in DEFAULT_BACKLOG_FILES] if isinstance(files, list) else [],
        "rows": kept[:_MAX_PENDING_ROWS],
        "truncated": len(kept) > _MAX_PENDING_ROWS,
        "excluded_count": sum(1 for row in rows if row.get("eligible") is False),
    }


def _pending_row(row: Mapping[str, Any]) -> Optional[dict]:
    item_id, source_file, task_id = row.get("item_id"), row.get("source_file"), row.get("task_id")
    rank, score = row.get("rank"), row.get("score")
    identity_ok = (isinstance(item_id, str) and _PENDING_ITEM_ID.match(item_id) is not None
                   and source_file in DEFAULT_BACKLOG_FILES
                   and isinstance(task_id, str) and _PENDING_TASK_ID.match(task_id) is not None)
    rank_ok = isinstance(rank, int) and not isinstance(rank, bool)
    score_ok = score is None or (isinstance(score, (int, float)) and not isinstance(score, bool))
    if not (identity_ok and rank_ok and score_ok):
        return None
    return {"item_id": item_id, "source_file": source_file, "task_id": task_id, "rank": rank, "score": score}


def _checkout_pending(destination: Path) -> Optional[dict]:
    """Pending projection of the Git checkout that holds the snapshot, or None.

    The same read `factory pending` and `--validate` use. A failure leaves the
    snapshot's `pending` null and never stops the publish.
    """
    start = destination.parent
    while not start.is_dir() and start != start.parent:
        start = start.parent
    top = git_stdout(start, ["rev-parse", "--show-toplevel"])
    if top is None:
        return None
    try:
        return pending_projection(Path(top))
    except Exception:
        logger.warning("the snapshot's Pending rows could not be read", exc_info=True)
        return None


def _git_identity(repo_root: Path, path: Path) -> dict:
    """Tip SHA of the commit that last touched the snapshot, plus repository HEAD.

    A file cannot contain the SHA of the commit that stores it, so the reader
    derives it from Git. Both are None when Git or history is unavailable,
    including a shallow clone whose history may stop before that commit.
    """
    try:
        rel = path.resolve().relative_to(repo_root.resolve()).as_posix()
    except ValueError:
        return {"path": None, "tip_sha": None, "head_sha": None}
    tip = git_stdout(repo_root, ["log", "-1", "--format=%H", "--", rel])
    if tip is not None and _cut_by_shallow_history(repo_root, tip):
        tip = None
    return {"path": rel, "tip_sha": tip, "head_sha": git_stdout(repo_root, ["rev-parse", "HEAD"])}


def _cut_by_shallow_history(repo_root: Path, commit: str) -> bool:
    """Whether `commit` is, or may be, where a shallow clone's history stops.

    Such a commit has no parents in the clone, so `git log` sees it add every
    file: when it is the commit found for the snapshot, the real one may be
    older and outside the clone. A shallow clone whose list of boundary
    commits cannot be read counts as cut too.
    """
    if git_stdout(repo_root, ["rev-parse", "--is-shallow-repository"]) != "true":
        return False
    shallow = git_stdout(repo_root, ["rev-parse", "--git-path", "shallow"])
    try:
        boundary = (repo_root / shallow).read_text(encoding="utf-8").split() if shallow else None
    except OSError:
        boundary = None
    return boundary is None or commit in boundary


def read_snapshot(
    path: Union[str, Path],
    *,
    now: Optional[datetime] = None,
    fresh_seconds: int = DEFAULT_FRESH_SECONDS,
    repo_root: Optional[Union[str, Path]] = None,
) -> dict:
    """Read-only view of a published snapshot for Board or a Git-only reader.

    Returns `freshness` of FRESH, STALE, SNAPSHOT_ABSENT or SNAPSHOT_INVALID.
    It never writes, never touches supervisor state and never takes the lock.
    An unreadable, wrong-schema or undated snapshot is INVALID, not fresh.
    """
    target = Path(path)
    identity = _git_identity(Path(repo_root), target) if repo_root is not None else {
        "path": None, "tip_sha": None, "head_sha": None}
    result = {"schema": READ_SCHEMA, "freshness": SNAPSHOT_ABSENT, "snapshot": None,
              "age_seconds": None, "fresh_seconds": fresh_seconds, **identity}
    if not target.is_file():
        return result
    try:
        document = json.loads(target.read_text(encoding="utf-8"))
        published = datetime.fromisoformat(str(document["published_at"]))
    except (OSError, ValueError, KeyError, TypeError):
        result["freshness"] = SNAPSHOT_INVALID
        return result
    if not isinstance(document, dict) or document.get("schema") != STATUS_SCHEMA:
        result["freshness"] = SNAPSHOT_INVALID
        return result
    if published.tzinfo is None:
        published = published.replace(tzinfo=timezone.utc)
    age = ((now or datetime.now(timezone.utc)) - published).total_seconds()
    if age < -_CLOCK_SKEW_SECONDS:
        # Published in the future: the clock that wrote it cannot be trusted.
        result["freshness"] = SNAPSHOT_INVALID
        return result
    result.update(snapshot=document, age_seconds=max(0, int(age)),
                  freshness=FRESH if age <= fresh_seconds else STALE)
    return result


def read_mission_campaign_id(publish_path: Union[str, Path]) -> Optional[str]:
    """Read the org campaign id from `.dogfood/mission_state.json` above the snapshot."""
    current = Path(publish_path).parent
    for _ in range(8):
        for candidate in (
            current / "mission_state.json",
            current / ".dogfood" / "mission_state.json",
        ):
            mission_id = _mission_id_in(candidate)
            if mission_id is not None:
                return mission_id
        if current.parent == current:
            break
        current = current.parent
    return None


def assert_publishable(
    path: Union[str, Path],
    state_dir: Optional[Union[str, Path]] = None,
) -> Path:
    """Resolve the snapshot path and refuse to write it into Factory state."""
    resolved = Path(path).expanduser().resolve()
    if resolved.name in {"factory_supervisor.json", "process.json", "campaign.json"}:
        raise ValueError(f"refusing to publish factory status over {resolved.name}")
    if state_dir is not None and _is_inside(resolved, Path(state_dir)):
        raise ValueError("refusing to publish factory status inside the state directory")
    return resolved


def publish_status(
    status: Mapping[str, Any],
    path: Union[str, Path],
    *,
    mission_campaign_id: Optional[str] = None,
    published_at: Optional[str] = None,
    state_dir: Optional[Union[str, Path]] = None,
) -> Path:
    """Write one redacted snapshot. Does not start or signal a supervisor."""
    destination = assert_publishable(path, state_dir)
    if mission_campaign_id is None:
        mission_campaign_id = read_mission_campaign_id(destination)
    snapshot = build_redacted_status(
        status,
        mission_campaign_id=mission_campaign_id,
        published_at=published_at,
        pending=_checkout_pending(destination),
    )
    payload = json.dumps(snapshot, indent=2, ensure_ascii=True) + "\n"
    atomic_write_text(destination, payload)
    return destination


def arm_periodic_publish(
    state_dir: Union[str, Path],
    publish_path: Union[str, Path],
) -> Path:
    """Remember an absolute snapshot path for a future supervisor process.

    The marker lives in the host-local state directory. The running process
    only honors it after it is executing code that reads the marker.
    """
    destination = assert_publishable(publish_path, state_dir)
    marker = Path(state_dir).expanduser().resolve() / MARKER_NAME
    atomic_write_text(marker, str(destination) + "\n")
    return marker


def read_armed_publish_path(state_dir: Optional[Union[str, Path]]) -> Optional[Path]:
    """Return the armed absolute snapshot path, or None when unset or relative."""
    if state_dir is None:
        return None
    marker = Path(state_dir) / MARKER_NAME
    if not marker.is_file() or marker.is_symlink():
        return None
    try:
        line = marker.read_text(encoding="utf-8").strip().splitlines()
    except OSError:
        return None
    if not line:
        return None
    raw = line[0].strip()
    if not raw or raw.startswith("#"):
        return None
    path = Path(raw)
    if not path.is_absolute():
        return None
    try:
        return assert_publishable(path, state_dir)
    except ValueError:
        return None


def publish_cli_status(status: Mapping[str, Any], args: Any) -> Optional[Path]:
    """Honor `factory status --publish` without starting a campaign."""
    publish = bool(getattr(args, "publish", False) or getattr(args, "arm_periodic", False))
    if not publish:
        return None
    raw = getattr(args, "publish_path", None)
    path = Path(raw) if raw else default_publish_path()
    state_dir = getattr(args, "state_dir", None)
    written = publish_status(status, path, state_dir=state_dir)
    if getattr(args, "arm_periodic", False):
        if not state_dir:
            raise ValueError("--arm-periodic needs the factory state directory")
        arm_periodic_publish(state_dir, written)
    return written


def _operator_summary(status: Mapping[str, Any]) -> dict:
    """Stable, free-text-free projection of the CLI's operator status."""
    from howlplane.control_plane.presentation.operator import derive_operator_status

    op = derive_operator_status(status)
    return {"label": op.label, "severity": op.severity.value, "reason_code": op.reason_code.value,
            "owner_required": op.owner_required}


def _blockers(status: Mapping[str, Any], repository: Optional[str]) -> list:
    blockers = []
    parked = status.get("parked_items") or []
    if isinstance(parked, Sequence) and not isinstance(parked, (str, bytes)):
        for item in parked:
            if not isinstance(item, Mapping):
                continue
            state = _plain(item.get("state")) or "blocked"
            blockers.append({
                "class": _blocker_class(state),
                "work_item_id": _plain(item.get("work_item_id")),
                "state": state,
                "summary": _optional_text(item.get("blocker"), repository),
            })
    proposals = status.get("proposals_awaiting_authority") or []
    if isinstance(proposals, Sequence) and not isinstance(proposals, (str, bytes)):
        for proposal in proposals:
            if isinstance(proposal, Mapping):
                proposal_id = _plain(proposal.get("proposal_id"))
            else:
                proposal_id = _plain(proposal)
            blockers.append({
                "class": OWNER_REQUIRED,
                "proposal_id": proposal_id,
                "summary": "proposal awaiting authority",
            })
    return blockers


def _blocker_class(state: str) -> str:
    if state == "awaiting_owner":
        return OWNER_REQUIRED
    if state == "deferred":
        return "DEFERRED"
    return "BLOCKED"


def _redact_url(url: str) -> str:
    cleaned = _USERINFO.sub(r"\1[redacted]@", url)
    cleaned = _QUERY_SECRET.sub(r"\1=[redacted]", cleaned)
    for pattern in _SECRET_VALUE_PATTERNS:
        cleaned = pattern.sub("[redacted]", cleaned)
    return cleaned


def _replace_paths(text: str, repository: Optional[str]) -> str:
    def _posix(match: re.Match) -> str:
        return _path_token(match.group(0), repository)

    def _windows(match: re.Match) -> str:
        return _path_token(match.group(0).replace("\\", "/"), repository)

    text = _POSIX_ABS.sub(_posix, text)
    return _WINDOWS_ABS.sub(_windows, text)


def _path_token(path: str, repository: Optional[str]) -> str:
    name = path.rstrip("/").rsplit("/", 1)[-1]
    if repository and name and (repository == name or repository.endswith("/" + name)):
        return repository
    return "[path]"


def _slug_from(value: Any) -> Optional[str]:
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text or text.startswith("/") or text.startswith("\\") or ":\\" in text:
        return None
    if "://" in text:
        text = text.split("://", 1)[1]
        if "@" in text.split("/", 1)[0]:
            text = text.split("@", 1)[1]
    if text.endswith(".git"):
        text = text[:-4]
    parts = [part for part in text.split("/") if part]
    if len(parts) < 2:
        return None
    owner, name = parts[-2], parts[-1]
    if _MISSION_ID.fullmatch(owner) and _MISSION_ID.fullmatch(name):
        return f"{owner}/{name}"
    return None


def _safe_mission_id(value: Optional[str]) -> bool:
    return isinstance(value, str) and _MISSION_ID.fullmatch(value) is not None


def _mission_id_in(path: Path) -> Optional[str]:
    if not path.is_file() or path.is_symlink():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    mission_id = data.get("campaign_id")
    if _safe_mission_id(mission_id):
        return mission_id
    return None


def _plain(value: Any) -> Optional[str]:
    if value is None:
        return None
    text = str(getattr(value, "value", value)).strip()
    return text or None


def _optional_text(value: Any, repository: Optional[str]) -> Optional[str]:
    if value is None:
        return None
    text = redact_text(str(value), repository)
    return text or None


def _count(value: Any) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _is_inside(path: Path, parent: Path) -> bool:
    try:
        path.resolve().relative_to(Path(parent).expanduser().resolve())
    except ValueError:
        return False
    return True
