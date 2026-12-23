"""Shared OpenCode adapter fixtures. No live provider is contacted."""

import os
import sys
import textwrap
import time
from datetime import datetime, timezone

import pytest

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


def install_fake_cli(tmp_path, monkeypatch, body):
    """Install a fake OpenCode that answers `--version` correctly, then runs `body`."""
    preamble = textwrap.dedent(f'''\
        #!{sys.executable}
        import sys
        if "--version" in sys.argv:
            print("opencode v2.6.4")
            raise SystemExit(0)
    ''')
    return install_fake(tmp_path, monkeypatch, preamble + body)


def spawn_child_and_hang(pid_file):
    """Fake-CLI body: start a descendant, record its pid, then hang."""
    return textwrap.dedent(f'''\
        import subprocess, time
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        open({str(pid_file)!r}, "w").write(str(child.pid))
        time.sleep(60)
    ''')


def assert_child_reaped(pid_file, within=2.0):
    pid = int(pid_file.read_text(encoding="utf-8"))
    deadline = time.monotonic() + within
    while process_running(pid) and time.monotonic() < deadline:
        time.sleep(0.02)
    assert not process_running(pid)


def refused_backend(monkeypatch, **overrides):
    """A backend that fails the test if it is ever launched."""
    backend = OpenCodeBackend(operator_settings=operator_settings(**overrides))
    monkeypatch.setattr(backend, "is_available", lambda: True)
    monkeypatch.setattr(backend, "_launch", lambda *a, **k: pytest.fail("must not launch"))
    return backend


def process_running(pid):
    try:
        with open(f"/proc/{pid}/stat", encoding="utf-8") as handle:
            stat = handle.read()
    except (FileNotFoundError, ProcessLookupError):
        return False
    return stat.rsplit(")", 1)[-1].strip().split()[0] != "Z"


def configured_pool():
    """A pool in which OpenCode is configured and attested (not NOT_CONFIGURED)."""
    from howlplane.control_plane.agent_registry import AgentRegistry
    from howlplane.control_plane.synthesis.provider_pool import (
        ProviderAvailabilityStatus,
        ProviderPoolManager,
    )

    pool = ProviderPoolManager(
        registry=AgentRegistry(agents=[AgentRegistry().get_resource("opencode")]),
        resources={"opencode": operator_settings()},
        probe_on_start=False,
    )
    assert pool.get_resource_status("opencode").status != ProviderAvailabilityStatus.DISABLED
    return pool
