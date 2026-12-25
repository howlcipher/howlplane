"""Unit tests for tests._opencode_fixtures.process_running."""

import errno

import pytest

from tests import _opencode_fixtures


class _FakeStatHandle:
    def __init__(self, content=None, read_error=None):
        self._content = content
        self._read_error = read_error
        self.closed = False

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()
        return False

    def close(self):
        self.closed = True

    def read(self):
        if self._read_error is not None:
            raise self._read_error
        return self._content


def _patch_stat_open(monkeypatch, expected_pid, handle=None, open_error=None):
    calls = []

    def fake_open(path, *args, encoding=None, **kwargs):
        calls.append((path, encoding))
        assert path == f"/proc/{expected_pid}/stat"
        assert encoding == "utf-8"
        if open_error is not None:
            raise open_error
        return handle

    monkeypatch.setattr(_opencode_fixtures, "open", fake_open, raising=False)
    return calls


@pytest.mark.parametrize(
    "stat_line",
    [
        "4242 (python3) S 1 4242 4242 0 -1 4194304\n",
        "4242 (worker ) Z fake) R 1 4242 4242 0 -1 4194304\n",
    ],
)
def test_process_running_returns_true_for_live_stat(monkeypatch, stat_line):
    handle = _FakeStatHandle(content=stat_line)
    calls = _patch_stat_open(monkeypatch, 4242, handle=handle)

    assert _opencode_fixtures.process_running(4242) is True
    assert calls == [("/proc/4242/stat", "utf-8")]
    assert handle.closed is True


@pytest.mark.parametrize(
    "stat_line",
    [
        "4242 (python3) Z 1 4242 4242 0 -1 4194304\n",
        "4242 (child (reaped) worker) Z 1 4242 4242 0 -1 4194304\n",
        "4242 (child ) S fake) Z 1 4242 4242 0 -1 4194304\n",
    ],
)
def test_process_running_returns_false_for_zombie_stat(monkeypatch, stat_line):
    handle = _FakeStatHandle(content=stat_line)
    calls = _patch_stat_open(monkeypatch, 4242, handle=handle)

    assert _opencode_fixtures.process_running(4242) is False
    assert calls == [("/proc/4242/stat", "utf-8")]
    assert handle.closed is True


def test_process_running_returns_false_on_file_not_found(monkeypatch):
    calls = _patch_stat_open(
        monkeypatch,
        4242,
        open_error=FileNotFoundError(errno.ENOENT, "No such file or directory"),
    )

    assert _opencode_fixtures.process_running(4242) is False
    assert calls == [("/proc/4242/stat", "utf-8")]


def test_process_running_returns_false_and_closes_handle_on_process_lookup_error(
    monkeypatch,
):
    handle = _FakeStatHandle(
        read_error=ProcessLookupError(errno.ESRCH, "No such process")
    )
    calls = _patch_stat_open(monkeypatch, 4242, handle=handle)

    assert _opencode_fixtures.process_running(4242) is False
    assert calls == [("/proc/4242/stat", "utf-8")]
    assert handle.closed is True
