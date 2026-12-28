"""component_bin: the one place HowlPlane finds and describes other Howl components."""

import json
import math
import os
from pathlib import Path

import pytest

from howlplane.control_plane import component_bin


def _exe(path: Path, body: str = "exit 0") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8")
    path.chmod(0o755)
    return path


def _env(tmp_path: Path, **extra: str) -> dict:
    return {"HOME": str(tmp_path / "home"), "XDG_DATA_HOME": str(tmp_path / "data"), "PATH": str(tmp_path / "path"),
            **extra}


def test_env_var_name():
    assert component_bin.env_var("howlchangeops") == "HOWLCHANGEOPS_BIN"
    assert component_bin.env_var("howlplane-engine") == "HOWLPLANE_ENGINE_BIN"


def test_discovery_order(tmp_path):
    env = _env(tmp_path)
    assert component_bin.resolve("howlframe", env=env) is None

    local = _exe(tmp_path / "home" / ".local" / "bin" / "howlframe")
    assert component_bin.resolve("howlframe", env=env) == str(local)

    release = _exe(tmp_path / "data" / "howl" / "components" / "howlframe" / "releases" / "0.1.0" / "howlframe")
    (tmp_path / "data" / "howl" / "components" / "howlframe" / "current").write_text("0.1.0\n")
    assert component_bin.resolve("howlframe", env=env) == str(release)

    on_path = _exe(tmp_path / "path" / "howlframe")
    assert component_bin.resolve("howlframe", env=env) == str(on_path)

    override = _exe(tmp_path / "custom" / "frame")
    assert component_bin.resolve("howlframe", env={**env, "HOWLFRAME_BIN": str(override)}) == str(override.resolve())


def test_managed_release_through_a_symlink(tmp_path):
    env = _env(tmp_path)
    component = tmp_path / "data" / "howl" / "components" / "howlchangeops"
    release = _exe(component / "releases" / "0.2.0" / "howlchangeops")
    (component / "current").symlink_to(component / "releases" / "0.2.0")
    assert component_bin.resolve("howlchangeops", env=env) == str(component / "current" / "howlchangeops")
    assert release.is_file()


def test_an_explicit_override_that_is_not_executable_is_not_replaced(tmp_path):
    env = _env(tmp_path, HOWLFRAME_BIN=str(tmp_path / "missing"))
    _exe(tmp_path / "path" / "howlframe")
    assert component_bin.resolve("howlframe", env=env) is None


def test_legacy_variable_and_alias(tmp_path):
    env = _env(tmp_path)
    alias = _exe(tmp_path / "path" / "changeops")
    assert component_bin.resolve("howlchangeops", env=env, aliases=("changeops",)) == str(alias)
    legacy = _exe(tmp_path / "legacy" / "co")
    assert component_bin.resolve(
        "howlchangeops", env={**env, "CHANGEOPS_BIN": str(legacy)}, legacy_env=("CHANGEOPS_BIN",)
    ) == str(legacy.resolve())


DESCRIPTOR = {
    "schema": "howl.interop/v1", "component": "howlchangeops", "version": "0.2.0", "exit_codes": {"0": "ok"},
    "commands": [{"path": ["evaluate"], "flags": ["--json"], "json": True}, {"path": [], "flags": ["--version"], "json": False}],
}


def test_describe_reads_and_caches_the_descriptor(tmp_path):
    calls = tmp_path / "calls"
    exe = _exe(tmp_path / "hco", f"echo x >> {calls}\ncat <<'JSON'\n{json.dumps(DESCRIPTOR)}\nJSON")
    first = component_bin.describe(str(exe))
    assert first == DESCRIPTOR
    assert component_bin.describe(str(exe)) == DESCRIPTOR
    assert calls.read_text().count("x") == 1
    assert component_bin.offers(first, ["evaluate"], "--json")
    assert component_bin.offers(first, [], "version")
    assert not component_bin.offers(first, ["evaluate"], "--deadline")
    assert not component_bin.offers(first, ["approve"], "--json")
    assert not component_bin.offers(None, ["evaluate"])


def test_describe_returns_none_for_a_release_without_the_command(tmp_path):
    assert component_bin.describe(str(_exe(tmp_path / "old", "echo usage >&2; exit 1"))) is None
    assert component_bin.describe(str(_exe(tmp_path / "chatty", "echo not json"))) is None
    assert component_bin.describe(str(tmp_path / "absent")) is None


def test_parse_result_checks_schema_and_component():
    envelope = {"schema": "howl.result/v1", "component": "howlchangeops", "command": ["evaluate"],
                "status": "awaiting_human", "data": {}, "error": None}
    assert component_bin.parse_result(json.dumps(envelope), "howlchangeops") == envelope
    assert component_bin.parse_result(json.dumps(envelope), "howlframe") is None
    assert component_bin.parse_result("Decision: ALLOW", "howlchangeops") is None
    assert component_bin.parse_result(json.dumps({**envelope, "schema": "x/v1"}), "howlchangeops") is None


def test_default_environment_is_the_process_environment(tmp_path, monkeypatch):
    exe = _exe(tmp_path / "bin" / "howldream")
    monkeypatch.setenv("HOWLDREAM_BIN", str(exe))
    assert component_bin.resolve("howldream") == str(exe.resolve())
    assert os.environ["HOWLDREAM_BIN"] == str(exe)


@pytest.mark.parametrize("name", ["", ".", "..", "a/b", "a\\b", "a..b", "../evil", "a\x00b"])
def test_managed_release_rejects_invalid_component_names(tmp_path, name):
    env = _env(tmp_path)
    components = tmp_path / "data" / "howl" / "components"
    if name in ("", "."):
        _exe(components / "releases" / "0.1.0")
        (components / "current").write_text("0.1.0\n", encoding="utf-8")
    elif name != ".." and "\x00" not in name:
        components.mkdir(parents=True, exist_ok=True)
        component = (components / name).resolve()
        rel = component / "releases" / "0.1.0"
        rel.mkdir(parents=True, exist_ok=True)
        _exe((rel / name).resolve())
        (component / "current").write_text("0.1.0\n", encoding="utf-8")
    assert component_bin.managed_release(name, env) is None


@pytest.mark.parametrize(
    "payload",
    [
        b"../../evil\n",
        b".\n",
        b"0.1.0/nested\n",
        b"0.1.0\\evil\n",
        b"0.1..0\n",
        b"0.1.0\x00\n",
        b"\n",
        b"\xff\xfe",
    ],
)
def test_managed_release_rejects_unsafe_current_contents(tmp_path, payload):
    env = _env(tmp_path)
    component = tmp_path / "data" / "howl" / "components" / "howlframe"
    releases = component / "releases"
    _exe(component.parent / "evil" / "howlframe")
    _exe(releases / "howlframe")
    _exe(releases / "0.1.0" / "nested" / "howlframe")
    _exe(releases / "0.1.0\\evil" / "howlframe")
    _exe(releases / "0.1..0" / "howlframe")
    (component / "current").write_bytes(payload)
    assert component_bin.managed_release("howlframe", env) is None


def test_managed_release_rejects_absolute_current_path(tmp_path):
    env = _env(tmp_path)
    component = tmp_path / "data" / "howl" / "components" / "howlframe"
    escape = tmp_path / "abs_escape"
    _exe(escape / "howlframe")
    (component / "releases").mkdir(parents=True, exist_ok=True)
    (component / "current").write_text(f"{escape}\n", encoding="utf-8")
    assert component_bin.managed_release("howlframe", env) is None


def test_managed_release_enforces_current_file_size_limit(tmp_path):
    env = _env(tmp_path)
    component = tmp_path / "data" / "howl" / "components" / "howlframe"
    release = _exe(component / "releases" / "0.1.0" / "howlframe")
    current = component / "current"
    current.write_text("0.1.0" + " " * (component_bin.MAX_CURRENT_BYTES - 5), encoding="utf-8")
    assert component_bin.managed_release("howlframe", env) == release.resolve()
    current.write_text("0.1.0" + " " * (component_bin.MAX_CURRENT_BYTES - 4), encoding="utf-8")
    assert component_bin.managed_release("howlframe", env) is None


def test_managed_release_rejects_symlink_and_fifo_current_file(tmp_path):
    env = _env(tmp_path)
    component = tmp_path / "data" / "howl" / "components" / "howlframe"
    _exe(component / "releases" / "0.1.0" / "howlframe")
    ver_file = tmp_path / "ver.txt"
    ver_file.write_text("0.1.0\n", encoding="utf-8")
    current = component / "current"
    current.symlink_to(ver_file)
    assert component_bin.managed_release("howlframe", env) is None
    current.unlink()
    if hasattr(os, "mkfifo"):
        os.mkfifo(current)
        assert component_bin.managed_release("howlframe", env) is None


@pytest.mark.parametrize("layout", ["release_dir_escape", "current_dir_escape", "binary_escape", "release_loop"])
def test_managed_release_enforces_containment(tmp_path, layout):
    env = _env(tmp_path)
    component = tmp_path / "data" / "howl" / "components" / "howlframe"
    releases = component / "releases"
    releases.mkdir(parents=True, exist_ok=True)
    outside = tmp_path / "outside"
    outside_exe = _exe(outside / "howlframe")
    if layout == "release_dir_escape":
        (releases / "0.1.0").symlink_to(outside)
        (component / "current").write_text("0.1.0\n", encoding="utf-8")
    elif layout == "current_dir_escape":
        (component / "current").symlink_to(outside)
    elif layout == "binary_escape":
        rel = releases / "0.1.0"
        rel.mkdir()
        (rel / "howlframe").symlink_to(outside_exe)
        (component / "current").write_text("0.1.0\n", encoding="utf-8")
    else:
        loop = releases / "0.1.0"
        loop.symlink_to(loop)
        (component / "current").write_text("0.1.0\n", encoding="utf-8")
    assert component_bin.managed_release("howlframe", env) is None


@pytest.mark.parametrize("bad_var", ["HOWLFRAME_BIN", "HOWLFRAME_BIN_TILDE", "LEGACY", "XDG_DATA_HOME"])
def test_resolve_handles_nul_bytes_cleanly(tmp_path, bad_var):
    env = _env(tmp_path)
    if bad_var == "HOWLFRAME_BIN":
        _exe(tmp_path / "path" / "howlframe")
        env["HOWLFRAME_BIN"] = f"{tmp_path / 'bin'}\x00"
        assert component_bin.resolve("howlframe", env=env) is None
    elif bad_var == "HOWLFRAME_BIN_TILDE":
        _exe(tmp_path / "path" / "howlframe")
        env["HOWLFRAME_BIN"] = "~\x00"
        assert component_bin.resolve("howlframe", env=env) is None
    elif bad_var == "LEGACY":
        _exe(tmp_path / "path" / "howlframe")
        env["OLD_FRAME_BIN"] = f"{tmp_path / 'legacy'}\x00"
        assert component_bin.resolve("howlframe", env=env, legacy_env=("OLD_FRAME_BIN",)) is None
    else:
        env["XDG_DATA_HOME"] = f"{tmp_path / 'data'}\x00"
        assert component_bin.resolve("howlframe", env=env) is None


@pytest.mark.parametrize(
    "bad_descriptor",
    [
        None,
        [],
        "bad",
        42,
        {"commands": "evaluate"},
        {"commands": {}},
        {"commands": ["not-a-mapping"]},
        {"commands": [{"path": ["evaluate"], "flags": ["--json"]}, "bad"]},
        {"commands": ["bad", {"path": ["evaluate"], "flags": ["--json"]}]},
        {"commands": [{"path": ["evaluate"], "flags": 123}]},
        {"commands": [{"path": ["evaluate"], "flags": "--json"}]},
        {"commands": [{"path": ["evaluate"], "flags": b"--json"}]},
        {"commands": [{"path": ["evaluate"], "flags": None}]},
    ],
)
def test_offers_rejects_malformed_descriptors(bad_descriptor):
    assert component_bin.offers(bad_descriptor, ["evaluate"], "--json") is False
    assert component_bin.offers(bad_descriptor, ["evaluate"]) is False


def test_offers_accepts_tuple_set_and_missing_flags():
    assert component_bin.offers({"commands": [{"path": ["evaluate"], "flags": ("--json",)}]}, ["evaluate"], "json")
    assert component_bin.offers({"commands": [{"path": ["evaluate"], "flags": {"--json"}}]}, ["evaluate"], "--json")
    assert component_bin.offers({"commands": [{"path": ["evaluate"]}]}, ["evaluate"])
    assert not component_bin.offers({"commands": [{"path": ["evaluate"]}]}, ["evaluate"], "--json")


@pytest.mark.parametrize("bad_num", ["NaN", "Infinity", "-Infinity", "1e999"])
def test_parse_result_rejects_non_finite_json(bad_num):
    raw = (
        '{"schema":"howl.result/v1","component":"howlchangeops","status":"ok",'
        f'"data":{{"score":{bad_num}}}}}'
    )
    assert component_bin.parse_result(raw, "howlchangeops") is None


@pytest.mark.parametrize(
    "bad_stdout",
    [
        None,
        42,
        b'{"schema":"howl.result/v1","component":"howlchangeops","status":"ok"}',
        "[" * 100_000,
    ],
)
def test_parse_result_rejects_non_string_and_deep_json(bad_stdout):
    assert component_bin.parse_result(bad_stdout, "howlchangeops") is None


@pytest.mark.parametrize("bad_timeout", [True, False, "5", None, 0, -1, math.nan, math.inf, -math.inf])
def test_describe_rejects_invalid_timeout_before_running(tmp_path, bad_timeout):
    marker = tmp_path / "ran"
    exe = _exe(tmp_path / "hco", f"touch {marker}\necho '{{}}'")
    with pytest.raises(ValueError):
        component_bin.describe(str(exe), timeout=bad_timeout)
    assert not marker.exists()


def test_describe_rejects_nan_nested_and_nul_path(tmp_path):
    nan_exe = _exe(
        tmp_path / "nan_exe",
        'printf \'{"schema":"howl.interop/v1","version":NaN,"commands":[]}\'',
    )
    assert component_bin.describe(str(nan_exe)) is None

    nested = tmp_path / "nested.json"
    nested.write_text("[" * 100_000, encoding="utf-8")
    deep_exe = _exe(tmp_path / "deep_exe", f"cat {nested}")
    assert component_bin.describe(str(deep_exe)) is None

    assert component_bin.describe(f"{nan_exe}\x00") is None
