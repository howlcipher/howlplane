import os
from pathlib import Path
import stat
import tempfile

import pytest

from howlplane.control_plane.atomic_io import (
    atomic_write_json,
    atomic_write_text,
    atomic_write_yaml,
    load_schema_section,
    private_state_path,
    safe_load_json,
    safe_load_text,
    safe_load_yaml,
    write_private_json,
)

POSIX_ONLY = pytest.mark.skipif(os.name != "posix", reason="POSIX file modes only")


def _mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


def _temp_files(directory: Path) -> list[Path]:
    return list(directory.glob(".*.tmp"))


def _wrap_publish(monkeypatch: pytest.MonkeyPatch, attr: str) -> list[dict[str, object]]:
    original = getattr(os, attr)
    observed: list[dict[str, object]] = []

    def wrapper(src, dst, *args, **kwargs):
        src_path = Path(src)
        dst_path = Path(dst)
        observed.append(
            {
                "src": src_path,
                "dst": dst_path,
                "src_mode": _mode(src_path),
                "parent_mode": _mode(dst_path.parent),
            }
        )
        return original(src, dst, *args, **kwargs)

    monkeypatch.setattr(os, attr, wrapper)
    return observed


@pytest.mark.parametrize(
    ("case", "expected_exc"),
    [
        ("encode", UnicodeEncodeError),
        ("fsync", OSError),
        ("replace_oserror", OSError),
        ("replace_interrupt", KeyboardInterrupt),
    ],
)
def test_atomic_write_text_cleans_up_temp_file_on_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    case: str,
    expected_exc: type[BaseException],
):
    target = tmp_path / "state.txt"
    target.write_text("original", encoding="utf-8")
    content = "\ud800" if case == "encode" else "replacement"

    if case == "fsync":
        def fail_fsync(_fd: int) -> None:
            raise OSError("fsync boom")

        monkeypatch.setattr(os, "fsync", fail_fsync)
    elif case == "replace_oserror":
        def fail_replace(_src, _dst) -> None:
            raise OSError("replace boom")

        monkeypatch.setattr(os, "replace", fail_replace)
    elif case == "replace_interrupt":
        def interrupt_replace(_src, _dst) -> None:
            raise KeyboardInterrupt("interrupted")

        monkeypatch.setattr(os, "replace", interrupt_replace)

    with pytest.raises(expected_exc):
        atomic_write_text(target, content)

    assert target.read_text(encoding="utf-8") == "original"
    assert _temp_files(tmp_path) == []


def test_atomic_write_text_create_only_cleans_up_on_link_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    target = tmp_path / "created.txt"

    def fail_link(_src, _dst) -> None:
        raise OSError("link failed")

    monkeypatch.setattr(os, "link", fail_link)

    with pytest.raises(OSError, match="link failed"):
        atomic_write_text(target, "data", create_only=True)

    assert not target.exists()
    assert _temp_files(tmp_path) == []


@POSIX_ONLY
def test_atomic_write_text_uses_exclusive_0600_mkstemp(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    target = tmp_path / "artifact.json"
    real_mkstemp = tempfile.mkstemp
    calls: list[dict[str, object]] = []

    def tracking_mkstemp(*args, **kwargs):
        fd, temp_name = real_mkstemp(*args, **kwargs)
        temp_path = Path(temp_name)
        st = os.fstat(fd)
        calls.append(
            {
                "kwargs": kwargs,
                "parent": temp_path.parent,
                "name": temp_path.name,
                "mode": stat.S_IMODE(st.st_mode),
                "size": st.st_size,
            }
        )
        return fd, temp_name

    monkeypatch.setattr(tempfile, "mkstemp", tracking_mkstemp)

    atomic_write_text(target, "hello")

    assert len(calls) == 1
    call = calls[0]
    assert call["parent"] == tmp_path.resolve()
    assert str(call["name"]).startswith(f".{target.name}.")
    assert str(call["name"]).endswith(".tmp")
    assert call["mode"] == 0o600
    assert call["size"] == 0
    assert call["kwargs"]["prefix"] == f".{target.name}."
    assert call["kwargs"]["suffix"] == ".tmp"
    assert Path(call["kwargs"]["dir"]) == tmp_path.resolve()
    assert _temp_files(tmp_path) == []


@POSIX_ONLY
@pytest.mark.parametrize(
    ("create_only", "publish_fn", "explicit_mode"),
    [
        (False, "replace", 0o640),
        (True, "link", 0o600),
    ],
)
def test_atomic_write_text_applies_mode_before_publication(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    create_only: bool,
    publish_fn: str,
    explicit_mode: int,
):
    target = tmp_path / f"mode_{publish_fn}.txt"
    observed = _wrap_publish(monkeypatch, publish_fn)

    atomic_write_text(target, "payload", create_only=create_only, mode=explicit_mode)

    assert len(observed) == 1
    assert observed[0]["src_mode"] == explicit_mode
    assert _mode(target) == explicit_mode
    assert target.read_text(encoding="utf-8") == "payload"
    assert _temp_files(tmp_path) == []


@POSIX_ONLY
def test_atomic_write_text_default_mode_matches_plain_open(tmp_path: Path):
    plain = tmp_path / "plain.txt"
    with open(plain, "w", encoding="utf-8") as handle:
        handle.write("plain")

    target = tmp_path / "atomic.txt"
    atomic_write_text(target, "atomic")

    assert _mode(target) == _mode(plain)


@pytest.mark.parametrize("use_json", [False, True])
def test_create_only_raises_file_exists_and_cleans_up(tmp_path: Path, use_json: bool):
    target = tmp_path / "existing.dat"
    target.write_text('{"keep": true}', encoding="utf-8")

    with pytest.raises(FileExistsError):
        if use_json:
            atomic_write_json(target, {"keep": False}, create_only=True)
        else:
            atomic_write_text(target, "overwrite", create_only=True)

    assert target.read_text(encoding="utf-8") == '{"keep": true}'
    assert _temp_files(tmp_path) == []


def test_atomic_write_text_through_leaf_symlink_updates_referent(tmp_path: Path):
    referent = tmp_path / "referent.txt"
    referent.write_text("before", encoding="utf-8")
    link = tmp_path / "leaf_link.txt"
    link.symlink_to(referent)

    atomic_write_text(link, "after")

    assert link.is_symlink()
    assert link.resolve() == referent.resolve()
    assert referent.read_text(encoding="utf-8") == "after"


@POSIX_ONLY
@pytest.mark.parametrize("existing_state", [False, True])
def test_write_private_json_enforces_modes_before_replace(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    existing_state: bool,
):
    parent = tmp_path / "private_dir"
    target = parent / "secret.json"
    if existing_state:
        parent.mkdir()
        parent.chmod(0o755)
        target.write_text('{"old": true}', encoding="utf-8")
        target.chmod(0o644)

    observed = _wrap_publish(monkeypatch, "replace")
    payload = {"schema": "test/v1", "ok": True}

    write_private_json(target, payload)

    assert len(observed) == 1
    assert observed[0]["src_mode"] == 0o600
    assert observed[0]["parent_mode"] == 0o700
    assert _mode(parent) == 0o700
    assert _mode(target) == 0o600
    assert safe_load_json(target) == payload
    assert _temp_files(parent) == []


@pytest.mark.parametrize("dangling", [False, True])
def test_write_private_json_refuses_leaf_symlink(tmp_path: Path, dangling: bool):
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    referent = tmp_path / "outside.json"
    if not dangling:
        referent.write_text('{"untouched": true}', encoding="utf-8")

    link = state_dir / "private.json"
    link.symlink_to(referent)

    with pytest.raises(OSError, match="private.json"):
        write_private_json(link, {"secret": 1})

    assert link.is_symlink()
    assert os.readlink(link) == str(referent)
    if dangling:
        assert not referent.exists()
    else:
        assert referent.read_text(encoding="utf-8") == '{"untouched": true}'
    assert _temp_files(state_dir) == []


@POSIX_ONLY
@pytest.mark.parametrize("symlink_kind", ["ancestor", "immediate_parent"])
def test_write_private_json_allows_symlinked_parent_directories(
    tmp_path: Path,
    symlink_kind: str,
):
    if symlink_kind == "ancestor":
        real_root = tmp_path / "var" / "home"
        real_root.mkdir(parents=True)
        link_node = tmp_path / "home"
        link_node.symlink_to(real_root)
        target = link_node / "user" / ".local" / "state" / "howlplane" / "state.json"
        real_parent = real_root / "user" / ".local" / "state" / "howlplane"
    else:
        real_parent = tmp_path / "real_state"
        real_parent.mkdir()
        link_node = tmp_path / "link_state"
        link_node.symlink_to(real_parent)
        target = link_node / "state.json"

    payload = {"schema": "test/v1", "nested": True}
    write_private_json(target, payload)

    assert link_node.is_symlink()
    assert _mode(real_parent) == 0o700
    assert _mode(real_parent / "state.json") == 0o600
    assert safe_load_json(target) == payload
    assert safe_load_json(real_parent / "state.json") == payload


def test_backward_compatible_helpers_round_trip(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    yaml_path = tmp_path / "sample.yaml"
    atomic_write_yaml(yaml_path, {"alpha": 1})
    assert safe_load_yaml(yaml_path) == {"alpha": 1}
    assert "alpha: 1" in safe_load_text(yaml_path)

    override_path = tmp_path / "override.json"
    monkeypatch.setenv("TEST_PRIVATE_OVERRIDE", str(override_path))
    assert private_state_path("TEST_PRIVATE_OVERRIDE", "fallback.json") == override_path

    write_private_json(override_path, {"schema": "demo/v1", "entries": {"a": 1}})
    assert load_schema_section(override_path, "demo/v1", "entries") == {"a": 1}
    assert load_schema_section(override_path, "other/v1", "entries") == {}
