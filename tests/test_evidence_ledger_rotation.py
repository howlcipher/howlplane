"""The evidence ledger rotates into compressed archives without losing or duplicating history."""

import gzip
import json
import logging
import math
import multiprocessing
import os
import shutil

import pytest

from howlplane.control_plane import evidence_ledger
from howlplane.control_plane.evidence_ledger import (
    EvidenceCorruptionError,
    EvidenceEntry,
    EvidenceLedger,
)

pytestmark = [
    pytest.mark.unit,
    pytest.mark.skipif(evidence_ledger.fcntl is None, reason="rotation needs POSIX flock"),
]

# A few entries cross this, so short tests rotate several times.
SMALL = 2000


def _ledger(tmp_path, rotate_bytes=SMALL) -> EvidenceLedger:
    return EvidenceLedger(str(tmp_path / "ledger.jsonl"), rotate_bytes=rotate_bytes)


def _append(ledger, count, task_id="T1"):
    ids = []
    for _ in range(count):
        entry = EvidenceEntry(task_id=task_id, agent_id="a", action="task_created")
        ledger.append_entry(entry)
        ids.append(entry.entry_id)
    return ids


def _archives(directory):
    return sorted(p.name for p in directory.glob("ledger.jsonl.*.gz"))


def test_crossing_the_threshold_archives_the_active_file_and_keeps_every_entry_in_order(tmp_path):
    ledger = _ledger(tmp_path)
    ids = _append(ledger, 30)

    assert len(_archives(tmp_path)) >= 2
    assert not ledger.ledger_file.exists() or ledger.ledger_file.stat().st_size < SMALL
    assert [e.entry_id for e in ledger.list_all_entries()] == ids
    entries, diagnostics = ledger.read_entries(strict=True)
    assert [e.entry_id for e in entries] == ids and diagnostics == []
    assert [e.entry_id for e in ledger.get_task_entries("T1")] == ids


def test_an_archive_holds_exactly_the_bytes_that_were_rotated(tmp_path):
    ledger = _ledger(tmp_path, rotate_bytes=0)
    _append(ledger, 3)
    original = ledger.ledger_file.read_bytes()

    archive = ledger.rotate()

    assert archive is not None and gzip.decompress(archive.read_bytes()) == original
    assert not ledger.ledger_file.exists()
    assert not list(tmp_path.glob("ledger.jsonl.*Z")), "the staged copy must be removed"


def test_below_the_threshold_or_with_rotation_disabled_nothing_is_archived(tmp_path):
    _append(_ledger(tmp_path / "large", rotate_bytes=10**6), 30)
    _append(_ledger(tmp_path / "off", rotate_bytes=0), 30)

    assert not list(tmp_path.rglob("*.gz"))


def test_appending_and_reading_leave_nothing_beside_the_ledger(tmp_path):
    ledger = _ledger(tmp_path, rotate_bytes=10**6)
    _append(ledger, 3)
    ledger.read_entries()
    ledger.segment_files()

    assert sorted(p.name for p in tmp_path.iterdir()) == ["ledger.jsonl"]


def test_rotating_a_missing_or_empty_ledger_creates_no_archive(tmp_path):
    ledger = _ledger(tmp_path)
    assert ledger.rotate() is None
    ledger.ledger_file.touch()
    assert ledger.rotate() is None
    assert _archives(tmp_path) == []


@pytest.mark.parametrize("bad_value", [-1, True, False, 1.5, "10", None])
def test_invalid_rotate_bytes_is_rejected(tmp_path, bad_value):
    with pytest.raises(ValueError):
        _ledger(tmp_path, rotate_bytes=bad_value)


def test_a_new_archive_sorts_after_existing_ones_even_if_the_clock_went_back(tmp_path):
    ledger = _ledger(tmp_path, rotate_bytes=0)
    future = tmp_path / "ledger.jsonl.29991231T235959999999Z.gz"
    future.write_bytes(gzip.compress(b""))
    _append(ledger, 1)

    archive = ledger.rotate()

    assert _archives(tmp_path) == [future.name, archive.name]


def test_a_segment_staged_before_a_crash_is_read_and_then_compressed(tmp_path):
    ledger = _ledger(tmp_path, rotate_bytes=0)
    first = _append(ledger, 2)
    staged = tmp_path / "ledger.jsonl.20260101T000000000000Z"
    os.replace(ledger.ledger_file, staged)  # the crash came right after the rename
    second = _append(ledger, 1)

    assert [e.entry_id for e in ledger.list_all_entries()] == first + second

    ledger.rotate()

    assert not staged.exists() and (tmp_path / (staged.name + ".gz")).exists()
    assert [e.entry_id for e in ledger.list_all_entries()] == first + second


def test_a_crash_after_compressing_never_duplicates_entries(tmp_path):
    ledger = _ledger(tmp_path, rotate_bytes=0)
    ids = _append(ledger, 2)
    staged = tmp_path / "ledger.jsonl.20260101T000000000000Z"
    data = ledger.ledger_file.read_bytes()
    os.replace(ledger.ledger_file, staged)
    # The archive landed but the staged copy was not removed yet.
    (tmp_path / (staged.name + ".gz")).write_bytes(gzip.compress(data))
    # A different rotation died while writing its archive.
    torn = tmp_path / "ledger.jsonl.20260102T000000000000Z.gz.partial"
    torn.write_bytes(b"torn")

    assert [e.entry_id for e in ledger.list_all_entries()] == ids

    ids += _append(ledger, 1)
    ledger.rotate()

    assert not staged.exists() and not torn.exists()
    assert [e.entry_id for e in ledger.list_all_entries()] == ids


def test_a_corrupt_line_in_an_archive_is_reported_with_its_segment(tmp_path):
    ledger = _ledger(tmp_path, rotate_bytes=0)
    _append(ledger, 1)
    with open(ledger.ledger_file, "a", encoding="utf-8") as f:
        f.write("{not json\n")
    archive = ledger.rotate()
    _append(ledger, 1)

    entries, diagnostics = ledger.read_entries()

    assert len(entries) == 2
    assert [(d.source, d.line_number, d.kind) for d in diagnostics] == [(archive.name, 2, "malformed")]


def test_every_file_a_rotating_ledger_leaves_is_recognised_as_a_ledger_file(tmp_path):
    ledger = _ledger(tmp_path)
    _append(ledger, 30)
    (tmp_path / "ledger.jsonl.20260102T000000000000Z").write_bytes(b"")
    (tmp_path / "ledger.jsonl.20260103T000000000000Z.gz.partial").write_bytes(b"")

    owned = sorted(p.name for p in tmp_path.iterdir())

    assert any(name.endswith(".gz") for name in owned)
    assert [name for name in owned if not evidence_ledger.is_ledger_file(name)] == []
    for name in ("ledger.json", "src/app.py", "ledger.jsonl.bak", "ledger.jsonl.lock", "notes.jsonl.txt"):
        assert not evidence_ledger.is_ledger_file(name)


def test_a_failed_rotation_is_logged_and_the_append_still_succeeds(tmp_path, monkeypatch, caplog):
    ledger = _ledger(tmp_path)

    def fail(staged):
        raise OSError("disk full")

    monkeypatch.setattr(ledger, "_compress", fail)
    with caplog.at_level(logging.ERROR, logger=evidence_ledger.__name__):
        ids = _append(ledger, 30)

    assert "could not rotate" in caplog.text
    assert [e.entry_id for e in ledger.list_all_entries()] == ids


def _append_from_another_process(path, task_id, count):
    ledger = EvidenceLedger(path, rotate_bytes=SMALL)
    for _ in range(count):
        ledger.append_entry(EvidenceEntry(task_id=task_id, agent_id="a", action="task_created"))


def test_concurrent_writers_lose_and_duplicate_nothing_across_rotations(tmp_path):
    path = str(tmp_path / "ledger.jsonl")
    context = multiprocessing.get_context("forkserver")
    workers = [
        context.Process(target=_append_from_another_process, args=(path, f"W{i}", 40)) for i in range(4)
    ]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join(timeout=120)

    assert [worker.exitcode for worker in workers] == [0, 0, 0, 0]
    entries, _ = EvidenceLedger(path, rotate_bytes=SMALL).read_entries(strict=True)
    ids = [e.entry_id for e in entries]
    assert len(ids) == 160 and len(set(ids)) == 160
    for i in range(4):
        stamps = [e.timestamp for e in entries if e.task_id == f"W{i}"]
        assert len(stamps) == 40 and stamps == sorted(stamps), "each writer's entries stay in its order"
    assert len(_archives(tmp_path)) >= 2


def test_files_the_ledger_creates_are_owner_only(tmp_path):
    """Task history and findings are private: new active files and archives are 0600."""
    import stat

    from howlplane.control_plane.evidence_ledger import EvidenceEntry, EvidenceLedger

    path = tmp_path / "ledger.jsonl"
    ledger = EvidenceLedger(str(path), rotate_bytes=0)
    ledger.append_entry(EvidenceEntry(task_id="T-1", agent_id="test", action="task_created"))
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    archive = ledger.rotate()
    if archive is not None:  # rotation needs flock
        assert stat.S_IMODE(archive.stat().st_mode) == 0o600


def test_an_existing_ledger_keeps_its_mode(tmp_path):
    import stat

    from howlplane.control_plane.evidence_ledger import EvidenceEntry, EvidenceLedger

    path = tmp_path / "ledger.jsonl"
    path.write_text("")
    path.chmod(0o640)
    EvidenceLedger(str(path), rotate_bytes=0).append_entry(EvidenceEntry(task_id="T-1", agent_id="test", action="task_created"))
    assert stat.S_IMODE(path.stat().st_mode) == 0o640


_UNSAFE_KINDS = ("symlink", "dangling", "fifo", "directory")


def _plant(path, kind, outside):
    """Creates an unsafe filesystem entry at ``path`` and returns its outside target."""
    outside.mkdir(parents=True, exist_ok=True)
    target = outside / "target.txt"
    if kind == "symlink":
        target.write_text("untouched\n", encoding="utf-8")
        path.symlink_to(target)
    elif kind == "dangling":
        path.symlink_to(target)
    elif kind == "fifo":
        os.mkfifo(path)
    elif kind == "directory":
        path.mkdir()
    else:
        raise ValueError(f"unknown kind: {kind}")
    return target


@pytest.mark.parametrize("kind", _UNSAFE_KINDS)
def test_append_refuses_unsafe_ledger_paths(tmp_path, kind):
    ledger = _ledger(tmp_path / "run", rotate_bytes=0)
    target = _plant(ledger.ledger_file, kind, tmp_path / "outside")

    with pytest.raises(OSError):
        _append(ledger, 1)

    if kind == "symlink":
        assert target.read_text(encoding="utf-8") == "untouched\n"
    elif kind == "dangling":
        assert not target.exists()


def test_append_to_fifo_with_open_reader_raises_and_writes_nothing(tmp_path):
    ledger = _ledger(tmp_path / "run", rotate_bytes=0)
    os.mkfifo(ledger.ledger_file)
    reader_fd = os.open(ledger.ledger_file, os.O_RDONLY | os.O_NONBLOCK)
    try:
        with pytest.raises(OSError):
            _append(ledger, 1)
        assert os.read(reader_fd, 4096) == b""
    finally:
        os.close(reader_fd)


@pytest.mark.parametrize("kind", _UNSAFE_KINDS)
def test_rotate_refuses_unsafe_active_path(tmp_path, kind):
    run_dir = tmp_path / "run"
    ledger = _ledger(run_dir, rotate_bytes=0)
    _plant(ledger.ledger_file, kind, tmp_path / "outside")

    with pytest.raises(OSError):
        ledger.rotate()

    assert os.path.lexists(ledger.ledger_file)
    assert _archives(run_dir) == []


@pytest.mark.parametrize("kind", _UNSAFE_KINDS)
@pytest.mark.parametrize(
    "segment_name",
    [
        "ledger.jsonl",
        "ledger.jsonl.20260101T000000000000Z",
        "ledger.jsonl.20260101T000000000000Z.gz",
    ],
)
def test_reads_refuse_unsafe_segments(tmp_path, kind, segment_name):
    run_dir = tmp_path / "run"
    ledger = _ledger(run_dir, rotate_bytes=0)
    _plant(run_dir / segment_name, kind, tmp_path / "outside")

    with pytest.raises(OSError):
        ledger.read_entries()
    with pytest.raises(OSError):
        ledger.list_all_entries()


@pytest.mark.parametrize("kind", ("symlink", "fifo"))
def test_compress_refuses_unsafe_staged_file_without_creating_partial(tmp_path, kind):
    run_dir = tmp_path / "run"
    ledger = _ledger(run_dir, rotate_bytes=0)
    staged = run_dir / "ledger.jsonl.20260101T000000000000Z"
    _plant(staged, kind, tmp_path / "outside")

    with pytest.raises(OSError):
        ledger._compress(staged)

    assert not os.path.lexists(run_dir / (staged.name + ".gz.partial"))
    assert not os.path.lexists(run_dir / (staged.name + ".gz"))


def _stage_entries(tmp_path, count):
    run_dir = tmp_path / "run"
    ledger = _ledger(run_dir, rotate_bytes=0)
    ids = _append(ledger, count)
    staged = run_dir / "ledger.jsonl.20260101T000000000000Z"
    os.replace(ledger.ledger_file, staged)
    return run_dir, ledger, staged, ids


def test_compress_refuses_preexisting_partial_symlink(tmp_path):
    run_dir, ledger, staged, _ = _stage_entries(tmp_path, 1)
    partial = run_dir / (staged.name + ".gz.partial")
    target = _plant(partial, "symlink", tmp_path / "outside")

    with pytest.raises(FileExistsError):
        ledger._compress(staged)

    assert partial.is_symlink()
    assert target.read_text(encoding="utf-8") == "untouched\n"
    assert staged.exists()


def test_compress_failure_removes_partial_and_retry_recovers_entries(tmp_path, monkeypatch):
    run_dir, ledger, staged, ids = _stage_entries(tmp_path, 3)
    partial = run_dir / (staged.name + ".gz.partial")
    real_copy = shutil.copyfileobj

    def boom(src, dst, length=0):
        raise OSError("disk full")

    monkeypatch.setattr(evidence_ledger.shutil, "copyfileobj", boom)
    with pytest.raises(OSError, match="disk full"):
        ledger._compress(staged)

    assert not os.path.lexists(partial)
    assert staged.exists()

    monkeypatch.setattr(evidence_ledger.shutil, "copyfileobj", real_copy)
    ledger.rotate()
    assert not staged.exists()
    assert len(_archives(run_dir)) == 1
    assert [e.entry_id for e in ledger.list_all_entries()] == ids


def test_interrupted_rotation_refuses_symlinked_archive_and_keeps_staged(tmp_path):
    run_dir, ledger, staged, ids = _stage_entries(tmp_path, 2)
    archive_link = run_dir / (staged.name + ".gz")
    _plant(archive_link, "symlink", tmp_path / "outside")

    with pytest.raises(OSError):
        ledger.rotate()

    assert staged.exists()
    archive_link.unlink()
    assert [e.entry_id for e in ledger.list_all_entries()] == ids


@pytest.mark.parametrize("bad_float", [math.nan, math.inf, -math.inf])
def test_append_rejects_non_finite_floats_without_writing(tmp_path, bad_float):
    ledger = _ledger(tmp_path, rotate_bytes=0)
    entry = EvidenceEntry(task_id="T1", agent_id="a", action="task_created", metadata={"metric": bad_float})

    with pytest.raises(ValueError):
        ledger.append_entry(entry)

    assert not ledger.ledger_file.exists()


@pytest.mark.parametrize("raw_token", ["NaN", "Infinity", "-Infinity", "1e309", "-1e309"])
def test_reads_reject_non_finite_json_numbers(tmp_path, raw_token):
    ledger = _ledger(tmp_path, rotate_bytes=0)
    valid = EvidenceEntry(task_id="T1", agent_id="a", action="task_created", metadata={"metric": 1.5})
    ledger.append_entry(valid)
    bad = EvidenceEntry(task_id="T2", agent_id="a", action="task_created", metadata={"metric": "__TOKEN__"})
    bad_line = json.dumps(bad.to_dict()).replace('"__TOKEN__"', raw_token)
    with open(ledger.ledger_file, "a", encoding="utf-8") as f:
        f.write(bad_line + "\n")

    entries, diagnostics = ledger.read_entries()
    assert [e.entry_id for e in entries] == [valid.entry_id]
    assert entries[0].metadata["metric"] == 1.5
    assert [(d.source, d.line_number, d.kind) for d in diagnostics] == [("ledger.jsonl", 2, "malformed")]

    with pytest.raises(EvidenceCorruptionError):
        ledger.read_entries(strict=True)

    listed = ledger.list_all_entries()
    assert [e.entry_id for e in listed] == [valid.entry_id]
    assert listed[0].metadata["metric"] == 1.5
