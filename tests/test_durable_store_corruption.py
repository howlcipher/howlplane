import logging
import os
import stat
from datetime import datetime, timezone

import pytest

from howlplane.control_plane import durable_store
from howlplane.control_plane.durable_store import (
    ArtifactIdentityError,
    DurableObjectStore,
)


def _make_store(tmp_path, *, dedup_field=None, read_only=False):
    return DurableObjectStore(
        tmp_path / "store",
        factory=lambda d: d,
        dedup_field=dedup_field,
        read_only=read_only,
    )


def _collect_list_all(store):
    seen = []
    objs = store.list_all(on_corrupt=lambda p, q, e: seen.append((p.name, q, e)))
    return objs, seen


def test_list_all_quarantines_corrupt_files_and_keeps_good(tmp_path, caplog):
    store = DurableObjectStore(tmp_path, factory=lambda d: d)
    store.save("good", {"a": 1})
    (tmp_path / "empty.json").write_text("", encoding="utf-8")
    (tmp_path / "bad.json").write_text("{oops", encoding="utf-8")
    seen = []
    with caplog.at_level(logging.WARNING):
        objs = store.list_all(on_corrupt=lambda p, q, e: seen.append((p.name, q)))
    assert objs == [{"a": 1}]
    assert sorted(n for n, _ in seen) == ["bad.json", "empty.json"]
    assert all(q is not None and q.exists() for _, q in seen)
    assert not (tmp_path / "bad.json").exists()
    assert (list(tmp_path.glob("bad.json.corrupt-*"))[0]).read_text() == "{oops"
    assert "skipping unreadable" in caplog.text
    # second pass is clean and the API without callback still works
    assert store.list_all() == [{"a": 1}]


def test_list_all_skips_factory_failures(tmp_path):
    def factory(d):
        return d["k"]
    store = DurableObjectStore(tmp_path, factory=factory)
    store.save("ok", {"k": 1})
    store.save("nok", {"z": 1})
    assert store.list_all() == [1]
    assert list(tmp_path.glob("nok.json.corrupt-*"))


def test_read_only_store_blocks_writes_and_preserves_corruption(tmp_path):
    from howlplane.control_plane.durable_store import DurableObjectStore

    path = tmp_path / "observer"
    reader = DurableObjectStore(path, lambda data: data, read_only=True)
    assert reader.list_all() == []
    assert not path.exists()
    with pytest.raises(PermissionError):
        reader.save("one", {"value": 1})
    assert not path.exists()
    path.mkdir()
    broken = path / "broken.json"
    broken.write_bytes(b"{broken")
    before = broken.stat().st_mtime_ns
    assert reader.list_all() == []
    assert list(path.iterdir()) == [broken]
    assert broken.read_bytes() == b"{broken"
    assert broken.stat().st_mtime_ns == before
    with pytest.raises(PermissionError):
        reader.quarantine(broken)


def test_symlink_refused_by_load_and_exists(tmp_path):
    store = _make_store(tmp_path)
    outside = tmp_path / "outside.json"
    outside.write_text('{"secret": 1}', encoding="utf-8")
    (store.base_dir / "linked.json").symlink_to(outside)
    (store.base_dir / "dangling.json").symlink_to(tmp_path / "missing.json")

    assert store.exists("linked") is False
    assert store.exists("dangling") is False
    with pytest.raises(OSError):
        store.load("linked")
    with pytest.raises(OSError):
        store.load("dangling")
    with pytest.raises(FileNotFoundError):
        store.load("absent")
    assert outside.read_text(encoding="utf-8") == '{"secret": 1}'


@pytest.mark.parametrize("target_kind", ["external", "dangling"])
@pytest.mark.parametrize("create_only", [False, True])
@pytest.mark.parametrize("dedup_field", [None, "fp"])
def test_symlink_refused_by_save(tmp_path, target_kind, create_only, dedup_field):
    store = _make_store(tmp_path, dedup_field=dedup_field)
    outside = tmp_path / "outside.json"
    if target_kind == "external":
        outside.write_bytes(b'{"fp": "old"}')
    link = store.base_dir / "item.json"
    link.symlink_to(outside)

    with pytest.raises(OSError):
        store.save("item", {"fp": "new"}, create_only=create_only)

    assert link.is_symlink()
    assert link.readlink() == outside
    if target_kind == "external":
        assert outside.read_bytes() == b'{"fp": "old"}'
    else:
        assert not outside.exists()


def test_list_all_quarantines_symlink_without_touching_target(tmp_path):
    store = _make_store(tmp_path)
    store.save("good", {"ok": True})
    outside = tmp_path / "outside.json"
    outside.write_bytes(b'{"secret": 42}')
    link = store.base_dir / "escape.json"
    link.symlink_to(outside)

    objs, seen = _collect_list_all(store)

    assert objs == [{"ok": True}]
    assert len(seen) == 1
    name, moved, err = seen[0]
    assert name == "escape.json"
    assert moved is not None and moved.is_symlink()
    assert isinstance(err, OSError)
    assert not link.is_symlink() and not link.exists()
    assert outside.read_bytes() == b'{"secret": 42}'


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="os.mkfifo unavailable")
def test_fifo_rejected_without_blocking(tmp_path):
    store = _make_store(tmp_path)
    store.save("good", {"ok": True})
    fifo = store.base_dir / "pipe.json"
    os.mkfifo(fifo)

    assert store.exists("pipe") is False
    with pytest.raises(OSError):
        store.load("pipe")

    objs, seen = _collect_list_all(store)
    assert objs == [{"ok": True}]
    assert len(seen) == 1
    name, moved, err = seen[0]
    assert name == "pipe.json"
    assert moved is not None and stat.S_ISFIFO(moved.lstat().st_mode)
    assert isinstance(err, OSError)


@pytest.mark.parametrize("payload", ["[]", '"x"', "1", "null"])
def test_non_dict_json_rejected_on_load_and_replaced_in_dedup_save(tmp_path, payload):
    store = _make_store(tmp_path, dedup_field="fp")
    target = store.base_dir / "item.json"
    target.write_text(payload, encoding="utf-8")

    with pytest.raises(ValueError):
        store.load("item")

    saved = store.save("item", {"fp": "v1", "ok": True})
    assert saved == target
    assert store.load("item") == {"fp": "v1", "ok": True}
    assert store.save("item", {"fp": "v1", "ok": True}) == target
    with pytest.raises(FileExistsError):
        store.save("item", {"fp": "v2", "ok": True})


@pytest.mark.parametrize(
    "raw_json",
    [
        '{"v": NaN}',
        '{"v": Infinity}',
        '{"v": -Infinity}',
        '{"v": 1e309}',
        '{"v": -1e309}',
        '{"nested": {"vals": [1.5, 1e309]}}',
    ],
)
def test_strict_json_rejects_non_finite_values(tmp_path, raw_json):
    store = _make_store(tmp_path)
    (store.base_dir / "bad.json").write_text(raw_json, encoding="utf-8")

    with pytest.raises(ValueError):
        store.load("bad")


def test_load_converts_recursion_error_to_value_error(tmp_path, monkeypatch):
    store = _make_store(tmp_path)
    (store.base_dir / "deep.json").write_text('{"ok": 1}', encoding="utf-8")

    def _boom(*args, **kwargs):
        raise RecursionError("too deep")

    monkeypatch.setattr(durable_store.json, "loads", _boom)
    with pytest.raises(ValueError):
        store.load("deep")


def test_loader_enforces_exact_byte_limit(tmp_path):
    exact = tmp_path / "exact.json"
    payload = b'{"k":"12345"}'
    exact.write_bytes(payload)

    assert durable_store._load_regular_json(exact, max_bytes=len(payload)) == {"k": "12345"}
    with pytest.raises(OSError):
        durable_store._load_regular_json(exact, max_bytes=len(payload) - 1)


def test_dedup_save_refuses_oversized_existing_file(tmp_path):
    store = _make_store(tmp_path, dedup_field="fp")
    big = store.base_dir / "huge.json"
    with open(big, "wb") as handle:
        handle.truncate(durable_store.MAX_OBJECT_BYTES + 1)

    with pytest.raises(OSError):
        store.save("huge", {"fp": "new"})

    assert big.stat().st_size == durable_store.MAX_OBJECT_BYTES + 1


def test_quarantine_rejects_paths_outside_store(tmp_path):
    store = _make_store(tmp_path)
    outside = tmp_path / "outside.json"
    outside.write_text("out", encoding="utf-8")
    nested = store.base_dir / "sub" / "nested.json"
    nested.parent.mkdir()
    nested.write_text("in", encoding="utf-8")
    escape = store.base_dir / "escape.json"
    escape.write_text("stay", encoding="utf-8")

    for bad_path in (
        outside,
        nested,
        store.base_dir / ".." / "outside.json",
        store.base_dir / "sub" / ".." / "escape.json",
    ):
        with pytest.raises(ArtifactIdentityError):
            store.quarantine(bad_path)

    assert outside.read_text(encoding="utf-8") == "out"
    assert nested.read_text(encoding="utf-8") == "in"
    assert escape.read_text(encoding="utf-8") == "stay"


def test_quarantine_avoids_colliding_with_existing_or_dangling_targets(tmp_path, monkeypatch):
    store = _make_store(tmp_path)

    class _FixedDatetime:
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 1, 2, 3, 4, 5, 678901, tzinfo=timezone.utc)

    monkeypatch.setattr(durable_store, "datetime", _FixedDatetime)
    stamp = "20260102T030405678901Z"
    source = store.base_dir / "bad.json"
    source.write_bytes(b"{bad")
    first = store.base_dir / f"bad.json.corrupt-{stamp}"
    first.write_bytes(b"keep-first")
    second = store.base_dir / f"bad.json.corrupt-{stamp}-1"
    second.symlink_to(tmp_path / "nowhere")

    moved = store.quarantine(source)

    assert moved == store.base_dir / f"bad.json.corrupt-{stamp}-2"
    assert moved.read_bytes() == b"{bad"
    assert not source.exists()
    assert first.read_bytes() == b"keep-first"
    assert second.is_symlink() and not second.exists()
