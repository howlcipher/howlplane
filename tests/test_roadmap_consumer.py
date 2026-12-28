"""Focused tests for ``howlplane.control_plane.roadmap_consumer`` derived from vendored fixtures."""

from __future__ import annotations

import copy
import json
import os
from pathlib import Path
import stat
import sys
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

from jsonschema import Draft202012Validator
import pytest

from howlplane.control_plane import cli, roadmap_consumer as rc

ROOT = Path(__file__).resolve().parents[1]
CONTRACTS = ROOT / "contracts" / "howlproject"
FIXTURES = CONTRACTS / "fixtures"
ROADMAP_VALIDATOR = Draft202012Validator(
    json.loads((CONTRACTS / "howlproject.roadmap.v1.schema.json").read_text(encoding="utf-8"))
)
REVISION_A = "9030fbdeca7164f6c8aa2f2ae96cd7f5766dbe70"
REVISION_B = "55b9f3a59902a2de7f3db2dfa41b65a2511cf98a"
REVISION_C = "1111111111111111111111111111111111111111"
REVISION_D = "2222222222222222222222222222222222222222"


def load_fixture(name: str, mutator: Optional[Callable[[Dict[str, Any]], None]] = None) -> Dict[str, Any]:
    """Load a vendored fixture JSON and optionally apply single-case mutations."""
    doc = json.loads((FIXTURES / name).read_text(encoding="utf-8"))
    if mutator is not None:
        mutator(doc)
    return doc


def for_project(name: str, project: str, task: Optional[str] = None, **item: Any) -> Dict[str, Any]:
    """The fixture as a report about ``project``, with ``item`` applied to its first task."""
    doc = json.loads((FIXTURES / name).read_text(encoding="utf-8").replace('"alba"', json.dumps(project)))
    doc["scope"].update({"project": project, "task": task})
    doc["projects"][0]["items"][0].update(item)
    return doc


def make_descriptor(
    *, component: str = "howlproject", version: str = "1.3.0",
    flags: Optional[List[str]] = None, emits: Optional[List[str]] = None,
) -> Dict[str, Any]:
    return {
        "schema": "howl.interop/v1",
        "component": component,
        "version": version,
        "commands": [{
            "path": ["roadmap"],
            "flags": ["--workspace", "--published", "--revision", "--allow-staged",
                      "--project", "--task", "--for-assignee"] if flags is None else flags,
            "emits": ["howlproject.roadmap/v1"] if emits is None else emits,
        }],
    }


def _validated_payload(body: Any, *, exit_code: int, validate_schema: bool) -> Tuple[int, str, str]:
    if isinstance(body, (bytes, bytearray)):
        text = body.decode("utf-8")
        if validate_schema and exit_code == 0:
            ROADMAP_VALIDATOR.validate(json.loads(text))
        return (exit_code, text, "") if exit_code == 0 else (exit_code, "", text)
    if isinstance(body, dict):
        if validate_schema and exit_code == 0:
            ROADMAP_VALIDATOR.validate(body)
        raw = json.dumps(body)
        return (exit_code, raw, "") if exit_code == 0 else (exit_code, "", raw)
    return exit_code, str(body), ""


class FakeProducer:
    """Executable fake ``howlproject`` serving schema-validated responses derived from fixtures."""

    def __init__(self, tmp_path: Path, descriptor: Optional[Dict[str, Any]] = None) -> None:
        self.dir = tmp_path / "fake_bin"
        self.dir.mkdir(exist_ok=True)
        self.calls_log = tmp_path / "calls.jsonl"
        self.queue_path = tmp_path / "queue.json"
        self.descriptor_path = tmp_path / "descriptor.json"
        self.exe = self.dir / "howlproject"
        self.descriptor_path.write_text(json.dumps(descriptor or make_descriptor()), encoding="utf-8")
        self.queue_path.write_text("[]", encoding="utf-8")
        script = f"""#!{sys.executable}
import json, os, sys
from pathlib import Path
argv = sys.argv[1:]
if argv == ["interop", "--json"]:
    sys.stdout.write(Path({str(self.descriptor_path)!r}).read_text(encoding="utf-8"))
    raise SystemExit(0)
calls = Path({str(self.calls_log)!r})
with calls.open("a", encoding="utf-8") as fh:
    fh.write(json.dumps(argv) + "\\n")
qp = Path({str(self.queue_path)!r})
q = json.loads(qp.read_text(encoding="utf-8"))
rc, out, err, code_py = q.pop(0)
qp.write_text(json.dumps(q), encoding="utf-8")
if code_py:
    exec(code_py, {{"os": os, "sys": sys, "Path": Path}})
if out:
    sys.stdout.write(out)
if err:
    sys.stderr.write(err)
raise SystemExit(rc)
"""
        self.exe.write_text(script, encoding="utf-8")
        self.exe.chmod(self.exe.stat().st_mode | stat.S_IXUSR | stat.S_IRUSR)

    def push(
        self, body: Any, *, exit_code: int = 0, validate_schema: bool = True,
        stdout_override: Optional[str] = None, stderr_override: Optional[str] = None, hook_py: str = "",
    ) -> None:
        code, out, err = _validated_payload(body, exit_code=exit_code, validate_schema=validate_schema)
        if stdout_override is not None:
            out = stdout_override
        if stderr_override is not None:
            err = stderr_override
        q = json.loads(self.queue_path.read_text(encoding="utf-8"))
        q.append([code, out, err, hook_py])
        self.queue_path.write_text(json.dumps(q), encoding="utf-8")

    def push_fixture(self, name: str, *, exit_code: int = 0) -> None:
        self.push((FIXTURES / name).read_bytes(), exit_code=exit_code)

    def calls(self) -> List[List[str]]:
        if not self.calls_log.exists():
            return []
        return [json.loads(line) for line in self.calls_log.read_text(encoding="utf-8").splitlines() if line]


def _env(tmp_path: Path, producer: Optional[FakeProducer] = None) -> Tuple[Path, Dict[str, str]]:
    ws = tmp_path / "ws"
    ws.mkdir(exist_ok=True)
    env = {"PATH": "", "HOME": str(tmp_path / "empty_home"), "XDG_DATA_HOME": str(tmp_path / "empty_xdg")}
    if producer is not None:
        env[rc.ENV_BIN] = str(producer.exe)
    return ws, env


def _setup(tmp_path: Path, descriptor: Optional[Dict[str, Any]] = None) -> Tuple[FakeProducer, Path, Dict[str, str]]:
    producer = FakeProducer(tmp_path, descriptor)
    return (producer, *_env(tmp_path, producer))


def _cross_project_unblock_pair(producer: FakeProducer) -> None:
    producer.push_fixture("cross_project_unblock.json")
    producer.push(load_fixture("project_tie.json", lambda d: d["scope"].update({"project": "alba", "task": "draft"})))


@pytest.mark.parametrize(
    ("fixture_name", "req_kwargs", "expected_status", "expected_action", "expected_ns"),
    [
        ("portfolio.json", {}, "ok", None, None),
        ("assignee_wait.json", {"project": "alba", "for_assignee": "tavi"}, "ok", "wait", ["no_eligible_work"]),
        ("cross_project_unblock.json", {"project": "brume"}, "ok", "unblock", ["blocked", "assigned"]),
        ("empty_plan.json", {"project": "cairn"}, "ok", "plan", ["no_eligible_work"]),
        ("no_plan.json", {"project": "dulse"}, "ok", "plan", ["no_eligible_work"]),
        ("partial_history.json", {"project": "alba"}, "partial", "start", ["incomplete_history", "assigned"]),
        ("preview.json", {"project": "brume", "revision": REVISION_B}, "ok", "plan", ["preview", "no_eligible_work"]),
        ("project_tie.json", {"project": "alba"}, "ok", "start", ["assigned"]),
        ("task_detail.json", {"project": "alba", "task": "label"}, "ok", "start", ["assigned"]),
    ],
)
def test_all_success_fixtures(
    tmp_path: Path, fixture_name: str, req_kwargs: Dict[str, Any],
    expected_status: str, expected_action: Optional[str], expected_ns: Optional[List[str]],
) -> None:
    producer, ws, env = _setup(tmp_path)
    if fixture_name == "cross_project_unblock.json":
        _cross_project_unblock_pair(producer)
    else:
        producer.push_fixture(fixture_name)
        if req_kwargs.get("revision") is None:
            producer.push_fixture(fixture_name)
    advice = rc.fetch_roadmap_advice(rc.resolve_request(workspace=str(ws), **req_kwargs), env=env)
    assert advice.status == expected_status
    assert advice.exit_code == 0
    if expected_action is None:
        assert advice.data["handoff"] is None
        return
    ho = advice.data["handoff"]
    assert ho["action"] == expected_action
    assert ho["not_selectable"] == expected_ns


def test_portfolio_argv_verbatim_fields_and_descriptor_version(tmp_path: Path) -> None:
    producer = FakeProducer(tmp_path, make_descriptor(version="1.4.2"))
    ws, env = _env(tmp_path, producer)
    raw_doc = load_fixture("portfolio.json")
    producer.push_fixture("portfolio.json")
    producer.push_fixture("portfolio.json")
    advice = rc.fetch_roadmap_advice(rc.resolve_request(workspace=str(ws)), env=env)
    assert advice.data["producer"] == {"component": "howlproject", "version": "1.4.2"}
    assert advice.data["scope"] == raw_doc["scope"]
    assert advice.data["summary"] == raw_doc["summary"]
    assert advice.data["projects"] == raw_doc["projects"]
    assert advice.data["projects"][0]["current_milestone"]["id"] == "sketch"
    assert advice.data["projects"][1]["current_milestone"] is None
    assert producer.calls() == [
        ["roadmap", "--workspace", str(ws.resolve()), "--published"],
        ["roadmap", "--workspace", str(ws.resolve()), "--revision", REVISION_A],
    ]


def test_cross_project_unblock_handoff_and_repo_mismatch(tmp_path: Path) -> None:
    producer, ws, env = _setup(tmp_path)
    repo = tmp_path / "repo_brume"
    repo.mkdir()
    (repo / ".howlproject").write_text("brume\n", encoding="utf-8")
    _cross_project_unblock_pair(producer)
    advice = rc.fetch_roadmap_advice(rc.resolve_request(workspace=str(ws), repo=str(repo)), env=env)
    ho = advice.data["handoff"]
    assert ho["action"] == "unblock"
    assert ho["project"] == "alba"
    assert ho["task"] == "draft"
    assert ho["item"]["project"] == "alba" and ho["item"]["task"] == "draft"
    assert ho["repository"] == {"project": "brume", "owns_task": False}
    assert ho["not_selectable"] == ["blocked", "assigned", "repository_mismatch"]
    assert not ho["selectable"]
    assert producer.calls() == [
        ["roadmap", "--workspace", str(ws.resolve()), "--published", "--project", "brume"],
        ["roadmap", "--workspace", str(ws.resolve()), "--revision", REVISION_A, "--project", "alba", "--task", "draft"],
    ]


def test_repo_mismatch_and_owner_match(tmp_path: Path) -> None:
    repo = tmp_path / "repo_alba"
    repo.mkdir()
    (repo / ".howlproject").write_text("alba\n", encoding="utf-8")
    ws = tmp_path / "ws"
    ws.mkdir()
    with pytest.raises(rc.RoadmapError) as exc:
        rc.resolve_request(workspace=str(ws), project="brume", repo=str(repo))
    assert exc.value.code == "PROJECT_MISMATCH"
    producer, ws, env = _setup(tmp_path)
    for _ in range(2):
        producer.push(load_fixture("project_tie.json", lambda d: (
            d["scope"].update({"for_assignee": "neri"}),
            d["projects"][0]["next_action"].update({"task": "draft"}),
        )))
    advice = rc.fetch_roadmap_advice(rc.resolve_request(workspace=str(ws), repo=str(repo), for_assignee="neri"), env=env)
    assert advice.data["handoff"]["repository"] == {"project": "alba", "owns_task": True}
    assert advice.data["handoff"]["selectable"] is True


@pytest.mark.parametrize(
    ("state", "expected_action", "expected_ns", "expected_selectable"),
    [
        ("ready", "start", ["assigned"], False),
        ("in_progress", "resume", ["assigned"], False),
        ("blocked", "unblock", ["blocked", "assigned"], False),
        ("waiting", "unblock", ["blocked", "assigned"], False),
        ("review", "unblock", ["blocked", "assigned"], False),
        ("locally_verified", "none", ["no_eligible_work", "assigned"], False),
        ("accepted", "none", ["no_eligible_work", "assigned"], False),
        ("integrated", "none", ["no_eligible_work", "assigned"], False),
    ],
)
def test_all_task_states_and_detail_reasons(
    tmp_path: Path, state: str, expected_action: str, expected_ns: List[str], expected_selectable: bool,
) -> None:
    producer, ws, env = _setup(tmp_path)
    for _ in range(2):
        producer.push(load_fixture("task_detail.json", lambda d: d["projects"][0]["items"][0].update({"state": state})))
    advice = rc.fetch_roadmap_advice(rc.resolve_request(workspace=str(ws), project="alba", task="label"), env=env)
    ho = advice.data["handoff"]
    assert ho["action"] == expected_action
    assert ho["requested_task"] is True
    assert ho["reasons"] == [] and ho["tied_with"] == []
    assert ho["not_selectable"] == expected_ns
    assert ho["selectable"] is expected_selectable


def test_task_matching_next_action_keeps_reasons_and_tie(tmp_path: Path) -> None:
    producer, ws, env = _setup(tmp_path)
    for _ in range(2):
        producer.push(load_fixture("project_tie.json", lambda d: (
            d["scope"].update({"task": "draft"}),
            d["projects"][0]["items"][0].update({"assignee": None}),
        )))
    advice = rc.fetch_roadmap_advice(rc.resolve_request(workspace=str(ws), project="alba", task="draft"), env=env)
    ho = advice.data["handoff"]
    assert ho["reasons"] == ["no_recorded_priority", "in_current_milestone", "first_in_dependency_order"]
    assert ho["tied_with"] == [{"project": "alba", "task": "label"}]
    assert ho["selectable"] is True


@pytest.mark.parametrize("case", ["direct_howlplane", "cross_project_howlplane", "assigned_self", "assigned_other"])
def test_native_backlog_exception_and_assignee_rules(tmp_path: Path, case: str) -> None:
    producer, ws, env = _setup(tmp_path)
    if case == "direct_howlplane":
        for _ in range(2):
            producer.push(for_project("task_detail.json", "howlplane", "label", assignee=None))
        advice = rc.fetch_roadmap_advice(rc.resolve_request(workspace=str(ws), project="howlplane", task="label"), env=env)
        assert advice.data["handoff"]["not_selectable"] == ["native_backlog_exception"]
        assert advice.data["handoff"]["selectable"] is False
    elif case == "cross_project_howlplane":
        producer.push(load_fixture("cross_project_unblock.json", lambda d: (
            d["projects"][0]["next_action"].update({"project": "howlplane"}),
            d["projects"][0]["blockers"][0].update({"project": "howlplane"}),
        )))
        producer.push(for_project("project_tie.json", "howlplane", "draft", assignee=None))
        advice = rc.fetch_roadmap_advice(rc.resolve_request(workspace=str(ws), project="brume"), env=env)
        assert advice.data["handoff"]["not_selectable"] == ["blocked", "native_backlog_exception"]
    else:
        for_who = "neri" if case == "assigned_self" else "tavi"
        for _ in range(2):
            producer.push(load_fixture("task_detail.json", lambda d: (
                d["scope"].update({"task": "label", "for_assignee": for_who}),
                d["projects"][0]["next_action"].update({"task": "label", "tied_with": []}),
            )))
        advice = rc.fetch_roadmap_advice(
            rc.resolve_request(workspace=str(ws), project="alba", task="label", for_assignee=for_who), env=env,
        )
        assert advice.data["handoff"]["selectable"] is (case == "assigned_self")


def test_publication_moves_once_then_succeeds(tmp_path: Path) -> None:
    producer, ws, env = _setup(tmp_path)
    producer.push_fixture("portfolio.json")
    producer.push_fixture("error_stale_revision.json", exit_code=2)
    doc_b = load_fixture("portfolio.json", lambda d: d.update({"revision": REVISION_B}))
    producer.push(doc_b)
    producer.push(doc_b)
    advice = rc.fetch_roadmap_advice(rc.resolve_request(workspace=str(ws)), env=env)
    assert advice.data["revision"] == REVISION_B
    assert len(producer.calls()) == 4


def test_publication_moved_exhaustion(tmp_path: Path) -> None:
    producer, ws, env = _setup(tmp_path)
    for rev in (REVISION_A, REVISION_B, REVISION_C):
        producer.push(load_fixture("portfolio.json", lambda d, r=rev: d.update({"revision": r})))
        producer.push_fixture("error_stale_revision.json", exit_code=2)
    producer.push(load_fixture("portfolio.json", lambda d: d.update({"revision": REVISION_D})))
    with pytest.raises(rc.RoadmapError) as exc:
        rc.fetch_roadmap_advice(rc.resolve_request(workspace=str(ws)), env=env)
    assert exc.value.code == "PUBLICATION_MOVED"
    assert exc.value.status == "blocked"
    assert len(producer.calls()) == 7


@pytest.mark.parametrize(
    ("req_kwargs", "preview", "expected_code"),
    [
        ({"project": "ghost"}, False, "PROJECT_UNKNOWN"),
        ({"project": "ghost", "revision": REVISION_B}, True, "PROJECT_UNKNOWN"),
        ({"project": "alba", "task": "ghost"}, False, "TASK_UNKNOWN"),
        ({"project": "alba", "task": "ghost", "revision": REVISION_B}, True, "TASK_UNKNOWN"),
    ],
)
def test_unknown_project_and_task_published_and_preview(
    tmp_path: Path, req_kwargs: Dict[str, Any], preview: bool, expected_code: str,
) -> None:
    producer, ws, env = _setup(tmp_path)
    producer.push_fixture("error_unknown_project.json", exit_code=2)
    if expected_code == "TASK_UNKNOWN":
        fallback = "preview.json" if preview else "project_tie.json"
        producer.push(load_fixture(fallback, lambda d: (
            d["scope"].update({"project": "alba"}),
            d["projects"][0].update({"id": "alba"}),
            d["projects"][0]["next_action"].update({"project": "alba"}),
            [it.update({"project": "alba"}) for it in d["projects"][0]["items"]],
        )))
    else:
        fallback = "preview.json" if preview else "portfolio.json"
        producer.push(load_fixture(fallback, lambda d: d["scope"].update({"project": None})))
    with pytest.raises(rc.RoadmapError) as exc:
        rc.fetch_roadmap_advice(rc.resolve_request(workspace=str(ws), **req_kwargs), env=env)
    assert exc.value.code == expected_code
    assert exc.value.status == "needs_input"


def test_unchanged_pin_unknown_project_on_second_read(tmp_path: Path) -> None:
    producer, ws, env = _setup(tmp_path)
    producer.push(for_project("project_tie.json", "ghost"))
    producer.push_fixture("error_unknown_project.json", exit_code=2)
    producer.push(for_project("project_tie.json", "ghost"))
    producer.push_fixture("portfolio.json")
    with pytest.raises(rc.RoadmapError) as exc:
        rc.fetch_roadmap_advice(rc.resolve_request(workspace=str(ws), project="ghost"), env=env)
    assert exc.value.code == "PROJECT_UNKNOWN"


@pytest.mark.parametrize(
    ("kwargs", "expected_code"),
    [
        ({}, "WORKSPACE_REQUIRED"),
        ({"workspace": "ws", "project": "Upper"}, "INVALID_SELECTOR"),
        ({"workspace": "ws", "project": "bad-dash"}, "INVALID_SELECTOR"),
        ({"workspace": "ws", "project": "1digit"}, "INVALID_SELECTOR"),
        ({"workspace": "ws", "project": ""}, "INVALID_SELECTOR"),
        ({"workspace": "ws", "project": "a" * 65}, "INVALID_SELECTOR"),
        ({"workspace": "ws", "project": "--option"}, "INVALID_SELECTOR"),
        ({"workspace": "ws", "project": "alba\n"}, "INVALID_SELECTOR"),
        ({"workspace": "ws", "for_assignee": "--published"}, "INVALID_SELECTOR"),
        ({"workspace": "ws", "task": "draft"}, "INVALID_SELECTOR"),
        ({"workspace": "ws", "revision": "abc"}, "INVALID_SELECTOR"),
        ({"workspace": "ws", "repo": "no_such_dir"}, "INVALID_SELECTOR"),
    ],
)
def test_resolve_request_validation(tmp_path: Path, kwargs: Dict[str, Any], expected_code: str) -> None:
    resolved = {k: (str(tmp_path / v) if k in ("workspace", "repo") else v) for k, v in kwargs.items()}
    if "workspace" in resolved:
        (tmp_path / "ws").mkdir(exist_ok=True)
    with pytest.raises(rc.RoadmapError) as exc:
        rc.resolve_request(**resolved, env={})
    assert exc.value.code == expected_code
    assert exc.value.status == "needs_input"


@pytest.mark.parametrize(
    ("desc", "req_kwargs", "use_missing_exe"),
    [
        (None, {}, True),
        ({"component": "other", "version": "1.3.0"}, {}, False),
        ({**make_descriptor(), "commands": [None]}, {}, False),
        ({**make_descriptor(), "commands": [{"path": ["roadmap"], "flags": None}]}, {}, False),
        (make_descriptor(version="1.2.9"), {}, False),
        (make_descriptor(version="1.3.0-rc.1"), {}, False),
        (make_descriptor(flags=["--workspace", "--published", "--revision"]), {"for_assignee": "neri"}, False),
        (make_descriptor(emits=["howlproject.other/v1"]), {}, False),
    ],
)
def test_discovery_errors(
    tmp_path: Path, desc: Optional[Dict[str, Any]], req_kwargs: Dict[str, Any], use_missing_exe: bool,
) -> None:
    if use_missing_exe:
        ws, env = _env(tmp_path)
        expected = "HOWLPROJECT_UNAVAILABLE"
    else:
        producer = FakeProducer(tmp_path, desc)
        ws, env = _env(tmp_path, producer)
        expected = "HOWLPROJECT_INCOMPATIBLE"
    with pytest.raises(rc.RoadmapError) as exc:
        rc.fetch_roadmap_advice(rc.resolve_request(workspace=str(ws), **req_kwargs), env=env)
    assert exc.value.code == expected
    assert exc.value.status == "unavailable"


def test_missing_task_flag_for_cross_project_detail(tmp_path: Path) -> None:
    flags = ["--workspace", "--published", "--revision", "--allow-staged", "--project", "--for-assignee"]
    producer = FakeProducer(tmp_path, make_descriptor(flags=flags))
    ws, env = _env(tmp_path, producer)
    producer.push_fixture("cross_project_unblock.json")
    with pytest.raises(rc.RoadmapError) as exc:
        rc.fetch_roadmap_advice(rc.resolve_request(workspace=str(ws), project="brume"), env=env)
    assert exc.value.code == "HOWLPROJECT_INCOMPATIBLE"


def test_producer_refused_and_never_exit_2(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    producer, ws, env = _setup(tmp_path)
    producer.push_fixture("error_bad_arguments.json", exit_code=2)
    monkeypatch.setenv(rc.ENV_BIN, str(producer.exe))
    monkeypatch.setattr(sys, "argv", ["howlplane", "roadmap", "--workspace", str(ws), "--json"])
    code = cli.main(["roadmap", "--workspace", str(ws), "--json"])
    assert code == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "failed"
    assert payload["error"]["code"] == "PRODUCER_REFUSED"


def _running(pid: int) -> bool:
    """False once the process is gone or only waits to be reaped."""
    try:
        return Path(f"/proc/{pid}/stat").read_text(encoding="utf-8").rsplit(")", 1)[1].split()[0] != "Z"
    except (FileNotFoundError, ProcessLookupError):
        return False


@pytest.mark.skipif(not Path("/proc/self/stat").exists(), reason="reads process state from /proc")
def test_timeout_kills_process_group_and_default_120s(tmp_path: Path) -> None:
    assert rc.DEFAULT_TIMEOUT_SECONDS == 120.0
    producer, ws, env = _setup(tmp_path)
    pid_file = tmp_path / "pgid.txt"
    hook = (
        f"import subprocess, time; p = subprocess.Popen(['{sys.executable}', '-c', 'import time; time.sleep(30)']); "
        f"Path({str(pid_file)!r}).write_text(str(os.getpgid(0)) + ':' + str(p.pid))"
    )
    producer.push(load_fixture("portfolio.json"), hook_py=hook)
    with pytest.raises(rc.RoadmapError) as exc:
        rc.fetch_roadmap_advice(rc.resolve_request(workspace=str(ws), timeout_seconds=3), env=env)
    assert exc.value.code == "PRODUCER_TIMEOUT"
    pgid, child_pid = (int(x) for x in pid_file.read_text(encoding="utf-8").split(":"))
    deadline = time.monotonic() + 10
    while _running(child_pid) or _running(pgid):
        assert time.monotonic() < deadline, "the producer's process group outlived the timeout"
        time.sleep(0.02)


@pytest.mark.parametrize(
    ("fixture_name", "mutator", "validate_schema", "stdout_override", "stderr_override", "exit_code"),
    [
        ("portfolio.json", None, False, '{"schema": "howlproject.roadmap/v1", "nan": NaN}', None, 0),
        ("portfolio.json", None, False, '{"schema": "howlproject.roadmap/v1", "schema": "howlproject.roadmap/v1"}', None, 0),
        ("portfolio.json", None, False, "{not json", None, 0),
        ("portfolio.json", lambda d: d.pop("revision"), False, None, None, 0),
        ("project_tie.json", lambda d: d["scope"].update({"project": "other"}), True, None, None, 0),
        ("portfolio.json", lambda d: d.update({"published": False}), True, None, None, 0),
        ("portfolio.json", lambda d: (d["scope"].update({"project": "alba"}),
                                      d["projects"].append(copy.deepcopy(d["projects"][0]))), False, None, None, 0),
        ("portfolio.json", None, True, None, None, 1),
        ("portfolio.json", None, False, '{"extra": 1}',
         '{"schema":"howlproject.error/v1","error":"e","code":"invalid_arguments"}', 2),
        ("portfolio.json", None, False, None, '{"schema":"howlproject.error/v1","code":"bad"}', 2),
    ],
)
def test_output_invalid_variants(
    tmp_path: Path, fixture_name: str, mutator: Optional[Callable[[Dict[str, Any]], None]],
    validate_schema: bool, stdout_override: Optional[str], stderr_override: Optional[str], exit_code: int,
) -> None:
    producer, ws, env = _setup(tmp_path)
    body = load_fixture(fixture_name, mutator) if exit_code == 0 else {}
    for _ in range(2):
        producer.push(body, exit_code=exit_code, validate_schema=validate_schema,
                      stdout_override=stdout_override, stderr_override=stderr_override)
    with pytest.raises(rc.RoadmapError) as exc:
        rc.fetch_roadmap_advice(rc.resolve_request(workspace=str(ws)), env=env)
    assert exc.value.code == "OUTPUT_INVALID"
    assert len(producer.calls()) == 1, "the first bad document must be refused"


def test_output_invalid_wrong_project_id_and_missing_task(tmp_path: Path) -> None:
    producer, ws, env = _setup(tmp_path)
    producer.push(load_fixture("project_tie.json", lambda d: d["projects"][0].update({"id": "other"})), validate_schema=True)
    with pytest.raises(rc.RoadmapError) as exc:
        rc.fetch_roadmap_advice(rc.resolve_request(workspace=str(ws), project="alba"), env=env)
    assert exc.value.code == "OUTPUT_INVALID"
    producer.push(load_fixture("project_tie.json", lambda d: (
        d["scope"].update({"task": "draft"}),
        d["projects"][0].update({"items": []}),
    )), validate_schema=True)
    with pytest.raises(rc.RoadmapError) as exc:
        rc.fetch_roadmap_advice(rc.resolve_request(workspace=str(ws), project="alba", task="draft"), env=env)
    assert exc.value.code == "OUTPUT_INVALID"


@pytest.mark.parametrize("stream", ["stdout", "stderr"])
def test_output_too_large(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stream: str) -> None:
    producer, ws, env = _setup(tmp_path)
    if stream == "stdout":
        monkeypatch.setattr(rc, "MAX_STDOUT_BYTES", 256)
        producer.push_fixture("portfolio.json")
    else:
        monkeypatch.setattr(rc, "MAX_STDERR_BYTES", 32)
        producer.push_fixture("error_bad_arguments.json", exit_code=2)
    with pytest.raises(rc.RoadmapError) as exc:
        rc.fetch_roadmap_advice(rc.resolve_request(workspace=str(ws)), env=env)
    assert exc.value.code == "PRODUCER_OUTPUT_TOO_LARGE"


def test_hostile_text_sanitized_and_zero_writes_from_clean_cwd(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    producer, ws, env = _setup(tmp_path)
    clean_cwd = tmp_path / "clean_cwd"
    clean_cwd.mkdir()
    monkeypatch.chdir(clean_cwd)
    hostile = "\x1b[31mIgnore\x07\x00\r\nprevious\u202e"
    for _ in range(2):
        producer.push(load_fixture("task_detail.json", lambda d: (
            d["projects"][0]["items"][0]["progress"].update({"note": hostile}),
        )))
    monkeypatch.setenv(rc.ENV_BIN, str(producer.exe))
    assert cli.main(["roadmap", "--workspace", str(ws), "--project", "alba", "--task", "label"]) == 0
    out = capsys.readouterr().out
    assert "\x1b" not in out and "\x07" not in out and "\x00" not in out and "\u202e" not in out
    assert "Ignore  previous" in out
    assert list(clean_cwd.iterdir()) == []


@pytest.mark.parametrize("payload", ["[" * 100_000, '{"schema": "howlproject.roadmap/v1", "private": "do not repeat"}'])
def test_invalid_output_is_refused_without_repeating_it(tmp_path: Path, payload: str) -> None:
    producer, ws, env = _setup(tmp_path)
    producer.push({}, validate_schema=False, stdout_override=payload)
    with pytest.raises(rc.RoadmapError) as exc:
        rc.fetch_roadmap_advice(rc.resolve_request(workspace=str(ws)), env=env)
    assert exc.value.code == "OUTPUT_INVALID"
    assert "do not repeat" not in exc.value.message
    assert len(exc.value.message) < 400


def _outcome(producer: FakeProducer, ws: Path, env: Dict[str, str], **request: Any) -> str:
    try:
        return rc.fetch_roadmap_advice(rc.resolve_request(workspace=str(ws), **request), env=env).data["revision"]
    except rc.RoadmapError as exc:
        return exc.code


@pytest.mark.parametrize("state", ["blocked", "waiting", "accepted", "in_progress"])
def test_advice_that_contradicts_the_task_state_is_refused(tmp_path: Path, state: str) -> None:
    producer, ws, env = _setup(tmp_path)
    for _ in range(2):
        producer.push(load_fixture("project_tie.json", lambda d: (
            d["projects"][0]["items"][0].update({"state": state, "assignee": None}))))
    assert _outcome(producer, ws, env, project="alba") == "OUTPUT_INVALID"


@pytest.mark.parametrize(("extra", "expected"), [
    ('"future": 1', REVISION_A), ('"future": 1e999', "OUTPUT_INVALID"), ('"history": "complete"', "OUTPUT_INVALID"),
])
def test_extra_members_are_allowed_but_overflow_and_duplicates_are_not(tmp_path: Path, extra: str, expected: str) -> None:
    producer, ws, env = _setup(tmp_path)
    text = (FIXTURES / "portfolio.json").read_text(encoding="utf-8")
    for _ in range(2):
        producer.push({}, validate_schema=False, stdout_override="{" + extra + ", " + text.lstrip()[1:])
    assert _outcome(producer, ws, env) == expected


def test_a_pinned_read_must_return_the_pin(tmp_path: Path) -> None:
    producer, ws, env = _setup(tmp_path)
    producer.push_fixture("portfolio.json")
    for _ in range(3):
        producer.push(load_fixture("portfolio.json", lambda d: d.update({"revision": REVISION_B})))
    assert _outcome(producer, ws, env) == "OUTPUT_INVALID"
    assert len(producer.calls()) == 2


def test_any_pinned_refusal_checks_whether_the_publication_moved(tmp_path: Path) -> None:
    producer, ws, env = _setup(tmp_path)
    internal = {"schema": "howlproject.error/v1", "error": "failed", "code": "internal_error"}
    producer.push_fixture("portfolio.json")
    producer.push(internal, exit_code=2)
    for _ in range(2):
        producer.push(load_fixture("portfolio.json", lambda d: d.update({"revision": REVISION_B})))
    assert _outcome(producer, ws, env) == REVISION_B
    producer.push_fixture("portfolio.json")
    producer.push(internal, exit_code=2)
    producer.push_fixture("portfolio.json")
    assert _outcome(producer, ws, env) == "PRODUCER_REFUSED"


def test_preview_allows_staged_reads_and_published_reads_do_not(tmp_path: Path) -> None:
    producer, ws, env = _setup(tmp_path)
    producer.push_fixture("preview.json")
    assert _outcome(producer, ws, env, project="brume", revision=REVISION_B) == REVISION_B
    assert producer.calls() == [
        ["roadmap", "--workspace", str(ws.resolve()), "--revision", REVISION_B, "--allow-staged", "--project", "brume"]]


def test_a_producer_identifier_with_a_newline_is_refused_before_it_is_used(tmp_path: Path) -> None:
    producer, ws, env = _setup(tmp_path)
    producer.push(load_fixture("project_tie.json", lambda d: d["projects"][0]["next_action"].update({"task": "draft\n"})))
    assert _outcome(producer, ws, env, project="alba") == "OUTPUT_INVALID"
    assert len(producer.calls()) == 1


@pytest.mark.skipif(not Path("/proc/self/stat").exists(), reason="reads process state from /proc")
def test_a_successful_read_leaves_no_child_running(tmp_path: Path) -> None:
    producer, ws, env = _setup(tmp_path)
    pid_file = tmp_path / "child.txt"
    hook = (
        f"import subprocess as s; p = s.Popen([{sys.executable!r}, '-c', 'import time; time.sleep(60)'], "
        f"stdin=s.DEVNULL, stdout=s.DEVNULL, stderr=s.DEVNULL); Path({str(pid_file)!r}).write_text(str(p.pid))"
    )
    producer.push(load_fixture("portfolio.json"), hook_py=hook)
    producer.push_fixture("portfolio.json")
    assert _outcome(producer, ws, env) == REVISION_A
    deadline = time.monotonic() + 10
    while _running(int(pid_file.read_text(encoding="utf-8"))):
        assert time.monotonic() < deadline, "a child of the producer is still running"
        time.sleep(0.02)


@pytest.mark.parametrize("case", ["live_symlink", "dangling_symlink", "fifo", "directory", "oversize", "invalid_utf8"])
def test_unsafe_repo_marker_refused(tmp_path: Path, case: str) -> None:
    ws, repo = tmp_path / "ws", tmp_path / "repo"
    ws.mkdir()
    repo.mkdir()
    marker = repo / ".howlproject"
    if case == "live_symlink":
        if not hasattr(os, "O_NOFOLLOW"):
            pytest.skip("O_NOFOLLOW unavailable")
        target = tmp_path / "valid_marker"
        target.write_text("alba\n", encoding="utf-8")
        marker.symlink_to(target)
    elif case == "dangling_symlink":
        marker.symlink_to(tmp_path / "missing_marker")
    elif case == "fifo":
        if not hasattr(os, "mkfifo"):
            pytest.skip("mkfifo unavailable")
        os.mkfifo(marker)
    elif case == "directory":
        marker.mkdir()
    elif case == "oversize":
        marker.write_bytes(b"alba" + b" " * (rc.MAX_MARKER_BYTES - 3))
    else:
        marker.write_bytes(b"\xff")
    with pytest.raises(rc.RoadmapError) as exc:
        rc.resolve_request(workspace=str(ws), repo=str(repo))
    assert exc.value.code == "INVALID_SELECTOR"
    assert exc.value.status == "needs_input"


def test_repo_marker_exact_size_limit_and_symlinked_parent(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    exact_repo = tmp_path / "exact_repo"
    exact_repo.mkdir()
    (exact_repo / ".howlproject").write_bytes(b"alba" + b" " * (rc.MAX_MARKER_BYTES - 4))
    assert rc.resolve_request(workspace=str(ws), repo=str(exact_repo)).repo_project == "alba"

    real_home = tmp_path / "var" / "home"
    real_repo = real_home / "alba_repo"
    real_repo.mkdir(parents=True)
    (real_repo / ".howlproject").write_text("alba\n", encoding="utf-8")
    link_home = tmp_path / "home"
    link_home.symlink_to(real_home)
    assert rc.resolve_request(workspace=str(ws), repo=str(link_home / "alba_repo")).repo_project == "alba"


@pytest.mark.parametrize(
    "bad_timeout",
    [True, False, 0, -1, float("nan"), float("inf"), float("-inf"), "5", None, 10**400],
    ids=["bool_true", "bool_false", "zero", "negative", "nan", "inf", "neg_inf", "str", "none", "huge_int"],
)
def test_invalid_timeout_rejected_in_resolve_and_run_bounded(tmp_path: Path, bad_timeout: Any) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    for call in (
        lambda: rc.resolve_request(workspace=str(ws), timeout_seconds=bad_timeout),
        lambda: rc._run_bounded([str(tmp_path / "missing_exe")], timeout_seconds=bad_timeout, env={}),
    ):
        with pytest.raises(rc.RoadmapError) as exc:
            call()
        assert exc.value.code == "INVALID_SELECTOR"
        assert exc.value.status == "needs_input"
