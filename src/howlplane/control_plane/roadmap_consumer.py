"""Read-only consumer for HowlProject's ``howlproject.roadmap/v1`` contract."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import json
import math
import os
from pathlib import Path
import re
import selectors
import signal
import stat
import subprocess  # nosec B404 - fixed argv lists, no shell
import sys
import time
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple
import unicodedata

from jsonschema import Draft202012Validator, ValidationError, validators
from howlplane.control_plane import component_bin, resources

ENV_BIN, ENV_WORKSPACE, PRODUCER_COMPONENT = "HOWLPROJECT_BIN", "HOWLPROJECT_WORKSPACE", "howlproject"
MIN_PRODUCER_VERSION = (1, 3, 0)
PRODUCER_SCHEMA, PRODUCER_ERROR_SCHEMA, ADVICE_SCHEMA, RESULT_SCHEMA = (
    "howlproject.roadmap/v1", "howlproject.error/v1", "howlplane.roadmap_advice/v1", component_bin.RESULT_SCHEMA,
)
ROADMAP_SCHEMA_FILE, ERROR_SCHEMA_FILE = "howlproject.roadmap.v1.schema.json", "howlproject.error.v1.schema.json"
DISCOVERY_TIMEOUT_SECONDS = 15.0
DEFAULT_TIMEOUT_SECONDS, MAX_STDOUT_BYTES, MAX_STDERR_BYTES, MAX_PIN_ATTEMPTS = 120.0, 16 * 1024 * 1024, 64 * 1024, 3
MAX_MARKER_BYTES = 4096
IDENTIFIER_RE, REVISION_RE = re.compile(r"^[a-z][a-z0-9_]{0,63}$"), re.compile(r"^(?:[0-9a-f]{40}|[0-9a-f]{64})$")
_SEMVER_RE = re.compile(r"^([0-9]+)\.([0-9]+)\.([0-9]+)(?:-([0-9A-Za-z.-]+))?(?:\+[0-9A-Za-z.-]+)?$")
_ANSI_RE = re.compile(r"(?:\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b[@-_])")
TASK_STATE_TO_ACTION: Dict[str, str] = {
    "ready": "start", "in_progress": "resume", "blocked": "unblock", "waiting": "unblock",
    "review": "unblock", "locally_verified": "none", "accepted": "none", "integrated": "none",
}
NOT_SELECTABLE_CODES = (
    "preview", "incomplete_history", "no_eligible_work", "blocked",
    "assigned", "repository_mismatch", "native_backlog_exception",
)
ERROR_STATUS_BY_CODE: Dict[str, str] = {
    "WORKSPACE_REQUIRED": "needs_input", "INVALID_SELECTOR": "needs_input", "PROJECT_MISMATCH": "needs_input",
    "PROJECT_UNKNOWN": "needs_input", "TASK_UNKNOWN": "needs_input", "HOWLPROJECT_UNAVAILABLE": "unavailable",
    "HOWLPROJECT_INCOMPATIBLE": "unavailable", "PUBLICATION_MOVED": "blocked", "PRODUCER_REFUSED": "failed",
    "PRODUCER_TIMEOUT": "failed", "PRODUCER_OUTPUT_TOO_LARGE": "failed", "OUTPUT_INVALID": "failed",
}
_VALIDATORS: Dict[str, Any] = {}


def _whole_pattern(_validator: Any, pattern: str, value: Any, _schema: Any) -> Any:
    """Match to the true end. Python's ``$`` would also accept a trailing newline."""
    if isinstance(value, str) and re.fullmatch(pattern, value) is None:
        yield ValidationError("does not match the pattern")


_Validator = validators.extend(Draft202012Validator, {"pattern": _whole_pattern})


class RoadmapError(Exception):
    """Typed failure mapped onto ``howl.result/v1`` error status and code."""
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code, self.message, self.status = code, message, ERROR_STATUS_BY_CODE[code]


class _ProducerError(Exception):
    def __init__(self, code: str, message: str) -> None:
        self.code, self.message = code, message


@dataclass(frozen=True)
class RoadmapRequest:
    """Validated inputs for a single ``howlplane roadmap`` query."""
    workspace: str
    project: Optional[str] = None
    task: Optional[str] = None
    for_assignee: Optional[str] = None
    repo_project: Optional[str] = None
    revision: Optional[str] = None
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS


@dataclass(frozen=True)
class RoadmapAdvice:
    """Typed response produced by ``fetch_roadmap_advice``."""
    status: str
    exit_code: int
    data: Dict[str, Any]

    def envelope(self) -> Dict[str, Any]:
        return result_envelope(self.status, data=self.data)


def result_envelope(status: str, *, data: Any = None, error: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    """Build a ``howl.result/v1`` envelope for ``howlplane roadmap``."""
    return {"schema": RESULT_SCHEMA, "component": "howlplane", "command": ["roadmap"],
            "status": status, "data": data, "error": error}


def sanitize_text(value: Any) -> str:
    """Render untrusted producer text as single-line data without control characters."""
    if value is None:
        return ""
    return "".join(
        " " if ch in ("\r", "\n", "\t") else ch for ch in _ANSI_RE.sub("", str(value))
        if ch in ("\r", "\n", "\t") or not unicodedata.category(ch).startswith("C")
    )


def _check_id(value: Any, flag: str) -> str:
    if not isinstance(value, str) or not IDENTIFIER_RE.fullmatch(value):
        raise RoadmapError("INVALID_SELECTOR", f"{flag} must match {IDENTIFIER_RE.pattern}, got {value!r}.")
    return value


def _check_timeout(value: Any) -> float:
    try:
        if not isinstance(value, bool) and isinstance(value, (int, float)) and math.isfinite(value) and value > 0:
            return float(value)
    except OverflowError:  # an int too large for a float
        pass
    raise RoadmapError("INVALID_SELECTOR", "timeout_seconds must be a positive finite number.")


def _read_repo_project(repo_path: str) -> str:
    if not isinstance(repo_path, str) or not repo_path.strip() or "\x00" in repo_path:
        raise RoadmapError("INVALID_SELECTOR", "--repo must be a non-empty directory path.")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        root = Path(repo_path).expanduser().resolve()
        fd = os.open(root / ".howlproject", flags)
        try:
            regular = stat.S_ISREG(os.fstat(fd).st_mode)
            raw = os.read(fd, MAX_MARKER_BYTES + 1) if regular else b""
        finally:
            os.close(fd)
        if not regular or len(raw) > MAX_MARKER_BYTES:
            raise RoadmapError(
                "INVALID_SELECTOR", f"--repo {repo_path!r} needs a regular .howlproject of at most {MAX_MARKER_BYTES} bytes.")
        return _check_id(raw.decode("utf-8").strip(), ".howlproject")
    except (OSError, RuntimeError, UnicodeDecodeError) as exc:
        raise RoadmapError("INVALID_SELECTOR", f"Could not read --repo {repo_path!r}: {exc}") from None


def resolve_request(
    *, workspace: Optional[str] = None, project: Optional[str] = None, task: Optional[str] = None,
    for_assignee: Optional[str] = None, repo: Optional[str] = None, revision: Optional[str] = None,
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS, env: Optional[Mapping[str, str]] = None,
) -> RoadmapRequest:
    """Validate selectors and workspace before launching any subprocess."""
    for flag, val in (("--project", project), ("--task", task), ("--for-assignee", for_assignee)):
        if val is not None:
            _check_id(val, flag)
    if revision is not None and (not isinstance(revision, str) or not REVISION_RE.fullmatch(revision)):
        raise RoadmapError("INVALID_SELECTOR", "--revision must be a full lowercase commit SHA (40 or 64 hex chars).")
    repo_project = _read_repo_project(repo) if repo is not None else None
    if repo_project is not None and project is not None and project != repo_project:
        raise RoadmapError("PROJECT_MISMATCH", f"--project {project!r} mismatches .howlproject ({repo_project!r}).")
    project = repo_project if project is None else project
    if task is not None and project is None:
        raise RoadmapError("INVALID_SELECTOR", "--task requires --project (or --repo with .howlproject).")
    raw_ws = workspace if workspace is not None else (os.environ if env is None else env).get(ENV_WORKSPACE)
    if not isinstance(raw_ws, str) or not raw_ws.strip() or "\x00" in raw_ws:
        raise RoadmapError("WORKSPACE_REQUIRED", f"Pass --workspace PATH or set {ENV_WORKSPACE}.")
    try:
        abs_ws = str(Path(raw_ws).expanduser().resolve())
    except (OSError, RuntimeError) as exc:
        raise RoadmapError("INVALID_SELECTOR", f"Could not resolve workspace {raw_ws!r}: {exc}") from None
    return RoadmapRequest(abs_ws, project, task, for_assignee, repo_project, revision, _check_timeout(timeout_seconds))


def _describe(exe: str, env: Mapping[str, str]) -> Optional[Dict[str, Any]]:
    """Read the descriptor under the same limits as a roadmap read, or None if it is malformed."""
    rc, stdout_b, _ = _run_bounded([exe, "interop", "--json"], timeout_seconds=DISCOVERY_TIMEOUT_SECONDS, env=env)
    try:
        desc = _strict_json(stdout_b)
    except (ValueError, RecursionError):
        return None
    if rc != 0 or not isinstance(desc, dict) or desc.get("schema") != component_bin.INTEROP_SCHEMA:
        return None
    commands = desc.get("commands")
    well_formed = isinstance(commands, list) and all(
        isinstance(c, dict) and isinstance(c.get("path"), list) and isinstance(c.get("flags", []), list) for c in commands)
    return desc if well_formed else None


def _discover_producer(request: RoadmapRequest, env: Mapping[str, str]) -> Tuple[str, Dict[str, Any]]:
    exe = component_bin.resolve(PRODUCER_COMPONENT, env=env)
    if exe is None:
        raise RoadmapError("HOWLPROJECT_UNAVAILABLE", f"howlproject not found via {ENV_BIN}, PATH, or releases.")
    desc = _describe(exe, env)
    if desc is None or desc.get("component") != PRODUCER_COMPONENT:
        raise RoadmapError("HOWLPROJECT_INCOMPATIBLE", f"{exe} lacks a valid {PRODUCER_COMPONENT} descriptor.")
    raw_ver = desc.get("version")
    m = _SEMVER_RE.fullmatch(raw_ver.strip()) if isinstance(raw_ver, str) else None
    core = (int(m.group(1)), int(m.group(2)), int(m.group(3))) if m else (0, 0, 0)
    if not m or core < MIN_PRODUCER_VERSION or (core == MIN_PRODUCER_VERSION and m.group(4) is not None):
        raise RoadmapError("HOWLPROJECT_INCOMPATIBLE", f"howlproject {raw_ver!r} is older than 1.3.0.")
    needed = ["--workspace"] + (["--revision", "--allow-staged"] if request.revision else ["--published", "--revision"]) + [
        f for f, v in (("--project", request.project), ("--task", request.task), ("--for-assignee", request.for_assignee))
        if v is not None]
    if not component_bin.offers(desc, ["roadmap"], *needed):
        raise RoadmapError("HOWLPROJECT_INCOMPATIBLE", f"{exe} lacks `roadmap` flags: {', '.join(needed)}.")
    emits = next((c.get("emits") for c in desc.get("commands", [])
                  if isinstance(c, Mapping) and c.get("path") == ["roadmap"]), None)
    if not isinstance(emits, list) or PRODUCER_SCHEMA not in emits:
        raise RoadmapError("HOWLPROJECT_INCOMPATIBLE", f"{exe} `roadmap` does not emit {PRODUCER_SCHEMA}.")
    return exe, desc


def _end_group(pgid: int) -> None:
    try:
        os.killpg(pgid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass


def _kill_wait(proc: subprocess.Popen[bytes], use_group: bool) -> None:
    if use_group:
        _end_group(proc.pid)
    else:
        proc.kill()
    proc.wait()


def _drain_streams(sel: selectors.BaseSelector, proc: subprocess.Popen[bytes], grp: bool,
                   deadline: float, timeout_s: float) -> Tuple[bytes, bytes]:
    chunks: Dict[str, List[bytes]] = {"stdout": [], "stderr": []}
    sizes, limits = {"stdout": 0, "stderr": 0}, {"stdout": MAX_STDOUT_BYTES, "stderr": MAX_STDERR_BYTES}
    while sel.get_map():
        rem = deadline - time.monotonic()
        events = sel.select(timeout=max(0.0, rem)) if rem > 0 else []
        if rem <= 0 or (not events and time.monotonic() >= deadline):
            _kill_wait(proc, grp)
            raise RoadmapError("PRODUCER_TIMEOUT", f"howlproject timed out after {timeout_s:.1f}s.")
        for key, _ in events:
            try:
                chunk = os.read(key.fd, 65536)
            except BlockingIOError:
                continue
            if not chunk:
                sel.unregister(key.fileobj)
                continue
            lbl = key.data
            sizes[lbl] += len(chunk)
            if sizes[lbl] > limits[lbl]:
                _kill_wait(proc, grp)
                raise RoadmapError("PRODUCER_OUTPUT_TOO_LARGE", f"{lbl} exceeded {limits[lbl]} bytes.")
            chunks[lbl].append(chunk)
    return b"".join(chunks["stdout"]), b"".join(chunks["stderr"])


def _run_bounded(argv: List[str], *, timeout_seconds: float, env: Mapping[str, str]) -> Tuple[int, bytes, bytes]:
    timeout_seconds = _check_timeout(timeout_seconds)
    grp = os.name == "posix"
    try:
        proc = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                env=dict(env), start_new_session=grp)  # nosec B603 - validated argv list, no shell
    except OSError as exc:
        raise RoadmapError("HOWLPROJECT_UNAVAILABLE", f"Could not execute {argv[0]}: {exc}") from None
    assert proc.stdout is not None and proc.stderr is not None
    sel, deadline = selectors.DefaultSelector(), time.monotonic() + timeout_seconds
    try:
        for stream, label in ((proc.stdout, "stdout"), (proc.stderr, "stderr")):
            os.set_blocking(stream.fileno(), False)
            sel.register(stream, selectors.EVENT_READ, data=label)
        stdout_b, stderr_b = _drain_streams(sel, proc, grp, deadline, timeout_seconds)
        rc = proc.wait(timeout=max(0.0, deadline - time.monotonic()))
    except subprocess.TimeoutExpired:
        _kill_wait(proc, grp)
        raise RoadmapError("PRODUCER_TIMEOUT", f"howlproject timed out after {timeout_seconds:.1f}s.") from None
    except BaseException:
        if proc.poll() is None:
            _kill_wait(proc, grp)
        raise
    finally:
        if grp:
            _end_group(proc.pid)
        for h in (sel, proc.stdout, proc.stderr):
            h.close()
    return rc, stdout_b, stderr_b


def _no_dups(pairs: List[Tuple[str, Any]]) -> Dict[str, Any]:
    obj: Dict[str, Any] = {}
    for k, v in pairs:
        if k in obj:
            raise ValueError(f"Duplicate JSON key: {k!r}")
        obj[k] = v
    return obj


def _finite(text: str) -> float:
    value = float(text)
    if not math.isfinite(value):
        raise ValueError(f"{text[:40]} is out of range")
    return value


def _not_json(constant: str) -> Any:
    raise ValueError(f"{constant} is not JSON")


def _strict_json(raw: bytes) -> Any:
    return json.loads(raw.decode("utf-8"), parse_constant=_not_json, parse_float=_finite, object_pairs_hook=_no_dups)


def _parse_and_validate(raw: bytes, schema_file: str, stream_name: str, schema_id: str) -> Any:
    if schema_file not in _VALIDATORS:
        schema = json.loads(resources.data_file("contracts", "howlproject", schema_file).read_text(encoding="utf-8"))
        _VALIDATORS[schema_file] = _Validator(schema)
    try:
        doc = _strict_json(raw)
        _VALIDATORS[schema_file].validate(doc)
        return doc
    except ValidationError as exc:
        # The default text quotes the whole document. Name only the failing field and rule.
        detail = f"{exc.json_path} fails {exc.validator}"
    except (ValueError, RecursionError) as exc:
        detail = sanitize_text(exc)[:200]
    raise RoadmapError("OUTPUT_INVALID", f"Invalid {schema_id} on {stream_name}: {detail}")


def _find_item(items: Sequence[Dict[str, Any]], project_id: str, task_id: Optional[str]) -> Optional[Dict[str, Any]]:
    return None if task_id is None else next((i for i in items if i["project"] == project_id and i["task"] == task_id), None)


def _check_doc(doc: Dict[str, Any], project: Optional[str], task: Optional[str],
               for_assignee: Optional[str], revision: Optional[str], expect_published: bool) -> None:
    sc = doc["scope"]
    if (sc["project"], sc["task"], sc["for_assignee"]) != (project, task, for_assignee):
        raise RoadmapError("OUTPUT_INVALID", "Producer scope does not match request.")
    if revision is not None and doc["revision"] != revision:
        raise RoadmapError("OUTPUT_INVALID", f"Producer revision {doc['revision']!r} != {revision!r}.")
    if expect_published and doc["published"] is not True:
        raise RoadmapError("OUTPUT_INVALID", "Expected published=true for non-preview read.")
    if project is not None:
        projs = doc["projects"]
        if len(projs) != 1 or projs[0]["id"] != project:
            raise RoadmapError("OUTPUT_INVALID", f"Expected single project entry for {project!r}.")
        if task is not None and _find_item(projs[0]["items"], project, task) is None:
            raise RoadmapError("OUTPUT_INVALID", f"Detail item ({project!r}, {task!r}) missing from output.")


def _read_one(
    exe: str, req: RoadmapRequest, *, env: Mapping[str, str],
    revision: Optional[str] = None, allow_staged: bool = False, project: Optional[str] = None, task: Optional[str] = None,
) -> Dict[str, Any]:
    """Run one ``howlproject roadmap`` call; validate JSON, schema, and request match."""
    argv = [exe, "roadmap", "--workspace", req.workspace] + (["--published"] if revision is None else ["--revision", revision])
    if revision is not None and allow_staged:
        argv.append("--allow-staged")
    for flag, val in (("--project", project), ("--task", task), ("--for-assignee", req.for_assignee)):
        if val is not None:
            argv.extend([flag, val])
    rc, stdout_b, stderr_b = _run_bounded(argv, timeout_seconds=req.timeout_seconds, env=env)
    if rc != 0:
        if rc != 2 or stdout_b.strip():
            raise RoadmapError("OUTPUT_INVALID", f"howlproject exited {rc} outside howlproject.error/v1.")
        err = _parse_and_validate(stderr_b, ERROR_SCHEMA_FILE, "stderr", PRODUCER_ERROR_SCHEMA)
        raise _ProducerError(err["code"], err["error"])
    doc = _parse_and_validate(stdout_b, ROADMAP_SCHEMA_FILE, "stdout", PRODUCER_SCHEMA)
    _check_doc(doc, project, task, req.for_assignee, revision, revision is None or not allow_staged)
    return doc


def _refused(err: _ProducerError) -> RoadmapError:
    return RoadmapError("PRODUCER_REFUSED", f"howlproject refused ({err.code}); producer says: {sanitize_text(err.message)}")


def _resolve_unknown(
    exe: str, req: RoadmapRequest, refusal: _ProducerError, *, env: Mapping[str, str], rev: Optional[str], staged: bool,
) -> RoadmapError:
    if not req.project:
        return _refused(refusal)
    if req.task:
        try:
            proj = _read_one(exe, req, env=env, revision=rev, allow_staged=staged, project=req.project)
        except _ProducerError as exc:
            if exc.code != "invalid_snapshot":
                return _refused(exc)
        else:
            if _find_item(proj["projects"][0]["items"], req.project, req.task) is None:
                return RoadmapError("TASK_UNKNOWN", f"Task {req.task!r} was not found in {req.project!r}.")
            return _refused(refusal)
    try:
        port = _read_one(exe, req, env=env, revision=rev, allow_staged=staged)
    except _ProducerError as exc:
        return _refused(exc)
    if req.project not in {p["id"] for p in port["projects"]}:
        return RoadmapError("PROJECT_UNKNOWN", f"Project {req.project!r} was not found in the roadmap.")
    return _refused(refusal)


def _read_or_resolve(exe: str, req: RoadmapRequest, *, env: Mapping[str, str],
                     rev: Optional[str], staged: bool) -> Dict[str, Any]:
    try:
        return _read_one(exe, req, env=env, revision=rev, allow_staged=staged, project=req.project, task=req.task)
    except _ProducerError as exc:
        if exc.code == "invalid_snapshot":
            raise _resolve_unknown(exe, req, exc, env=env, rev=rev, staged=staged) from None
        raise _refused(exc) from None


def _resolve_item(exe: str, desc: Mapping[str, Any], req: RoadmapRequest, doc: Dict[str, Any],
                  *, env: Mapping[str, str], rev: str, staged: bool) -> Optional[Dict[str, Any]]:
    if req.project is None:
        return None
    proj = doc["projects"][0]
    if req.task is not None:
        return _find_item(proj["items"], req.project, req.task)
    na, t = proj["next_action"], proj["next_action"].get("task")
    if t and (na["project"] != req.project or not _find_item(proj["items"], req.project, t)):
        if not component_bin.offers(desc, ["roadmap"], "--task"):
            raise RoadmapError("HOWLPROJECT_INCOMPATIBLE", f"{exe} lacks `roadmap --task` for detail lookup.")
        detail = _read_one(exe, req, env=env, revision=rev, allow_staged=staged, project=na["project"], task=t)
        return _find_item(detail["projects"][0]["items"], na["project"], t)
    return _find_item(proj["items"], req.project, t)


def _read_published(exe: str, desc: Mapping[str, Any], req: RoadmapRequest,
                    *, env: Mapping[str, str]) -> Tuple[Dict[str, Any], Optional[Dict[str, Any]]]:
    doc1 = _read_or_resolve(exe, req, env=env, rev=None, staged=False)
    for attempt in range(1, MAX_PIN_ATTEMPTS + 1):
        pin = doc1["revision"]
        try:
            proj = doc1["projects"][0] if req.project and req.task is None else None
            na = proj["next_action"] if proj else {}
            nt = na.get("task")
            need = bool(proj and nt and (na["project"] != req.project or not _find_item(proj["items"], req.project, nt)))
            doc = doc1 if need else _read_one(exe, req, env=env, revision=pin, project=req.project, task=req.task)
            return doc, _resolve_item(exe, desc, req, doc, env=env, rev=pin, staged=False)
        except _ProducerError as exc:
            next_doc = _read_or_resolve(exe, req, env=env, rev=None, staged=False)
            if next_doc["revision"] == pin and exc.code != "invalid_snapshot":
                raise _refused(exc) from None
            if next_doc["revision"] == pin:
                raise _resolve_unknown(exe, req, exc, env=env, rev=pin, staged=False) from None
            if attempt == MAX_PIN_ATTEMPTS:
                raise RoadmapError("PUBLICATION_MOVED", f"Published roadmap moved {MAX_PIN_ATTEMPTS} times.") from None
            doc1 = next_doc
    raise RoadmapError("PUBLICATION_MOVED", "Published roadmap moved repeatedly.")


def _build_handoff(doc: Dict[str, Any], item: Optional[Dict[str, Any]], req: RoadmapRequest) -> Optional[Dict[str, Any]]:
    if req.project is None:
        return None
    proj, na = doc["projects"][0], doc["projects"][0]["next_action"]
    if req.task is not None:
        assert item is not None
        act, hp, ht, ttl = TASK_STATE_TO_ACTION[item["state"]], item["project"], item["task"], item["title"]
        same = (na["project"], na.get("task")) == (hp, ht)
        reasons, tied = (list(na["reasons"]), list(na["tied_with"])) if same else ([], [])
    else:
        act, hp, ht, ttl, reasons, tied = (
            na["action"], na["project"], na["task"], na["title"], list(na["reasons"]), list(na["tied_with"]))
        if act in ("start", "resume") and (item is None or TASK_STATE_TO_ACTION[item["state"]] != act):
            raise RoadmapError("OUTPUT_INVALID", f"Producer advises {act}, but the task's own state does not allow it.")
    ip, has_task = (item["project"] if item is not None else hp), (ht is not None or item is not None)
    repo = {"project": req.repo_project, "owns_task": bool(has_task and ip == req.repo_project)} if req.repo_project else None
    not_sel = [c for cond, c in (
        (not doc["published"], "preview"), (doc["history"] == "partial", "incomplete_history"),
        (act in ("wait", "plan", "none"), "no_eligible_work"), (act == "unblock", "blocked"),
        (item is not None and item["assignee"] is not None and item["assignee"] != req.for_assignee, "assigned"),
        (req.repo_project is not None and ip != req.repo_project, "repository_mismatch"),
        (has_task and ip == "howlplane", "native_backlog_exception"),
    ) if cond]
    return {"action": act, "project": hp, "task": ht, "title": ttl, "reasons": reasons, "tied_with": tied,
            "requested_task": req.task is not None, "item": item, "blockers": proj["blockers"], "repository": repo,
            "selectable": act in ("start", "resume") and not not_sel, "not_selectable": not_sel}


def fetch_roadmap_advice(request: RoadmapRequest, *, env: Optional[Mapping[str, str]] = None) -> RoadmapAdvice:
    """Discover ``howlproject``, read pinned roadmap JSON, and return ``RoadmapAdvice``."""
    env_map = os.environ if env is None else env
    exe, desc = _discover_producer(request, env_map)
    if request.revision is None:
        doc, item = _read_published(exe, desc, request, env=env_map)
    else:
        doc = _read_or_resolve(exe, request, env=env_map, rev=request.revision, staged=True)
        try:
            item = _resolve_item(exe, desc, request, doc, env=env_map, rev=request.revision, staged=True)
        except _ProducerError as exc:
            raise _refused(exc) from None
    return RoadmapAdvice(status="partial" if doc["history"] == "partial" else "ok", exit_code=0, data={
        "schema": ADVICE_SCHEMA, "producer": {"component": PRODUCER_COMPONENT, "version": desc["version"]},
        "workspace": doc["workspace"], "revision": doc["revision"], "published": doc["published"], "history": doc["history"],
        "advisory_only": True, "execution_authority": "not_granted", "scope": doc["scope"], "summary": doc["summary"],
        "projects": doc["projects"], "handoff": _build_handoff(doc, item, request)})


def render_text(advice: RoadmapAdvice) -> str:
    """Render short human-readable roadmap advice with control characters removed."""
    d, sc = advice.data, advice.data["scope"]
    parts = [f"project={sanitize_text(sc['project']) or 'all'}"] + [
        f"{k}={sanitize_text(sc[k])}" for k in ("task", "for_assignee") if sc.get(k)]
    lines = [f"Roadmap ({', '.join(parts)})", f"Workspace: {sanitize_text(d['workspace'])}",
             f"Revision: {d['revision']} ({'published' if d['published'] else 'preview'})",
             f"History: {d['history']}", "Advisory only: yes (execution authority: not_granted)"]
    ho = d.get("handoff")
    if ho is None:
        return "\n".join(lines + [f"Projects ({len(d['projects'])}):"] + [
            f"  - {sanitize_text(p['id'])}: {sanitize_text(p['title'])} "
            f"[ms: {sanitize_text(p['current_milestone']['id']) if isinstance(p['current_milestone'], dict) else 'none'}] "
            f"next={p['next_action']['action']}"
            + (f" {sanitize_text(p['next_action']['task'])}" if p["next_action"].get("task") else "")
            for p in d["projects"]])
    ns = f" ({', '.join(ho['not_selectable'])})" if ho["not_selectable"] else ""
    lines += ["Handoff:", f"  Action: {ho['action']}", f"  Project: {sanitize_text(ho['project'])}",
              f"  Task: {sanitize_text(ho['task']) or 'none'}", f"  Title: {sanitize_text(ho['title']) or 'none'}",
              f"  Selectable: {'yes' if ho['selectable'] else 'no'}{ns}"]
    if ho["reasons"]:
        lines.append("  Reasons: " + "; ".join(sanitize_text(r) for r in ho["reasons"]))
    if ho["tied_with"]:
        tied = ", ".join(f"{sanitize_text(t['project'])}/{sanitize_text(t['task'])}" for t in ho["tied_with"])
        lines.append(f"  Tied with: {tied}")
    prog = ho["item"].get("progress") if isinstance(ho.get("item"), dict) else None
    if isinstance(prog, dict) and prog.get("note"):
        lines.append(f"  Note: {sanitize_text(prog['note'])}")
    if ho["blockers"]:
        lines += ["  Blockers:"] + [
            f"    - {sanitize_text(b['project'])}/{sanitize_text(b['task'])}: {sanitize_text(b['title'])} "
            f"({b['reason']})" + (f" - {sanitize_text(b['note'])}" if b.get("note") else "") for b in ho["blockers"]]
    return "\n".join(lines)


def command(args: argparse.Namespace) -> int:
    """Execute ``howlplane roadmap`` and never return exit code 2."""
    as_json = bool(getattr(args, "json", False))
    try:
        advice = fetch_roadmap_advice(resolve_request(**{
            k: getattr(args, k, None) for k in ("workspace", "project", "task", "for_assignee", "repo", "revision")}))
    except RoadmapError as err:
        if as_json:
            print(json.dumps(result_envelope(err.status, error={"code": err.code, "message": err.message}), indent=2))
        else:
            print(f"error [{err.code}]: {sanitize_text(err.message)}", file=sys.stderr)
        return 1
    print(json.dumps(advice.envelope(), indent=2) if as_json else render_text(advice))
    return advice.exit_code


def add_parser(subparsers: Any, common_parser: Any) -> None:
    """Register ``howlplane roadmap`` under ``subparsers``."""
    p = subparsers.add_parser("roadmap", parents=[common_parser], help="Read advisory roadmap and next-action handoff")
    p.add_argument("--workspace", metavar="PATH", default=None, help="HowlProject workspace path")
    p.add_argument("--project", metavar="ID", default=None, help="Project identifier")
    p.add_argument("--task", metavar="ID", default=None, help="Task identifier (requires --project)")
    p.add_argument("--for-assignee", metavar="ID", default=None, help="Filter for assignee ID")
    p.add_argument("--revision", metavar="SHA", default=None, help="Preview a lowercase commit SHA (uses --allow-staged)")
    p.add_argument("--json", action="store_true", help="Print a howl.result/v1 JSON envelope")
