#!/usr/bin/env python3
"""Tests for leading KEY=VALUE environment variable assignments in VerificationPlan.execute_step."""

from contextlib import contextmanager
import json
import os
from pathlib import Path
import stat
import subprocess
import sys

import pytest

from howlplane.control_plane import verification as verification_module
from howlplane.control_plane.hygiene_policy import HygienePolicyClassifier
from howlplane.control_plane.verification import (
    VerificationPlan,
    VerificationStep,
    split_leading_env_assignments,
)

_PRINT_ENV_AND_ARGV = (
    "import json, os, sys; "
    "print(json.dumps({'argv': sys.argv[1:], 'env': dict(os.environ), 'exe': sys.executable}))"
)


def _run(command, tmp_path, category="unit_test", tracker=None) -> VerificationStep:
    step = VerificationStep(step_id="env-01", name="EnvPrefix", command=command, category=category)
    plan = VerificationPlan(task_id="TASK-ENV")
    plan.steps.append(step)
    plan.execute_step(step, cwd=str(tmp_path), progress_tracker=tracker)
    return step


def _write_exec(path: Path, body: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return path


class _RecordingTracker:
    def __init__(self):
        self.calls = []

    @contextmanager
    def operation(self, **kwargs):
        self.calls.append(kwargs)
        yield


# ---------------------------------------------------------------------------
# split_leading_env_assignments
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    ("tokens", "expected_env", "expected_argv"),
    [
        (["pytest", "-q"], {}, ["pytest", "-q"]),
        (["FOO=1", "pytest"], {"FOO": "1"}, ["pytest"]),
        (["A=1", "B=two", "_C3=ok", "make", "test"], {"A": "1", "B": "two", "_C3": "ok"}, ["make", "test"]),
        (["EMPTY=", "cmd"], {"EMPTY": ""}, ["cmd"]),
        (["A=b=c", "cmd"], {"A": "b=c"}, ["cmd"]),
        (["A=1", "A=2", "cmd"], {"A": "2"}, ["cmd"]),
        (["1A=x", "cmd"], {}, ["1A=x", "cmd"]),
        (["A-B=x", "cmd"], {}, ["A-B=x", "cmd"]),
        (["=x", "cmd"], {}, ["=x", "cmd"]),
        (["OK=1", "1BAD=2", "cmd"], {"OK": "1"}, ["1BAD=2", "cmd"]),
        (["FOO=1", "make", "BAR=2"], {"FOO": "1"}, ["make", "BAR=2"]),
        (["pytest", "-o", "key=val"], {}, ["pytest", "-o", "key=val"]),
        (["A=1", "B=2"], {"A": "1", "B": "2"}, []),
        ([], {}, []),
    ],
)
def test_split_leading_env_assignments(tokens, expected_env, expected_argv):
    original = list(tokens)
    env, argv = split_leading_env_assignments(tokens)
    assert env == expected_env
    assert argv == expected_argv
    assert tokens == original
    argv.append("mutated")
    assert tokens == original


# ---------------------------------------------------------------------------
# Real subprocess execution
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    ("command", "expected_vars"),
    [
        (f'FOO=bar python -c "{_PRINT_ENV_AND_ARGV}"', {"FOO": "bar"}),
        (["FOO=bar", "python", "-c", _PRINT_ENV_AND_ARGV], {"FOO": "bar"}),
        (f"MSG='hello world' python -c \"{_PRINT_ENV_AND_ARGV}\"", {"MSG": "hello world"}),
        (f'A=1 B=two EMPTY= PAIR=x=y=z python -c "{_PRINT_ENV_AND_ARGV}"',
         {"A": "1", "B": "two", "EMPTY": "", "PAIR": "x=y=z"}),
        (["EMPTY=", "PAIR=a=b", "python", "-c", _PRINT_ENV_AND_ARGV], {"EMPTY": "", "PAIR": "a=b"}),
    ],
)
def test_leading_env_reaches_child_only(tmp_path, monkeypatch, command, expected_vars):
    for key in expected_vars:
        monkeypatch.delenv(key, raising=False)
    before = os.environ.copy()

    step = _run(command, tmp_path)

    assert step.status == "verified", step.stderr
    assert step.exit_code == 0
    payload = json.loads(step.stdout)
    for key, val in expected_vars.items():
        assert payload["env"].get(key) == val
        assert key not in os.environ
    assert os.environ == before


def test_trailing_key_value_args_stay_in_argv(tmp_path, monkeypatch):
    monkeypatch.delenv("FOO", raising=False)
    monkeypatch.delenv("LEAD", raising=False)

    cmd = ["LEAD=yes", "python", "-c", _PRINT_ENV_AND_ARGV, "FOO=1", "-o", "key=val"]
    step = _run(cmd, tmp_path)

    assert step.status == "verified", step.stderr
    payload = json.loads(step.stdout)
    assert payload["env"].get("LEAD") == "yes"
    assert "FOO" not in payload["env"]
    assert payload["argv"] == ["FOO=1", "-o", "key=val"]


# ---------------------------------------------------------------------------
# Interpreter and tool resolution
# ---------------------------------------------------------------------------

def test_python_and_sibling_tool_resolution_with_leading_env(tmp_path, monkeypatch):
    step = _run(f'FOO=1 python -c "{_PRINT_ENV_AND_ARGV}"', tmp_path)
    assert step.status == "verified", step.stderr
    payload = json.loads(step.stdout)
    assert payload["env"]["FOO"] == "1"
    assert Path(payload["exe"]).resolve() == Path(step.interpreter).resolve()

    fake_bin = tmp_path / "fake_venv" / "bin"
    fake_py = _write_exec(fake_bin / "python", f"#!{sys.executable}\nimport sys; print('py')\n")
    _write_exec(
        fake_bin / "pytest",
        f"#!{sys.executable}\nimport json, os, sys\n"
        "print(json.dumps({'tool': 'sibling-pytest', 'argv': sys.argv[1:], 'foo': os.environ.get('FOO')}))\n",
    )
    monkeypatch.setattr(verification_module, "resolve_python_interpreter", lambda _root=None: str(fake_py))

    tool_step = _run(["FOO=from-prefix", "pytest", "-q"], tmp_path)
    assert tool_step.status == "verified", tool_step.stderr
    tool_out = json.loads(tool_step.stdout)
    assert tool_out == {"tool": "sibling-pytest", "argv": ["-q"], "foo": "from-prefix"}


def test_leading_env_survives_interpreter_resolution_failure(tmp_path, monkeypatch):
    def _boom(_root=None):
        raise RuntimeError("no venv")

    monkeypatch.setattr(verification_module, "resolve_python_interpreter", _boom)
    step = _run(["KEEP_ME=alive", "python", "-c", _PRINT_ENV_AND_ARGV], tmp_path)
    assert step.status == "verified", step.stderr
    assert json.loads(step.stdout)["env"]["KEEP_ME"] == "alive"


# ---------------------------------------------------------------------------
# Explicit PATH handling
# ---------------------------------------------------------------------------

def test_explicit_path_wins_and_locates_bare_executable(tmp_path):
    custom_dir = tmp_path / "custom_bin"
    _write_exec(custom_dir / "probe_tool", "#!/bin/sh\nprintf '%s' \"$PATH\"\n")

    step = _run(f"PATH={custom_dir} probe_tool", tmp_path)

    assert step.status == "verified", step.stderr
    assert step.stdout == str(custom_dir)


# ---------------------------------------------------------------------------
# SlopsLint integrity and environment isolation
# ---------------------------------------------------------------------------

def test_slopslint_with_leading_env_runs_verified_binary_without_bun_options(tmp_path, monkeypatch):
    verified_bin = _write_exec(
        tmp_path / "verified" / "slopslint",
        f"#!{sys.executable}\nimport json, os, sys\n"
        "print(json.dumps({'src': 'verified', 'argv': sys.argv[1:], "
        "'bun': os.environ.get('BUN_OPTIONS'), 'extra': os.environ.get('EXTRA')}))\n",
    )
    decoy_dir = tmp_path / "decoy"
    _write_exec(decoy_dir / "slopslint", "#!/bin/sh\necho DECOY; exit 1\n")

    calls = []

    def fake_verify(cls, executable_name="slopslint", pinned_version=""):
        calls.append((executable_name, pinned_version))
        return True, "ok", {
            "provider": executable_name,
            "path": str(verified_bin),
            "version": pinned_version,
            "status": "verified",
        }

    monkeypatch.setattr(HygienePolicyClassifier, "verify_provider_integrity", classmethod(fake_verify))

    cmd = f"BUN_OPTIONS=--smol EXTRA=ok PATH={decoy_dir} slopslint check"
    step = _run(cmd, tmp_path, category="lint")

    assert len(calls) == 1
    assert step.status == "verified", step.stderr
    out = json.loads(step.stdout)
    assert out == {"src": "verified", "argv": ["check"], "bun": None, "extra": "ok"}


def test_slopslint_integrity_failure_blocks_launch(tmp_path, monkeypatch):
    def fake_verify(cls, executable_name="slopslint", pinned_version=""):
        return False, "checksum mismatch", {"provider": executable_name, "status": "version_mismatch"}

    def forbid_popen(*_args, **_kwargs):
        raise AssertionError("subprocess.Popen should not be called")

    monkeypatch.setattr(HygienePolicyClassifier, "verify_provider_integrity", classmethod(fake_verify))
    monkeypatch.setattr(subprocess, "Popen", forbid_popen)

    step = _run("FOO=1 slopslint check", tmp_path, category="lint")

    assert step.status == "failed"
    assert step.exit_code == 1
    assert "checksum mismatch" in (step.stderr or "")


def test_slopslint_value_in_env_assignment_does_not_trigger_integrity_check(tmp_path, monkeypatch):
    def forbid_verify(cls, **_kwargs):
        raise AssertionError("integrity check should not trigger for env values")

    monkeypatch.setattr(HygienePolicyClassifier, "verify_provider_integrity", classmethod(forbid_verify))

    step = _run("X=slopslint true", tmp_path, category="unit_test")

    assert step.status == "verified", step.stderr
    assert "hygiene_provider" not in step.metadata


# ---------------------------------------------------------------------------
# Empty and env-only commands
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    ("command", "category"),
    [
        ("", "unit_test"),
        ("   ", "unit_test"),
        ([], "unit_test"),
        ("SECRET_KEY=super_secret_val B=2", "unit_test"),
        (["SECRET_KEY=super_secret_val"], "unit_test"),
        ("SECRET_KEY=super_secret_val", "repository_hygiene"),
    ],
)
def test_no_executable_fails_cleanly_without_popen_or_leaking_values(tmp_path, monkeypatch, command, category):
    def forbid_popen(*_args, **_kwargs):
        raise AssertionError("subprocess.Popen should not be called")

    def forbid_verify(cls, **_kwargs):
        raise AssertionError("verify_provider_integrity should not run for empty executable")

    monkeypatch.setattr(subprocess, "Popen", forbid_popen)
    monkeypatch.setattr(HygienePolicyClassifier, "verify_provider_integrity", classmethod(forbid_verify))

    step = _run(command, tmp_path, category=category)

    assert step.status == "failed"
    assert step.exit_code == 127
    assert step.duration_seconds is not None and step.duration_seconds >= 0
    assert step.stderr and len(step.stderr.splitlines()) == 1
    assert "no executable" in step.stderr.lower()
    assert "super_secret_val" not in step.stderr
    assert "SECRET_KEY" not in step.stderr


# ---------------------------------------------------------------------------
# Progress tracker redaction
# ---------------------------------------------------------------------------

def test_progress_details_omits_leading_env_assignments(tmp_path):
    tracker = _RecordingTracker()
    step = _run("API_TOKEN=secret_xyz_123 python -c 'print(1)'", tmp_path, tracker=tracker)

    assert step.status == "verified", step.stderr
    assert len(tracker.calls) == 1
    details = tracker.calls[0]["details"]
    assert Path(step.interpreter).name in details
    assert "API_TOKEN" not in details
    assert "secret_xyz_123" not in details
