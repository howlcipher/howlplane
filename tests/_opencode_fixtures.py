"""Shared OpenCode adapter fixtures. No live provider is contacted."""

import os
from datetime import datetime, timezone

from howlplane.control_plane.agent_execution import AgentExecutionResult, OpenCodeBackend
from howlplane.control_plane.config_loader import ProviderResourceSettings
from howlplane.control_plane.task_spec import TaskSpec


def operator_settings(**overrides):
    values = {
        "enabled": True,
        "model_id": "opencode-go/kimi-k3.1-pro#high",
        "included_entitlement_confirmed": True,
        "paid_overflow_disabled": True,
        "entitlement_observed_at": datetime.now(timezone.utc),
        "privacy_confirmed": True,
        "data_region": "europe_us",
        "privacy_observed_at": datetime.now(timezone.utc),
    }
    values.update(overrides)
    return ProviderResourceSettings(**values)


def configured_backend(monkeypatch, launch=None, **overrides):
    backend = OpenCodeBackend(operator_settings=operator_settings(**overrides))
    monkeypatch.setattr(backend, "is_available", lambda: True)
    # Version parsing has its own tests against a real fake executable.
    monkeypatch.setattr(backend, "_version_supported", lambda: True)
    if launch is not None:
        monkeypatch.setattr(backend, "_launch", launch)
    return backend


def task():
    return TaskSpec(
        task_id="OPENCODE-FIXTURE",
        repository="synthetic-fixture",
        objective="Answer the fixed synthetic planning prompt",
        metadata={"data_class": "synthetic"},
    )


def completed_result(stdout, *, exit_code=0, success=True, stderr=""):
    return AgentExecutionResult(
        agent_id="opencode",
        role="planning",
        command="opencode --standalone run <redacted>",
        exit_code=exit_code,
        stdout=stdout,
        stderr=stderr,
        duration_seconds=0.01,
        success=success,
    )


def install_fake(tmp_path, monkeypatch, source):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    executable = bin_dir / "opencode"
    executable.write_text(source, encoding="utf-8")
    executable.chmod(0o700)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    return executable


def process_running(pid):
    try:
        stat = open(f"/proc/{pid}/stat", encoding="utf-8").read()
    except FileNotFoundError:
        return False
    return stat.rsplit(")", 1)[-1].strip().split()[0] != "Z"
