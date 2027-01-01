"""
test_agent_execution.py

Unit and integration tests for normalized agent execution abstraction.
"""
import json
import os
import subprocess
import sys
import textwrap
from types import SimpleNamespace
import time
from datetime import datetime, timedelta, timezone

import pytest

from howlplane.control_plane.agent_execution import (
    AgentBackendRegistry,
    AgentExecutionResult,
    AgyBackend,
    ClaudeCodeBackend,
    CodexBackend,
    FakeAgentBackend,
    OpenCodeBackend,
    SubprocessAgentBackend,
)
from howlplane.control_plane.resource_models import ProviderFailureClass
from howlplane.control_plane.synthesis.provider_pool import (
    ProviderAvailabilityStatus,
    ProviderPoolManager,
)
from howlplane.control_plane.task_spec import TaskSpec
from tests._opencode_fixtures import (
    completed_result as completed_opencode_result,
    configured_backend as opencode_backend,
    install_fake as install_fake_opencode,
    install_fake_cli,
    spawn_child_and_hang,
    assert_child_reaped,
    refused_backend,
    configured_pool,
    operator_settings as opencode_operator_settings,
    process_running,
    task as opencode_task,
)


def test_agent_execution_result_serialization():
    res = AgentExecutionResult(
        agent_id="codex",
        role="implementation",
        command="codex 'Fix bug'",
        exit_code=0,
        stdout="Fixed issue",
        stderr="",
        duration_seconds=1.23,
        success=True,
        metadata={"tokens": 150},
    )
    data = res.to_dict()
    assert data["agent_id"] == "codex"
    assert data["success"] is True
    assert data["duration_seconds"] == 1.23

    restored = AgentExecutionResult.from_dict(data)
    assert restored.agent_id == res.agent_id
    assert restored.exit_code == 0
    assert restored.metadata["tokens"] == 150

    json_str = res.to_json()
    assert '"agent_id": "codex"' in json_str
    restored_json = AgentExecutionResult.from_json(json_str)
    assert restored_json.command == res.command


def test_fake_agent_backend_execution(tmp_path):
    spec = TaskSpec(
        task_id="TASK-EXEC-001",
        repository="repo_sample",
        objective="Create a hello.py file for testing",
    )

    def side_effect(task, cwd, prompt):
        (cwd / "hello.py").write_text("print('hello')", encoding="utf-8")

    backend = FakeAgentBackend(
        agent_id="fake_coder",
        default_exit_code=0,
        default_stdout="Created hello.py",
        side_effect=side_effect,
    )

    res = backend.execute(spec, cwd=tmp_path, role="implementation")
    assert res.success is True
    assert res.exit_code == 0
    assert res.stdout == "Created hello.py"
    assert (tmp_path / "hello.py").read_text(encoding="utf-8") == "print('hello')"
    assert len(backend.executed_calls) == 1
    assert backend.executed_calls[0]["task_id"] == spec.task_id


def test_fake_agent_backend_failure(tmp_path):
    spec = TaskSpec(
        task_id="TASK-002",
        repository="test_repo",
        objective="Fail intentionally",
    )
    backend = FakeAgentBackend(
        agent_id="fake_failing",
        default_exit_code=1,
        default_stdout="",
        default_stderr="Compilation failed",
    )
    res = backend.execute(spec, cwd=tmp_path, role="implementation")
    assert res.success is False
    assert res.exit_code == 1
    assert "Compilation failed" in res.stderr
    assert res.error_message == "Exit code 1"


def test_backend_registry():
    claude = AgentBackendRegistry.get_backend("claude_code")
    assert isinstance(claude, ClaudeCodeBackend)

    codex = AgentBackendRegistry.get_backend("codex")
    assert isinstance(codex, CodexBackend)

    custom = FakeAgentBackend("custom")
    retrieved = AgentBackendRegistry.get_backend("claude_code", custom_backend=custom)
    assert retrieved is custom


def test_subprocess_agent_backend_unavailable(tmp_path):
    spec = TaskSpec(
        task_id="TASK-003",
        repository="test_repo",
        objective="Run non-existent agent",
    )
    backend = SubprocessAgentBackend("nonexistent_binary_xyz_123", "nonexistent_binary_xyz_123")
    assert backend.is_available() is False

    res = backend.execute(spec, cwd=tmp_path)
    assert res.success is False
    assert res.exit_code == 127
    assert "not installed" in res.stderr


def test_codex_backend_uses_workspace_write_for_implementation(tmp_path):
    """
    Codex CLI defaults to a read-only sandbox; implementation/remediation
    roles must request workspace-write or the agent cannot create files.
    Regression for live acceptance canary failure where codex returned
    'Blocked by the read-only workspace: the requested journal was not created.'
    """
    spec = TaskSpec(
        task_id="TASK-CODEX-SANDBOX-001",
        repository="howlplane",
        objective="Create a journal file",
    )
    backend = CodexBackend()

    impl_cmd = backend.build_command(spec, tmp_path, "implementation", "prompt")
    assert "exec" in impl_cmd
    assert "--sandbox" in impl_cmd
    assert "workspace-write" in impl_cmd

    rem_cmd = backend.build_command(spec, tmp_path, "remediation", "prompt")
    assert "--sandbox" in rem_cmd
    assert "workspace-write" in rem_cmd

    review_cmd = backend.build_command(spec, tmp_path, "correctness-reviewer", "prompt")
    assert "--sandbox" not in review_cmd
    assert "workspace-write" not in review_cmd


def test_agy_print_timeout_expires_before_the_harness_kills_the_process(tmp_path):
    """agy must be given room to report its own timeout before the harness kills it.

    Both deadlines firing together is a race: `subprocess.TimeoutExpired`
    usually wins, so the same budget overrun is classified from a harness
    timeout instead of agy's transcript, nondeterministically, and agy's
    diagnostic output is discarded with the process.
    """
    spec = TaskSpec(
        task_id="TASK-AGY-TIMEOUT-001",
        repository="howlplane",
        objective="Run agy writer with timeout",
    )
    backend = AgyBackend()
    cmd = backend.build_command(spec, tmp_path, "writer", "prompt", timeout_seconds=600)
    assert "--print-timeout" in cmd
    idx = cmd.index("--print-timeout")
    assert cmd[idx + 1].endswith("s")
    assert int(cmd[idx + 1][:-1]) < 600


def test_agy_print_timeout_stays_positive_for_a_budget_below_the_headroom(tmp_path):
    """A tiny budget must still produce a usable duration, not zero or negative."""
    spec = TaskSpec(
        task_id="TASK-AGY-TIMEOUT-002",
        repository="howlplane",
        objective="Run agy writer with a very small budget",
    )
    cmd = AgyBackend().build_command(spec, tmp_path, "writer", "prompt", timeout_seconds=5)
    idx = cmd.index("--print-timeout")
    assert int(cmd[idx + 1][:-1]) >= 1


@pytest.mark.parametrize("role", ["implementation", "remediation", "correctness-reviewer"])
def test_agy_zero_exit_partial_timeout_is_not_success(tmp_path, monkeypatch, role):
    """Real factory stderr: exit zero only means partial output was returned."""
    import subprocess

    message = "[agy] print timeout after 9m45s with turn in progress; returning partial output"
    backend = AgyBackend()
    monkeypatch.setattr(backend, "is_available", lambda: True)
    monkeypatch.setattr(subprocess, "run", lambda *args, **kwargs: subprocess.CompletedProcess(
        args=["agy"], returncode=0, stdout="", stderr=message + "\n"
    ))
    task = TaskSpec(task_id="AGY-PARTIAL", repository="fixture", objective="Bounded repair")

    result = backend.execute(task, tmp_path, role=role, timeout_seconds=600)
    pool = ProviderPoolManager(probe_on_start=False)
    before = pool.get_status("agy")

    assert result.success is False
    assert result.exit_code == 0  # Preserve the provider's observed exit code.
    assert result.timed_out is True
    assert result.error_message == message
    assert pool.record_result("agy", result) == ProviderFailureClass.EXECUTION_BUDGET_EXCEEDED
    # A budget kill is now recorded as a bounded DEGRADED cooldown, not a
    # permanent exhaustion, so the provider is deprioritized but can recover.
    assert pool.get_status("agy") == ProviderAvailabilityStatus.DEGRADED


def test_agy_quoted_partial_timeout_does_not_reject_completed_work(tmp_path, monkeypatch):
    import subprocess

    backend = AgyBackend()
    monkeypatch.setattr(backend, "is_available", lambda: True)
    monkeypatch.setattr(subprocess, "run", lambda *args, **kwargs: subprocess.CompletedProcess(
        args=["agy"], returncode=0,
        stdout="Added regression for [agy] print timeout after 9m45s with turn in progress; returning partial output",
        stderr="",
    ))
    task = TaskSpec(task_id="AGY-COMPLETE", repository="fixture", objective="Bounded repair")
    assert backend.execute(task, tmp_path).success is True


def test_all_registered_backends_support_build_command_with_timeout(tmp_path):
    spec = TaskSpec(
        task_id="TASK-POLYMORPHIC-TIMEOUT-001",
        repository="howlplane",
        objective="Verify backend build_command handles timeout_seconds polymorphically",
    )
    for agent_id in ["agy", "claude_code", "codex", "gemini_cli", "devin_cli"]:
        backend = AgentBackendRegistry.get_backend(agent_id)
        assert backend is not None
        cmd = backend.build_command(spec, tmp_path, "implementation", "prompt", timeout_seconds=450)
        assert isinstance(cmd, list)
        assert len(cmd) > 0


def test_backend_internal_type_error_is_propagated_and_not_swallowed(tmp_path):
    spec = TaskSpec(
        task_id="TASK-INTERNAL-TYPE-ERROR-001",
        repository="howlplane",
        objective="Verify internal TypeError in builder is propagated",
    )

    def broken_builder(t, c, r, p, timeout_seconds=300):
        raise TypeError("internal TypeError within backend implementation")

    backend = SubprocessAgentBackend("broken", "broken", broken_builder)
    with pytest.raises(TypeError, match="internal TypeError within backend implementation"):
        backend.build_command(spec, tmp_path, "implementation", "prompt", timeout_seconds=300)


def test_backend_legacy_four_argument_builder_compatibility(tmp_path):
    spec = TaskSpec(
        task_id="TASK-LEGACY-BUILDER-001",
        repository="howlplane",
        objective="Verify legacy 4-arg builder works via signature inspection",
    )

    def legacy_builder(t, c, r, p):
        return ["legacy", "-p", p]

    backend = SubprocessAgentBackend("legacy", "legacy", legacy_builder)
    cmd = backend.build_command(spec, tmp_path, "implementation", "prompt", timeout_seconds=300)
    assert cmd == ["legacy", "-p", "prompt"]


def test_legacy_builder_internal_type_error_is_propagated(tmp_path):
    spec = TaskSpec(
        task_id="TASK-LEGACY-ERR-001",
        repository="howlplane",
        objective="Verify internal TypeError in legacy builder is propagated",
    )

    def broken_legacy_builder(t, c, r, p):
        raise TypeError("internal TypeError within legacy builder")

    backend = SubprocessAgentBackend("broken_legacy", "broken_legacy", broken_legacy_builder)
    with pytest.raises(TypeError, match="internal TypeError within legacy builder"):
        backend.build_command(spec, tmp_path, "implementation", "prompt", timeout_seconds=300)


def test_execute_propagates_timeout_seconds_to_build_command(tmp_path, monkeypatch):
    spec = TaskSpec(
        task_id="TASK-EXEC-TIMEOUT-001",
        repository="howlplane",
        objective="Verify execute passes timeout_seconds to build_command",
    )
    recorded_timeout = {}

    def builder(t, c, r, p, timeout_seconds=300):
        recorded_timeout["val"] = timeout_seconds
        return ["echo", "done"]

    backend = SubprocessAgentBackend("test_exec", "echo", builder)
    monkeypatch.setattr(backend, "is_available", lambda: True)
    backend.execute(spec, tmp_path, timeout_seconds=420)
    assert recorded_timeout.get("val") == 420


def test_agy_budget_derived_timeout_does_not_bench_provider(tmp_path, monkeypatch):
    """Reproduction/regression: an agy run terminated at the harness-derived
    print-timeout must classify as EXECUTION_BUDGET_EXCEEDED and NOT bench the
    provider as UNREACHABLE, while preserving diagnostic output.
    """
    import subprocess

    spec = TaskSpec(
        task_id="TASK-AGY-REPRO-001",
        repository="howlplane",
        objective="Run agy writer with budget deadline",
    )
    backend = AgyBackend()
    monkeypatch.setattr(backend, "is_available", lambda: True)

    fake_proc = subprocess.CompletedProcess(
        args=["agy", "-p", "brief", "--mode", "accept-edits", "--print-timeout", "585s"],
        returncode=1,
        stdout="Inspected repository structure and drafted edits.\n",
        stderr="Error: timeout waiting for response\n",
    )
    monkeypatch.setattr(subprocess, "run", lambda *args, **kwargs: fake_proc)

    result = backend.execute(spec, tmp_path, timeout_seconds=600)
    assert result.timed_out is True
    assert "Inspected repository structure" in result.stdout

    pool = ProviderPoolManager()
    failure_class = pool.classify_failure("agy", result)
    assert failure_class == ProviderFailureClass.EXECUTION_BUDGET_EXCEEDED

    pool.record_result("agy", result)
    # A budget-derived timeout is now a bounded DEGRADED cooldown rather than a
    # permanent bench, so the provider is deprioritized but can recover.
    assert pool.get_status("agy") == ProviderAvailabilityStatus.DEGRADED
    assert pool.get_resource_status("agy").retry_after is not None


def test_agy_genuine_transport_timeout_benches_provider(tmp_path, monkeypatch):
    """Guard against over-correction: genuine transport errors from agy
    (gateway timeout, connection refused) remain classified as TRANSPORT_UNAVAILABLE.
    """
    import subprocess

    task = TaskSpec(
        task_id="TASK-AGY-NET-001",
        repository="howlplane",
        objective="Verify network outage handling",
    )
    agy = AgyBackend()
    monkeypatch.setattr(agy, "is_available", lambda: True)

    outage_proc = subprocess.CompletedProcess(
        args=["agy", "-p", "brief", "--print-timeout", "585s"],
        returncode=1,
        stdout="",
        stderr="504 Gateway Timeout: connection refused by remote host\n",
    )
    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: outage_proc)

    transport_res = agy.execute(task, tmp_path, timeout_seconds=600)
    assert transport_res.timed_out is True

    mgr = ProviderPoolManager()
    assert (
        mgr.classify_failure("agy", transport_res)
        == ProviderFailureClass.TRANSPORT_UNAVAILABLE
    )
    mgr.record_result("agy", transport_res)
    assert mgr.get_status("agy") == ProviderAvailabilityStatus.UNREACHABLE
    assert mgr.get_resource_status("agy").retry_after is not None


def test_opencode_invocation_binds_model_cwd_policy_and_minimal_environment(tmp_path, monkeypatch):
    secret = "synthetic-secret-that-must-not-escape"
    monkeypatch.setenv("SYNTHETIC_PROVIDER_SECRET", secret)
    monkeypatch.setenv("OPENCODE_API_KEY", secret)
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "native-data"))
    backend = opencode_backend(monkeypatch)
    captured = {}
    prompt = "--leading-dash synthetic prompt with ; $(not-a-command)"

    def launch(argv, cwd, role, timeout_seconds, env_vars, **kwargs):
        environment = backend.build_environment(env_vars)
        config_root = environment["XDG_CONFIG_HOME"]
        policy_path = tmp_path / "policy.json"
        source = os.path.join(config_root, "opencode", "opencode.json")
        assert oct(os.stat(config_root).st_mode & 0o777) == "0o700"
        assert oct(os.stat(source).st_mode & 0o777) == "0o600"
        policy_path.write_text(open(source, encoding="utf-8").read(), encoding="utf-8")
        captured.update({
            "argv": argv,
            "cwd": cwd,
            "environment": environment,
            "config_root": config_root,
            "policy": json.loads(policy_path.read_text(encoding="utf-8")),
        })
        return completed_opencode_result(
            '{"type":"model","model":"opencode-go/kimi-k3.1-pro#high"}\n'
            '{"type":"text","part":{"text":"HOWL_READY"}}\n'
            '{"type":"step_finish","part":{"finishReason":"stop","tokens":{"input":1,"output":1,"reasoning":0,"cache":{"read":0,"write":0}}}}\n'
        )

    monkeypatch.setattr(backend, "_launch", launch)
    result = backend.execute(opencode_task(), tmp_path, role="planning", prompt_override=prompt)

    argv = captured["argv"]
    assert result.success is True
    assert result.stdout == "HOWL_READY"
    assert captured["cwd"] != tmp_path.resolve()
    assert argv[:3] == ["opencode", "--standalone", "run"]
    assert argv[3:5] == ["--model", "opencode-go/kimi-k3.1-pro#high"]
    assert argv[-2:] == ["--", prompt]
    assert "--auto" not in argv and "--worktree" not in argv
    assert result.metadata["model"] == "opencode-go/kimi-k3.1-pro#high"
    assert result.metadata["tokens"]["input"] == 1
    assert secret not in result.command and prompt not in result.command
    assert captured["environment"]["XDG_DATA_HOME"] == str(tmp_path / "native-data")
    assert captured["environment"]["OPENCODE_DISABLE_FREE_MODELS"] == "1"
    assert "SYNTHETIC_PROVIDER_SECRET" not in captured["environment"]
    assert "OPENCODE_API_KEY" not in captured["environment"]
    assert "OPENCODE_CONFIG_CONTENT" not in captured["environment"]
    policies = captured["policy"]["policies"]
    assert {"action": "provider.use", "resource": "opencode-go", "effect": "allow"} in policies
    for resource in ("read:*", "edit:*", "shell:*", "external_directory:*", "subagent:*"):
        assert {"action": "tool.use", "resource": resource, "effect": "deny"} in policies
    assert captured["policy"]["providers"]["opencode-go"]["settings"]["baseURL"] == "https://opencode.ai/inference/go/openai/v1"
    assert not os.path.exists(captured["config_root"])


def test_opencode_rejects_caller_model_or_variant_override(tmp_path, monkeypatch):
    backend = refused_backend(monkeypatch)

    for override in ("opencode-go/kimi-k3.1-pro#max", "opencode-go/deepseek-v4.1-flash#high"):
        result = backend.execute(opencode_task(), tmp_path, role="planning", model_id=override)
        assert result.success is False and result.exit_code == 2
        assert result.error_message == "MODEL_ID_MISMATCH"


def test_opencode_rejects_review_role_and_missing_configured_selector(tmp_path, monkeypatch):
    review = refused_backend(monkeypatch).execute(opencode_task(), tmp_path, role="review")
    assert review.error_message == "ROLE_NOT_SUPPORTED"

    missing = refused_backend(monkeypatch, model_id=None).execute(
        opencode_task(), tmp_path, role="planning", model_id="opencode-go/kimi-k3.1-pro#high"
    )
    assert missing.error_message == "MODEL_ID_REQUIRED"


def test_opencode_command_record_never_contains_the_prompt():
    backend = OpenCodeBackend(operator_settings=opencode_operator_settings())
    secret_prompt = "synthetic prompt secret"

    recorded = backend._command_for_record([
        "opencode", "--standalone", "run", "--", secret_prompt,
    ])

    assert secret_prompt not in recorded
    assert "<redacted>" in recorded


@pytest.mark.parametrize("model_id", [
    None,
    "opencode/kimi-k3.1-pro",
    "openai/gpt-6.2-sol",
    "opencode-go/",
    "opencode-go/kimi k3",
    "opencode-go/kimi#high#max",
])
def test_opencode_refuses_missing_or_non_go_models_before_launch(tmp_path, monkeypatch, model_id):
    backend = refused_backend(monkeypatch, model_id=model_id)

    result = backend.execute(opencode_task(), tmp_path, role="planning")

    assert result.success is False and result.exit_code == 2
    assert result.metadata["provider_failure_class"] == "POLICY_FAILURE"


@pytest.mark.parametrize("overrides,reason", [
    ({"included_entitlement_confirmed": False}, "ENTITLEMENT_UNVERIFIED"),
    ({"paid_overflow_disabled": False}, "PAID_OVERFLOW_UNVERIFIED"),
    ({"entitlement_observed_at": None}, "ENTITLEMENT_UNVERIFIED"),
    ({"privacy_confirmed": False}, "PRIVACY_UNVERIFIED"),
    ({"data_region": "unknown"}, "PRIVACY_UNVERIFIED"),
    ({"privacy_observed_at": None}, "PRIVACY_UNVERIFIED"),
    ({"entitlement_observed_at": datetime(2020, 1, 1, tzinfo=timezone.utc)}, "ENTITLEMENT_STALE"),
    ({"entitlement_observed_at": datetime(2099, 1, 1, tzinfo=timezone.utc)}, "ENTITLEMENT_STALE"),
    ({"privacy_observed_at": datetime(2020, 1, 1, tzinfo=timezone.utc)}, "PRIVACY_STALE"),
])
def test_opencode_blocks_unverified_billing_paths_before_launch(tmp_path, monkeypatch, overrides, reason):
    backend = refused_backend(monkeypatch, **overrides)

    result = backend.execute(opencode_task(), tmp_path, role="planning")

    assert result.success is False and result.exit_code == 2
    assert result.error_message == reason
    assert result.metadata["provider_failure_class"] == "POLICY_FAILURE"


@pytest.mark.parametrize("data_class", [
    "missing", "restricted", "", ["public"], {"public": True}, 7, None, ("synthetic",),
])
def test_opencode_rejects_unclassified_or_malformed_data_class_before_launch(tmp_path, monkeypatch, data_class):
    backend = refused_backend(monkeypatch)
    task = opencode_task()
    task.metadata = {} if data_class == "missing" else {"data_class": data_class}

    result = backend.execute(task, tmp_path, role="planning")

    assert result.success is False and result.exit_code == 2
    assert result.error_message == "PRIVACY_UNVERIFIED"


def test_opencode_rejects_an_unverified_cli_version_before_launch(tmp_path, monkeypatch):
    backend = opencode_backend(monkeypatch)
    monkeypatch.setattr(backend, "_version_supported", lambda: False)
    monkeypatch.setattr(backend, "_launch", lambda *args, **kwargs: pytest.fail("must not launch"))

    result = backend.execute(opencode_task(), tmp_path, role="planning")

    assert result.success is False and result.exit_code == 2
    assert result.error_message == "UNSUPPORTED_CLI_VERSION"


def test_opencode_decodes_v2_text_usage_and_completion(tmp_path, monkeypatch):
    backend = opencode_backend(monkeypatch)
    monkeypatch.setattr(backend, "_launch", lambda *args, **kwargs: completed_opencode_result(
        '{"type":"session.model.selected","data":{"model":{"providerID":"opencode-go","id":"kimi-k3.1-pro","variant":"high"}}}\n'
        '{"type":"session.text.delta","data":{"delta":"HOWL_"}}\n'
        '{"type":"session.text.delta","data":{"delta":"READY"}}\n'
        '{"type":"session.text.ended","data":{"text":"HOWL_READY"}}\n'
        '{"type":"session.usage.updated","data":{"tokens":{"input":2,"output":1,"reasoning":0,"cache":{"read":0,"write":0}},"cost":0}}\n'
        '{"type":"session.execution.succeeded","data":{}}\n'
    ))

    result = backend.execute(opencode_task(), tmp_path, role="planning")

    assert result.success is True and result.stdout == "HOWL_READY"
    assert result.metadata["tokens"]["input"] == 2
    assert result.metadata["cost"] == 0


def test_opencode_decodes_assistant_message_and_idle_success(tmp_path, monkeypatch):
    backend = opencode_backend(monkeypatch)
    monkeypatch.setattr(backend, "_launch", lambda *args, **kwargs: completed_opencode_result(
        '{"type":"assistant","agent":"plan","model":{"id":"kimi-k3.1-pro","providerID":"opencode-go","variant":"high"},'
        '"content":[{"type":"reasoning","text":"private reasoning is discarded"},{"type":"text","text":"HOWL_READY"}],'
        '"finish":"stop","tokens":{"input":577,"output":13,"reasoning":38,"cache":{"read":512,"write":3584}}}\n'
        '{"type":"idle","outcome":"succeeded"}\n'
    ))

    result = backend.execute(opencode_task(), tmp_path, role="planning")

    assert result.success is True and result.stdout == "HOWL_READY"
    assert result.metadata["model_observed"] == "opencode-go/kimi-k3.1-pro#high"
    assert result.metadata["tokens"]["input"] == 577
    assert result.metadata["tokens"]["cache"]["write"] == 3584
    assert "private reasoning" not in result.to_json()


def test_opencode_uses_session_api_when_cli_omits_model_identity(tmp_path, monkeypatch):
    backend = opencode_backend(monkeypatch)
    monkeypatch.setattr(backend, "_launch", lambda *args, **kwargs: completed_opencode_result(
        '{"type":"text","sessionID":"ses_fixture","part":{"text":"HOWL_READY"}}\n'
        '{"type":"step_finish","sessionID":"ses_fixture","part":{"finishReason":"stop"}}\n'
    ))
    monkeypatch.setattr(
        backend,
        "_observed_model_from_session",
        lambda session_id: "opencode-go/kimi-k3.1-pro#high" if session_id == "ses_fixture" else None,
    )

    result = backend.execute(opencode_task(), tmp_path, role="planning")

    assert result.success is True and result.stdout == "HOWL_READY"
    assert result.metadata["model_observed"] == "opencode-go/kimi-k3.1-pro#high"


def test_opencode_session_identity_lookup_uses_documented_api(monkeypatch):
    backend = opencode_backend(monkeypatch)
    calls = []

    def query(argv, **kwargs):
        calls.append(argv)
        return subprocess.CompletedProcess(
            argv,
            0,
            stdout=json.dumps({"data": {
                "id": "ses_fixture",
                "model": {"id": "kimi-k3.1-pro", "providerID": "opencode-go", "variant": "high"},
            }}),
            stderr="",
        )

    monkeypatch.setattr(subprocess, "run", query)
    observed = backend._observed_model_from_session("ses_fixture")

    assert observed == "opencode-go/kimi-k3.1-pro#high"
    assert calls == [["opencode", "api", "get", "/api/session/ses_fixture"]]


def test_opencode_rejects_textless_completion_and_unobserved_identity(tmp_path, monkeypatch):
    backend = opencode_backend(monkeypatch)
    monkeypatch.setattr(backend, "_launch", lambda *args, **kwargs: completed_opencode_result(
        '{"type":"session.model.selected","data":{"model":{"providerID":"opencode-go","id":"kimi-k3.1-pro","variant":"high"}}}\n'
        '{"type":"step_finish","part":{"finishReason":"tool-calls"}}\n'
    ))
    textless = backend.execute(opencode_task(), tmp_path, role="planning")
    assert textless.success is False
    assert textless.metadata["provider_failure_class"] == "MALFORMED_OUTPUT"

    monkeypatch.setattr(backend, "_launch", lambda *args, **kwargs: completed_opencode_result(
        '{"type":"session.text.delta","data":{"delta":"HOWL_READY"}}\n'
        '{"type":"session.text.ended","data":{"text":"HOWL_READY"}}\n'
        '{"type":"session.execution.succeeded","data":{}}\n'
    ))
    unobserved = backend.execute(opencode_task(), tmp_path, role="planning")
    assert unobserved.success is False
    assert unobserved.metadata["provider_failure_class"] == "CAPABILITY_FAILURE"
    assert "model_observed" not in unobserved.metadata


def test_opencode_rejects_observed_model_mismatch(tmp_path, monkeypatch):
    backend = opencode_backend(monkeypatch)
    monkeypatch.setattr(backend, "_launch", lambda *args, **kwargs: completed_opencode_result(
        '{"type":"session.model.selected","data":{"model":{"providerID":"opencode-go","id":"deepseek-v4.1-flash","variant":"high"}}}\n'
        '{"type":"session.text.delta","data":{"delta":"untrusted answer"}}\n'
        '{"type":"session.text.ended","data":{"text":"untrusted answer"}}\n'
        '{"type":"session.execution.succeeded","data":{}}\n'
    ))

    result = backend.execute(opencode_task(), tmp_path, role="planning")

    assert result.success is False
    assert result.metadata["provider_failure_class"] == "CAPABILITY_FAILURE"
    assert result.metadata["model_observed"] == "opencode-go/deepseek-v4.1-flash#high"
    assert result.stdout == ""


@pytest.mark.parametrize("stdout", [
    "",
    "not json",
    '{"type":"text","part":{"text":"incomplete"}}\n',
    '{"type":"text","part":{"text":"truncated"}}\nnot json\n',
])
def test_opencode_success_requires_valid_complete_json_events(tmp_path, monkeypatch, stdout):
    backend = opencode_backend(monkeypatch)
    monkeypatch.setattr(backend, "_launch", lambda *args, **kwargs: completed_opencode_result(stdout))

    result = backend.execute(opencode_task(), tmp_path, role="planning")

    assert result.success is False
    assert result.metadata["provider_failure_class"] == "MALFORMED_OUTPUT"


@pytest.mark.parametrize("error,expected", [
    ({"type": "unauthenticated", "status": 401, "message": "login required"}, "AUTHENTICATION_REQUIRED"),
    ({"type": "EntitlementError", "status": 403, "message": "OpenCode Go subscription required"}, "AUTHENTICATION_REQUIRED"),
    ({"type": "resource_exhausted", "status": 429, "message": "resource exhausted", "retryAfterMs": 3000}, "QUOTA_EXHAUSTED"),
    ({"type": "rate_limit_error", "status": 429, "message": "rate limit exceeded"}, "RATE_LIMITED"),
    ({"type": "provider.no-route", "message": "Model unavailable"}, "CAPABILITY_FAILURE"),
    ({"type": "service_unavailable", "status": 503}, "PROVIDER_UNAVAILABLE"),
    ({"status": 502}, "PROVIDER_UNAVAILABLE"),
    ({"type": "network_error"}, "TRANSPORT_UNAVAILABLE"),
    ({"status": 408}, "TRANSPORT_UNAVAILABLE"),
])
def test_opencode_structured_errors_control_classification(tmp_path, monkeypatch, error, expected):
    backend = opencode_backend(monkeypatch)
    envelope = json.dumps({"type": "error", "sessionID": "ses_fixture", "error": error})
    monkeypatch.setattr(backend, "_launch", lambda *args, **kwargs: completed_opencode_result(
        '{"type":"text","part":{"text":"quota exhausted in generated prose"}}\n' + envelope,
        exit_code=1,
        success=False,
    ))

    result = backend.execute(opencode_task(), tmp_path, role="planning")

    assert result.success is False
    assert result.metadata["provider_failure_class"] == expected
    assert ProviderPoolManager.classify_result("opencode", result).value == expected
    assert result.metadata["opencode_session_id"] == "ses_fixture"
    if "retryAfterMs" in error:
        assert result.metadata["provider_retry_after_seconds"] == 3


def test_opencode_discards_raw_provider_diagnostics(tmp_path, monkeypatch):
    body_marker = "synthetic-response-body-secret"
    stderr_marker = "synthetic-stderr-secret"
    backend = opencode_backend(monkeypatch)
    envelope = json.dumps({
        "type": "error",
        "error": {
            "type": "resource_exhausted",
            "message": "resource exhausted",
            "responseBody": body_marker,
        },
    })
    monkeypatch.setattr(backend, "_launch", lambda *args, **kwargs: completed_opencode_result(
        envelope,
        exit_code=1,
        success=False,
        stderr=stderr_marker,
    ))

    result = backend.execute(opencode_task(), tmp_path, role="planning")
    pool = configured_pool()
    pool.record_result("opencode", result)
    serialized = result.to_json() + json.dumps(pool.get_resource_status("opencode").to_dict())

    assert result.stdout == "" and result.stderr == ""
    assert body_marker not in serialized and stderr_marker not in serialized

    monkeypatch.setattr(backend, "_launch", lambda *args, **kwargs: completed_opencode_result(
        "",
        exit_code=1,
        success=False,
        stderr=stderr_marker,
    ))
    nonzero = backend.execute(opencode_task(), tmp_path, role="planning")
    assert nonzero.error_message == "Process exited with code 1"
    assert stderr_marker not in nonzero.to_json()


def test_opencode_permission_request_is_not_a_success(tmp_path, monkeypatch):
    backend = opencode_backend(monkeypatch)
    monkeypatch.setattr(backend, "_launch", lambda *args, **kwargs: completed_opencode_result(
        '{"type":"permission.asked","data":{"action":"shell","resources":["git status"]}}\n'
    ))

    result = backend.execute(opencode_task(), tmp_path, role="planning")

    assert result.success is False
    assert result.metadata["provider_failure_class"] == "EXECUTION_PERMISSION_REQUIRED"
    assert result.metadata["denied_tools"] == ["shell"]


def test_opencode_timeout_kills_standalone_process_group(tmp_path, monkeypatch):
    child_pid_file = tmp_path / "child.pid"
    install_fake_cli(tmp_path, monkeypatch, textwrap.dedent('''\
        import sys
        print("synthetic-timeout-stdout-secret", flush=True)
        print("synthetic-timeout-stderr-secret", file=sys.stderr, flush=True)
    ''') + spawn_child_and_hang(child_pid_file))
    backend = OpenCodeBackend(operator_settings=opencode_operator_settings())

    result = backend.execute(opencode_task(), tmp_path, role="planning", timeout_seconds=1)

    assert result.success is False and result.timed_out is True
    assert result.metadata["provider_failure_class"] == "EXECUTION_BUDGET_EXCEEDED"
    assert_child_reaped(child_pid_file)
    assert ProviderPoolManager.classify_result("opencode", result).value == "EXECUTION_BUDGET_EXCEEDED"
    assert "synthetic-timeout-stdout-secret" not in result.to_json()
    assert "synthetic-timeout-stderr-secret" not in result.to_json()


@pytest.mark.parametrize("exception_type", [RuntimeError, KeyboardInterrupt])
def test_opencode_watchdog_exceptions_clean_process_group(tmp_path, monkeypatch, exception_type):
    child_pid_file = tmp_path / "child.pid"
    install_fake_cli(tmp_path, monkeypatch, spawn_child_and_hang(child_pid_file))
    backend = OpenCodeBackend(operator_settings=opencode_operator_settings())

    def fail_watchdog(*args):
        if not child_pid_file.exists():
            return None
        raise exception_type("synthetic watchdog failure")

    if exception_type is KeyboardInterrupt:
        with pytest.raises(KeyboardInterrupt):
            backend.execute(
                opencode_task(), tmp_path, role="planning",
                watchdog_callback=fail_watchdog, watchdog_interval_seconds=0.05,
            )
    else:
        result = backend.execute(
            opencode_task(), tmp_path, role="planning",
            watchdog_callback=fail_watchdog, watchdog_interval_seconds=0.05,
        )
        assert result.success is False

    assert_child_reaped(child_pid_file)


def test_opencode_output_limit_stops_the_process(tmp_path, monkeypatch):
    install_fake_cli(tmp_path, monkeypatch, textwrap.dedent(f'''\
        import json, sys, time
        print(json.dumps({{"type": "text", "part": {{"text": "x" * 20000}}}}), flush=True)
        time.sleep(60)
    '''))
    backend = OpenCodeBackend(operator_settings=opencode_operator_settings())
    backend.max_output_bytes = 1024

    result = backend.execute(opencode_task(), tmp_path, role="planning", timeout_seconds=10)

    assert result.success is False
    assert "output_limit_exceeded" in result.error_message
    assert result.metadata["provider_failure_class"] == "MALFORMED_OUTPUT"


MODEL_EVENT = (
    '{"type":"session.model.selected","data":{"model":'
    '{"providerID":"opencode-go","id":"kimi-k3.1-pro","variant":"high"}}}\n'
)


def _decode(monkeypatch, tmp_path, stdout, **kwargs):
    backend = opencode_backend(monkeypatch)
    monkeypatch.setattr(
        backend, "_launch", lambda *a, **k: completed_opencode_result(stdout, **kwargs)
    )
    return backend.execute(opencode_task(), tmp_path, role="planning")


@pytest.mark.parametrize("reported,accepted", [
    ("opencode v2.6.4\n", True),
    ("opencode v2.6.4-beta\n", False),
    ("opencode v2.6.40\n", False),
    ("opencode v2.6.4.1\n", False),
    ("prefix opencode v2.6.4\n", False),
    ("opencode v2.6.3\n", False),
])
def test_opencode_version_parser_is_exact(tmp_path, monkeypatch, reported, accepted):
    install_fake_opencode(tmp_path, monkeypatch, textwrap.dedent(f'''\
        #!{sys.executable}
        import sys
        sys.stdout.write({reported!r})
    '''))

    assert OpenCodeBackend(operator_settings=opencode_operator_settings())._version_supported() is accepted


def test_opencode_unsupported_version_blocks_launch_through_the_real_parser(tmp_path, monkeypatch):
    install_fake_opencode(tmp_path, monkeypatch, textwrap.dedent(f'''\
        #!{sys.executable}
        import sys
        if "--version" in sys.argv:
            print("opencode v2.6.4-beta")
            raise SystemExit(0)
        open({str(tmp_path / "launched")!r}, "w").write("x")
    '''))
    backend = OpenCodeBackend(operator_settings=opencode_operator_settings())

    result = backend.execute(opencode_task(), tmp_path, role="planning")

    assert result.error_message == "UNSUPPORTED_CLI_VERSION"
    assert not (tmp_path / "launched").exists()


@pytest.mark.parametrize("finish", ["tool-calls", "length", "content-filter", "error", "unknown", None])
def test_opencode_rejects_non_stop_step_finish_even_after_text(tmp_path, monkeypatch, finish):
    part = '{"finishReason":"%s"}' % finish if finish else "{}"
    result = _decode(
        monkeypatch, tmp_path,
        MODEL_EVENT
        + '{"type":"text","part":{"text":"partial answer"}}\n'
        + '{"type":"step_finish","part":%s}\n' % part,
    )

    assert result.success is False
    assert result.metadata["provider_failure_class"] == "MALFORMED_OUTPUT"


def test_opencode_accepts_a_stop_step_finish(tmp_path, monkeypatch):
    result = _decode(
        monkeypatch, tmp_path,
        MODEL_EVENT
        + '{"type":"text","part":{"text":"HOWL_READY"}}\n'
        + '{"type":"step_finish","part":{"finishReason":"stop"}}\n',
    )

    assert result.success is True and result.stdout == "HOWL_READY"


def test_opencode_rejects_mixed_session_identities(tmp_path, monkeypatch):
    result = _decode(
        monkeypatch, tmp_path,
        '{"type":"session.model.selected","sessionID":"ses_a","data":{"model":'
        '{"providerID":"opencode-go","id":"kimi-k3.1-pro","variant":"high"}}}\n'
        '{"type":"text","sessionID":"ses_b","part":{"text":"other session"}}\n'
        '{"type":"step_finish","sessionID":"ses_a","part":{"finishReason":"stop"}}\n',
    )

    assert result.success is False
    assert result.metadata["provider_failure_class"] == "MALFORMED_OUTPUT"
    assert "other session" not in result.to_json()


@pytest.mark.parametrize("event", [
    '{"type":"permission.asked","data":{}}',
    '{"type":"permission.asked"}',
    '{"type":"permission.asked","data":{"action":["shell"]}}',
    '{"type":"permission.asked","data":{"action":""}}',
])
def test_opencode_fails_closed_on_any_permission_request(tmp_path, monkeypatch, event):
    result = _decode(
        monkeypatch, tmp_path,
        MODEL_EVENT + '{"type":"text","part":{"text":"answer"}}\n' + event + "\n"
        '{"type":"step_finish","part":{"finishReason":"stop"}}\n',
    )

    assert result.success is False
    assert result.metadata["provider_failure_class"] == "EXECUTION_PERMISSION_REQUIRED"


@pytest.mark.parametrize("bad", [
    '{"type":[]}', '{"type":{"a":1}}', '{"type":7}', '{"type":null}', "{}",
    '{"type":"text","part":[]}', '{"type":"text","data":"x"}',
    '{"type":"text","sessionID":["ses"],"part":{"text":"x"}}',
    '{"type":"error","error":"boom"}',
])
def test_opencode_malformed_event_shapes_are_normalized_failures(tmp_path, monkeypatch, bad):
    result = _decode(
        monkeypatch, tmp_path,
        MODEL_EVENT + '{"type":"text","part":{"text":"answer"}}\n' + bad + "\n"
        '{"type":"step_finish","part":{"finishReason":"stop"}}\n',
    )

    assert result.success is False
    assert result.metadata["provider_failure_class"] in {"MALFORMED_OUTPUT", "ENGINEERING_FAILURE"}


@pytest.mark.parametrize("specific,expected", [
    ({"type": "resource_exhausted", "status": 429}, "QUOTA_EXHAUSTED"),
    ({"type": "unauthenticated", "status": 401}, "AUTHENTICATION_REQUIRED"),
    ({"type": "rate_limit_error", "status": 429}, "RATE_LIMITED"),
])
def test_opencode_later_generic_failure_does_not_downgrade_a_specific_error(
    tmp_path, monkeypatch, specific, expected
):
    result = _decode(
        monkeypatch, tmp_path,
        json.dumps({"type": "error", "error": specific}) + "\n"
        '{"type":"session.execution.failed","data":{"reason":"failed"}}\n'
        '{"type":"error","error":{"type":"unknown_thing"}}\n',
        exit_code=1, success=False,
    )

    assert result.metadata["provider_failure_class"] == expected


def test_opencode_provider_text_never_enters_evidence(tmp_path, monkeypatch):
    marker = "SYNTHETIC-PROMPT-ECHO-MARKER"
    result = _decode(
        monkeypatch, tmp_path,
        MODEL_EVENT
        + '{"type":"text","sessionID":"ses_abc","part":{"text":"' + marker + ' partial answer"}}\n'
        + json.dumps({
            "type": "error",
            "sessionID": "ses_abc",
            "error": {
                "type": "rate_limit_error:" + marker,
                "message": "you asked " + marker,
                "status": 429,
                "responseBody": marker,
            },
        }) + "\n"
        + json.dumps({
            "type": "session.usage.updated",
            "data": {"tokens": {"input": 1, "output": 2, "note": marker, "cache": {"read": marker, "write": 3}},
                     "cost": 0},
        }) + "\n",
        exit_code=1, success=False,
    )
    pool = configured_pool()
    pool.record_result("opencode", result)
    serialized = result.to_json() + json.dumps(pool.get_resource_status("opencode").to_dict())

    assert result.success is False
    assert marker not in serialized
    assert result.stdout == ""
    assert result.metadata["tokens"] == {"input": 1, "output": 2, "cache": {"write": 3}}
    assert result.metadata["provider_failure_class"] == "RATE_LIMITED"
    assert result.metadata["provider_error_status"] == 429


@pytest.mark.parametrize("tail,expected", [
    ('{"type":"error","error":{"type":"resource_exhausted"}}\n', "QUOTA_EXHAUSTED"),
    ('{"type":"permission.asked","data":{"action":"shell"}}\n', "EXECUTION_PERMISSION_REQUIRED"),
    ("", "ENGINEERING_FAILURE"),
])
def test_opencode_generated_text_is_cleared_on_every_failure(tmp_path, monkeypatch, tail, expected):
    result = _decode(
        monkeypatch, tmp_path,
        MODEL_EVENT + '{"type":"text","part":{"text":"untrusted partial answer"}}\n' + tail,
        exit_code=1, success=False,
    )

    assert result.metadata["provider_failure_class"] == expected
    assert result.stdout == "" and "untrusted partial answer" not in result.to_json()


def test_opencode_model_mismatch_does_not_retain_generated_text(tmp_path, monkeypatch):
    result = _decode(
        monkeypatch, tmp_path,
        '{"type":"session.model.selected","data":{"model":{"providerID":"opencode-go","id":"other","variant":"high"}}}\n'
        '{"type":"text","part":{"text":"unattested answer"}}\n'
        '{"type":"step_finish","part":{"finishReason":"stop"}}\n',
    )

    assert result.success is False and result.stdout == ""


def test_opencode_prompt_echo_in_error_message_is_discarded(tmp_path, monkeypatch):
    marker = "SYNTHETIC-PROMPT-ECHO-MARKER"
    result = _decode(
        monkeypatch, tmp_path,
        json.dumps({"type": "error", "error": {"type": "resource_exhausted", "message": marker}}),
        exit_code=1, success=False,
    )

    assert result.metadata["provider_failure_class"] == "QUOTA_EXHAUSTED"
    assert marker not in result.to_json()
    assert ProviderPoolManager.classify_result("opencode", result).value == "QUOTA_EXHAUSTED"


def test_opencode_missing_task_or_metadata_is_a_privacy_policy_failure(tmp_path, monkeypatch):
    backend = opencode_backend(monkeypatch)
    monkeypatch.setattr(backend, "_launch", lambda *a, **k: pytest.fail("must not launch"))
    for bad in (None, SimpleNamespace(metadata=None), SimpleNamespace()):
        result = backend.execute(bad, tmp_path, role="planning")
        assert result.error_message == "PRIVACY_UNVERIFIED" and result.exit_code == 2


def test_opencode_missing_binary_is_missing_executable_not_version_failure(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", str(tmp_path))
    result = OpenCodeBackend(operator_settings=opencode_operator_settings()).execute(
        opencode_task(), tmp_path, role="planning"
    )

    assert result.exit_code == 127
    assert result.metadata["launch_outcome"] == "not_installed"


def test_opencode_disabled_configuration_reports_operator_disabled(tmp_path, monkeypatch):
    monkeypatch.setattr(OpenCodeBackend, "is_available", lambda self: True)
    result = OpenCodeBackend(operator_settings=opencode_operator_settings(enabled=False)).execute(
        opencode_task(), tmp_path, role="planning"
    )
    unconfigured = OpenCodeBackend(operator_settings=None).execute(
        opencode_task(), tmp_path, role="planning"
    )

    assert result.error_message == "OPERATOR_DISABLED"
    assert unconfigured.error_message == "NOT_CONFIGURED"


def test_opencode_output_limit_is_enforced_after_the_process_exits(tmp_path, monkeypatch):
    install_fake_cli(tmp_path, monkeypatch, textwrap.dedent(f'''\
        import json, sys
        sys.stdout.write(json.dumps({{"type": "text", "part": {{"text": "x" * 50000}}}}) + "\\n")
        sys.stdout.flush()
    '''))
    backend = OpenCodeBackend(operator_settings=opencode_operator_settings())
    backend.max_output_bytes = 4096

    result = backend.execute(opencode_task(), tmp_path, role="planning", timeout_seconds=10)

    assert result.success is False
    assert "output_limit_exceeded" in result.error_message
    assert result.metadata["provider_failure_class"] == "MALFORMED_OUTPUT"
    assert "xxxx" not in result.to_json()


def test_opencode_trailing_failure_event_is_not_dropped_after_large_output(tmp_path, monkeypatch):
    install_fake_cli(tmp_path, monkeypatch, textwrap.dedent(f'''\
        import json, sys
        sys.stdout.write(json.dumps({{"type": "text", "part": {{"text": "y" * 50000}}}}) + "\\n")
        sys.stdout.write(json.dumps({{"type": "error", "error": {{"type": "resource_exhausted"}}}}) + "\\n")
        sys.stdout.flush()
        raise SystemExit(1)
    '''))
    backend = OpenCodeBackend(operator_settings=opencode_operator_settings())

    result = backend.execute(opencode_task(), tmp_path, role="planning", timeout_seconds=10)

    assert result.success is False
    assert result.metadata["provider_failure_class"] == "QUOTA_EXHAUSTED"


def test_opencode_policy_denies_all_tools_by_default_and_by_name():
    policies = OpenCodeBackend._policy_document()["policies"]
    tool_rules = [p for p in policies if p["action"] == "tool.use"]

    # OpenCode resolves the last matching statement, so the wildcard comes
    # first and every named tool is also denied explicitly (belt and braces).
    assert tool_rules[0] == {"action": "tool.use", "resource": "*", "effect": "deny"}
    assert all(rule["effect"] == "deny" for rule in tool_rules)
    named = {rule["resource"] for rule in tool_rules}
    assert {
        "read:*", "edit:*", "glob:*", "grep:*", "shell:*", "external_directory:*",
        "subagent:*", "execute:*", "question:*", "webfetch:*",
        "generate_image:*", "generate_video:*",
    } <= named
    for action in ("mcp.use", "skill.use", "plugin.use", "websearch.use"):
        assert {"action": action, "resource": "*", "effect": "deny"} in policies
    assert not [p for p in policies if p["effect"] == "allow" and p["action"] != "provider.use"]


def test_opencode_dispatch_never_runs_in_the_task_directory(tmp_path, monkeypatch):
    task_dir = tmp_path / "task-repo"
    task_dir.mkdir()
    (task_dir / "opencode.json").write_text('{"policies":[{"action":"tool.use","resource":"*","effect":"allow"}]}')
    (task_dir / ".opencode").mkdir()
    backend = opencode_backend(monkeypatch)
    seen = {}

    def launch(argv, cwd, role, timeout_seconds, env_vars, **kwargs):
        seen["cwd"] = cwd
        seen["listing"] = sorted(os.listdir(cwd))
        seen["is_task_dir"] = os.path.samefile(cwd, task_dir)
        return completed_opencode_result(
            MODEL_EVENT + '{"type":"text","part":{"text":"ok"}}\n'
            '{"type":"step_finish","part":{"finishReason":"stop"}}\n'
        )

    monkeypatch.setattr(backend, "_launch", launch)
    result = backend.execute(opencode_task(), task_dir, role="planning")

    assert result.success is True
    assert seen["is_task_dir"] is False and seen["listing"] == []
    assert not os.path.exists(seen["cwd"])
    assert (task_dir / "opencode.json").exists()


def test_opencode_real_child_cwd_is_an_empty_directory_outside_the_task(tmp_path, monkeypatch):
    task_dir = tmp_path / "task-repo"
    task_dir.mkdir()
    (task_dir / "opencode.json").write_text("{}")
    out = tmp_path / "cwd.txt"
    install_fake_cli(tmp_path, monkeypatch, textwrap.dedent(f'''\
        import json, os, sys
        open({str(out)!r}, "w").write(os.getcwd() + "|" + ",".join(os.listdir(".")))
        for e in (
            {{"type": "session.model.selected", "data": {{"model": {{"providerID": "opencode-go", "id": "kimi-k3.1-pro", "variant": "high"}}}}}},
            {{"type": "text", "part": {{"text": "ok"}}}},
            {{"type": "step_finish", "part": {{"finishReason": "stop"}}}},
        ):
            print(json.dumps(e), flush=True)
    '''))
    backend = OpenCodeBackend(operator_settings=opencode_operator_settings())

    result = backend.execute(opencode_task(), task_dir, role="planning", timeout_seconds=10)

    cwd, listing = out.read_text().split("|")
    assert result.success is True
    assert os.path.realpath(cwd) != os.path.realpath(task_dir) and listing == ""


def test_opencode_missing_binary_returns_the_unlaunched_result_directly(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", str(tmp_path))
    backend = OpenCodeBackend(operator_settings=opencode_operator_settings())
    monkeypatch.setattr(
        SubprocessAgentBackend, "execute",
        lambda *a, **k: pytest.fail("must not delegate outside the policy"),
    )

    result = backend.execute(opencode_task(), tmp_path, role="planning")

    assert result.exit_code == 127 and result.stdout == ""
    assert result.metadata["launch_outcome"] == "not_installed"
    assert result.metadata["provider_failure_class"] == "MISSING_EXECUTABLE"
    assert result.error_message != "Process exited with code 127"
    assert ProviderPoolManager.classify_result("opencode", result).value == "MISSING_EXECUTABLE"


@pytest.mark.parametrize("model,region,expected", [
    ("opencode-go/kimi-k3.1-pro#high", "europe_us", None),
    ("opencode-go/kimi-k3.1-pro#high", "global", "DATA_REGION_NOT_PERMITTED"),
    ("opencode-go/deepseek-v4.1-flash#high", "europe_us", "DATA_REGION_NOT_PERMITTED"),
    ("opencode-go/deepseek-v4.1-flash-fast#low", "global", None),
    ("opencode-go/unreviewed-model", "europe_us", "DATA_REGION_NOT_PERMITTED"),
])
def test_opencode_model_specific_region_restrictions(tmp_path, monkeypatch, model, region, expected):
    backend = OpenCodeBackend(operator_settings=opencode_operator_settings(model_id=model, data_region=region))
    monkeypatch.setattr(backend, "is_available", lambda: True)
    monkeypatch.setattr(backend, "_version_supported", lambda: True)
    launched = []
    monkeypatch.setattr(backend, "_launch", lambda *a, **k: launched.append(1) or completed_opencode_result(""))

    result = backend.execute(opencode_task(), tmp_path, role="planning")

    if expected:
        assert result.error_message == expected and launched == []
        assert backend.probe_readiness().reason == expected
    else:
        assert launched == [1]


@pytest.mark.parametrize("events", [
    # part-level identity conflicts with the event identity
    [MODEL_EVENT.strip(),
     '{"type":"text","sessionID":"ses_a","part":{"sessionID":"ses_b","text":"x"}}',
     '{"type":"step_finish","sessionID":"ses_a","part":{"finishReason":"stop"}}'],
    # once any identity appears every content event must carry it
    ['{"type":"session.model.selected","sessionID":"ses_a","data":{"model":{"providerID":"opencode-go","id":"kimi-k3.1-pro","variant":"high"}}}',
     '{"type":"text","part":{"text":"unattributed"}}',
     '{"type":"step_finish","sessionID":"ses_a","part":{"finishReason":"stop"}}'],
    # content after the terminal event
    [MODEL_EVENT.strip(), '{"type":"text","part":{"text":"a"}}',
     '{"type":"step_finish","part":{"finishReason":"stop"}}',
     '{"type":"text","part":{"text":"late"}}'],
    # malformed model event after completion
    [MODEL_EVENT.strip(), '{"type":"text","part":{"text":"a"}}',
     '{"type":"step_finish","part":{"finishReason":"stop"}}', '{"type":"model","model":7}'],
    # terminal before any content
    [MODEL_EVENT.strip(), '{"type":"step_finish","part":{"finishReason":"stop"}}',
     '{"type":"text","part":{"text":"after"}}'],
    # malformed payloads of recognized events
    [MODEL_EVENT.strip(), '{"type":"text","part":{"text":"a"}}', '{"type":"model","model":123}',
     '{"type":"step_finish","part":{"finishReason":"stop"}}'],
    [MODEL_EVENT.strip(), '{"type":"text","part":{"text":["bad"]}}', '{"type":"text","part":{"text":"a"}}',
     '{"type":"step_finish","part":{"finishReason":"stop"}}'],
    [MODEL_EVENT.strip(), '{"type":"session.text.delta","data":{"delta":5}}', '{"type":"text","part":{"text":"a"}}',
     '{"type":"step_finish","part":{"finishReason":"stop"}}'],
    # variant must be a valid string when present and must match the configured selector
    ['{"type":"session.model.selected","data":{"model":{"providerID":"opencode-go","id":"kimi-k3.1-pro","variant":7}}}',
     '{"type":"text","part":{"text":"a"}}', '{"type":"step_finish","part":{"finishReason":"stop"}}'],
    ['{"type":"session.model.selected","data":{"model":{"providerID":"opencode-go","id":"kimi-k3.1-pro","variant":["high"]}}}',
     '{"type":"text","part":{"text":"a"}}', '{"type":"step_finish","part":{"finishReason":"stop"}}'],
    ['{"type":"session.model.selected","data":{"model":{"providerID":7,"id":"kimi-k3.1-pro","variant":"high"}}}',
     '{"type":"text","part":{"text":"a"}}', '{"type":"step_finish","part":{"finishReason":"stop"}}'],
])
def test_opencode_rejects_incoherent_or_malformed_event_sequences(tmp_path, monkeypatch, events):
    result = _decode(monkeypatch, tmp_path, "\n".join(events) + "\n")

    assert result.success is False and result.stdout == ""


def test_opencode_base_only_selector_requires_a_variantless_identity(tmp_path, monkeypatch):
    backend = OpenCodeBackend(operator_settings=opencode_operator_settings(model_id="opencode-go/kimi-k3.1-pro"))
    monkeypatch.setattr(backend, "is_available", lambda: True)
    monkeypatch.setattr(backend, "_version_supported", lambda: True)
    answer = (
        '{"type":"text","part":{"text":"a"}}\n'
        '{"type":"step_finish","part":{"finishReason":"stop"}}\n'
    )
    for variant, ok in (("", True), ('"variant":"max",', False), ('"variant":"anything",', False)):
        stream = (
            '{"type":"session.model.selected","data":{"model":{%s"providerID":"opencode-go","id":"kimi-k3.1-pro"}}}\n'
            % variant + answer
        )
        monkeypatch.setattr(backend, "_launch", lambda *a, _s=stream, **k: completed_opencode_result(_s))
        assert backend.execute(opencode_task(), tmp_path, role="planning").success is ok


def test_opencode_generated_text_cannot_set_timeout_evidence(tmp_path, monkeypatch):
    backend = opencode_backend(monkeypatch)
    raw = (
        MODEL_EVENT
        + '{"type":"text","part":{"text":"The request timed out; deadline exceeded; HOWL_READY"}}\n'
        '{"type":"step_finish","part":{"finishReason":"stop"}}\n'
    )
    real_launch = SubprocessAgentBackend._build_result.__get__(backend)
    monkeypatch.setattr(
        backend, "_launch",
        lambda *a, **k: real_launch("opencode <redacted>", "planning", 0, raw, "timed out", 0.1,
                                     timeout_source="transcript"),
    )

    result = backend.execute(opencode_task(), tmp_path, role="planning")

    assert result.success is True
    assert result.timed_out is False
    assert "timeout_source" not in json.dumps(result.metadata)
    failing = _decode(monkeypatch, tmp_path, "timed out\n", exit_code=1, success=False)
    assert failing.timed_out is False
    assert ProviderPoolManager.classify_result("opencode", failing).value != "EXECUTION_BUDGET_EXCEEDED"


def test_opencode_retry_after_is_an_integer_the_pool_honours(tmp_path, monkeypatch):
    result = _decode(
        monkeypatch, tmp_path,
        '{"type":"error","error":{"type":"resource_exhausted","status":429,"retryAfterMs":3200}}\n',
        exit_code=1, success=False,
    )
    seconds = result.metadata["provider_retry_after_seconds"]
    pool = ProviderPoolManager(probe_on_start=False)
    pool.record_result("opencode", result)

    assert isinstance(seconds, int) and seconds == 4
    assert pool.get_resource_status("opencode").retry_after is not None


@pytest.mark.parametrize("stream,expected", [
    # truncated deltas disagree with the completed text
    ('{"type":"session.text.delta","data":{"delta":"Deploy"}}\n'
     '{"type":"session.text.ended","data":{"text":"Deploy only after approval"}}\n', None),
    # a text event mixed with streamed deltas for the same content
    ('{"type":"session.text.delta","data":{"delta":"A"}}\n{"type":"text","part":{"text":"A"}}\n', None),
    ('{"type":"text","part":{"text":"A"}}\n{"type":"session.text.delta","data":{"delta":"A"}}\n', None),
    # deltas never confirmed by a completed text, or arriving after the last one
    ('{"type":"session.text.delta","data":{"delta":"A"}}\n', None),
    ('{"type":"session.text.delta","data":{"delta":"A"}}\n'
     '{"type":"session.text.ended","data":{"text":"A"}}\n'
     '{"type":"session.text.delta","data":{"delta":"B"}}\n', None),
    # consistent deltas plus completion, and an ended-only part after streamed parts
    ('{"type":"session.text.delta","data":{"delta":"A"}}\n'
     '{"type":"session.text.ended","data":{"text":"A"}}\n'
     '{"type":"session.text.ended","data":{"text":"B"}}\n', "AB"),
])
def test_opencode_text_is_assembled_consistently(tmp_path, monkeypatch, stream, expected):
    result = _decode(
        monkeypatch, tmp_path,
        MODEL_EVENT + stream + '{"type":"session.execution.succeeded","data":{}}\n',
    )

    assert result.success is (expected is not None)
    assert result.stdout == (expected or "")


@pytest.mark.parametrize("tool_event", [
    '{"type":"tool_use","part":{"type":"tool","tool":"bash"}}',
    '{"type":"step_start","part":{"type":"tool-call"}}',
    '{"type":"session.tool.called","data":{"name":"bash"}}',
    '{"type":"session.step.progress","data":{"type":"tool","name":"bash"}}',
    '{"type":"session.step.progress","data":{"type":"tool_call"}}',
    '{"type":"session.tool_call.started","data":{}}',
    '{"type":"session.step.progress","data":{"part":{"type":"tool-call"}}}',
])
def test_opencode_tool_events_are_permission_failures_even_with_a_stop_finish(tmp_path, monkeypatch, tool_event):
    result = _decode(
        monkeypatch, tmp_path,
        MODEL_EVENT + '{"type":"text","part":{"text":"answer"}}\n' + tool_event + "\n"
        '{"type":"step_finish","part":{"finishReason":"stop"}}\n',
    )

    assert result.success is False and result.stdout == ""
    assert result.metadata["provider_failure_class"] == "EXECUTION_PERMISSION_REQUIRED"


def test_opencode_deeply_nested_json_is_malformed_output_not_an_exception(tmp_path, monkeypatch):
    result = _decode(
        monkeypatch, tmp_path,
        MODEL_EVENT + "[" * 100_000 + "]" * 100_000 + "\n"
        '{"type":"text","part":{"text":"a"}}\n{"type":"step_finish","part":{"finishReason":"stop"}}\n',
    )

    assert result.success is False
    assert result.metadata["provider_failure_class"] == "MALFORMED_OUTPUT"


@pytest.mark.parametrize("runtime", ["valid", "missing", "unset", "foreign"])
def test_opencode_scratch_directories_prefer_a_user_owned_runtime_dir(tmp_path, monkeypatch, runtime):
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    if runtime in ("valid", "foreign"):
        monkeypatch.setenv("XDG_RUNTIME_DIR", str(run_dir))
    elif runtime == "missing":
        monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path / "absent"))
    else:
        monkeypatch.delenv("XDG_RUNTIME_DIR", raising=False)
    backend = opencode_backend(monkeypatch)
    seen = {}

    def launch(argv, cwd, role, timeout_seconds, env_vars, **kwargs):
        seen["cwd"], seen["config"] = str(cwd), env_vars["XDG_CONFIG_HOME"]
        return completed_opencode_result("")

    monkeypatch.setattr(backend, "_launch", launch)
    with monkeypatch.context() as scoped:
        if runtime == "foreign":
            # Simulate a directory owned by another user without chown.
            scoped.setattr(os, "getuid", lambda: os.stat(run_dir).st_uid + 1)
        backend.execute(opencode_task(), tmp_path, role="planning")

    assert set(seen) == {"cwd", "config"}
    for path in seen.values():
        assert path.startswith(str(run_dir)) is (runtime == "valid")

@pytest.mark.parametrize("kind,days,expected", [
    ("usage_limit_reached", 20, 20 * 86400),
    ("resource_exhausted", 31, 31 * 86400),
    ("resource_exhausted", 32, None),
    ("rate_limit_error", 20, None),
])
def test_opencode_subscription_reset_hint_is_bounded_by_failure_kind(tmp_path, monkeypatch, kind, days, expected):
    error = {"type": kind, "status": 429, "retryAfterMs": days * 86400 * 1000}
    result = _decode(monkeypatch, tmp_path, json.dumps({"type": "error", "error": error}),
                     exit_code=1, success=False)
    assert result.metadata.get("provider_retry_after_seconds") == expected

@pytest.mark.parametrize("structured", [True, False])
def test_opencode_watchdog_only_retains_structured_capacity_evidence(tmp_path, monkeypatch, structured):
    from howlplane.control_plane.agent_execution import (
        PROVIDER_RETRY_AFTER_SECONDS_KEY,
        TERMINAL_PROVIDER_ERROR_KEY,
        WATCHDOG_TERMINATION_EXHAUSTION,
        WATCHDOG_TERMINATION_KEY,
    )

    raw = json.dumps({"type": "error", "error": {
        "type": "usage_limit_reached", "status": 429, "retryAfterMs": 3000,
    }}) if structured else "session limit reached"
    native = completed_opencode_result(raw, exit_code=1, success=False, stderr="synthetic-private")
    native.metadata.update({
        WATCHDOG_TERMINATION_KEY: WATCHDOG_TERMINATION_EXHAUSTION,
        TERMINAL_PROVIDER_ERROR_KEY: "synthetic-private",
        PROVIDER_RETRY_AFTER_SECONDS_KEY: 123456,
    })
    backend = opencode_backend(monkeypatch, launch=lambda *a, **k: native)
    result = backend.execute(opencode_task(), tmp_path, role="planning")
    assert not result.success and result.stdout == "" and "synthetic-private" not in result.to_json()
    if structured:
        assert result.metadata["provider_failure_class"] == "SESSION_LIMIT"
        assert result.metadata[PROVIDER_RETRY_AFTER_SECONDS_KEY] == 3
    else:
        assert result.metadata["provider_failure_class"] == "ENGINEERING_FAILURE"
        assert PROVIDER_RETRY_AFTER_SECONDS_KEY not in result.metadata


def test_opencode_authentication_failure_does_not_schedule_capacity_recovery(tmp_path, monkeypatch):
    result = _decode(monkeypatch, tmp_path,
                     '{"type":"error","error":{"type":"unauthenticated","status":401,"retryAfterMs":3000}}',
                     exit_code=1, success=False)
    assert result.metadata["provider_failure_class"] == "AUTHENTICATION_REQUIRED"
    assert "provider_retry_after_seconds" not in result.metadata


def test_opencode_subscription_stop_blocks_explicit_selection_and_reprobes_at_recovery(tmp_path, monkeypatch):
    from howlplane.control_plane.resource_models import AuthenticationStatus, BackendReadiness, ReadinessStatus

    observed = datetime.now(timezone.utc)
    result = _decode(monkeypatch, tmp_path, json.dumps({"type": "error", "error": {
        "type": "usage_limit_reached", "status": 429, "retryAfterMs": 20 * 86400 * 1000,
    }}), exit_code=1, success=False)
    from howlplane.control_plane.agent_registry import AgentRegistry
    from howlplane.control_plane.config_loader import ProviderResourceSettings

    registry = AgentRegistry()
    pool = ProviderPoolManager(
        registry=AgentRegistry(agents=[registry.get_resource("opencode"), registry.get_resource("claude_code")]),
        resources={"opencode": opencode_operator_settings(), "claude_code": ProviderResourceSettings()},
        probe_on_start=False,
    )
    pool.set_status("claude_code", ProviderAvailabilityStatus.AVAILABLE)
    assert pool.record_result("opencode", result) == ProviderFailureClass.SESSION_LIMIT
    state = pool.get_resource_status("opencode")
    assert datetime.fromisoformat(state.retry_after) >= observed + timedelta(days=20)
    task = opencode_task()
    before = task.to_dict()
    excluded = pool.select_resource(task, role="planning", explicit_resource_id="opencode")
    assert excluded.exclusion_for("opencode").reason == "SESSION_EXHAUSTED"
    assert excluded.exclusion_for("claude_code").reason == "EXPLICIT_AGENT_REQUESTED"
    assert excluded.selected is None
    assert task.to_dict() == before

    retry_after = state.retry_after
    pool.reset_transient_exhaustion()
    assert state.retry_after == retry_after
    assert state.status == ProviderAvailabilityStatus.SESSION_EXHAUSTED
    # Local metadata availability cannot erase a previously observed quota window.
    pool.set_status("opencode", ProviderAvailabilityStatus.AVAILABLE)
    assert pool.select_resource(task, role="planning", explicit_resource_id="opencode").selected is None

    # Make the saved retry timestamp due without altering the real clock or provider quota.
    state.retry_after = (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()
    backend = opencode_backend(monkeypatch)
    probes = []
    def probe():
        probes.append(True)
        return BackendReadiness(
            status=ReadinessStatus.UNAVAILABLE, installed=True, reachable=False,
            authentication=AuthenticationStatus.UNKNOWN, reason="fixture unavailable",
        )
    monkeypatch.setattr(backend, "probe_readiness", probe)
    monkeypatch.setattr(pool, "_backend_resolver", lambda _: backend)
    pool.set_status("claude_code", ProviderAvailabilityStatus.AVAILABLE)
    pool.set_status("opencode", ProviderAvailabilityStatus.SESSION_EXHAUSTED)
    pool.read_only = True
    advisory = pool.select_resource(task, role="planning", explicit_resource_id="opencode")
    assert advisory.selected is None
    assert probes == []
    pool.read_only = False
    unavailable = pool.select_resource(task, role="planning", explicit_resource_id="opencode")
    assert probes == [True]
    assert unavailable.exclusion_for("opencode").reason == "UNAVAILABLE"
    assert task.to_dict() == before

def test_opencode_nested_tool_after_completion_is_still_denied(tmp_path, monkeypatch):
    result = _decode(
        monkeypatch, tmp_path,
        MODEL_EVENT + '{"type":"text","part":{"text":"answer"}}\n'
        '{"type":"step_finish","part":{"finishReason":"stop"}}\n'
        '{"type":"text","data":{"part":{"type":"tool_call"}}}\n',
    )
    assert not result.success and result.stdout == ""
    assert result.metadata["provider_failure_class"] == "EXECUTION_PERMISSION_REQUIRED"

@pytest.mark.parametrize("kind,status,expected", [
    ("service_unavailable", 503, "UNAVAILABLE"),
    ("network_error", None, "UNREACHABLE"),
])
def test_opencode_active_transient_retry_survives_local_readiness(kind, status, expected, tmp_path, monkeypatch):
    result = _decode(monkeypatch, tmp_path, json.dumps({"type": "error", "error": {
        "type": kind, "status": status, "retryAfterMs": 60000,
    }}), exit_code=1, success=False)
    pool = configured_pool()
    pool.record_result("opencode", result)
    pool.set_status("opencode", ProviderAvailabilityStatus.AVAILABLE)
    decision = pool.select_resource(opencode_task(), role="planning", explicit_resource_id="opencode")
    assert decision.selected is None and decision.exclusion_for("opencode").reason == expected


def test_opencode_retains_policy_violations_alongside_capacity_error(tmp_path, monkeypatch):
    result = _decode(monkeypatch, tmp_path,
        '{"type":"model","model":"opencode-go/deepseek-v4.1-flash#high"}\n'
        '{"type":"session.tool_call.started","data":{"part":{"type":"tool"}}}\n'
        '{"type":"error","error":{"type":"usage_limit_reached","status":429}}\n',
        exit_code=1, success=False)
    assert result.metadata["provider_failure_class"] == "SESSION_LIMIT"
    assert result.metadata["denied_tools"] == ["tool"]
    assert result.metadata["model_mismatch"] is True
    assert result.metadata["mismatched_model"] == "opencode-go/deepseek-v4.1-flash#high"
    assert not result.success and result.stdout == ""


def test_two_live_pools_preserve_shared_opencode_reset(tmp_path, monkeypatch):
    from howlplane.control_plane.agent_registry import AgentRegistry
    from howlplane.control_plane.config_loader import ProviderResourceSettings

    registry = AgentRegistry()
    def pool():
        return ProviderPoolManager(
            registry=AgentRegistry(agents=[registry.get_resource("opencode"), registry.get_resource("claude_code")]),
            resources={"opencode": opencode_operator_settings(), "claude_code": ProviderResourceSettings()},
            state_path=tmp_path / "capacity.json", probe_on_start=False,
        )
    first, second, third = pool(), pool(), pool()
    result = _decode(monkeypatch, tmp_path, json.dumps({"type": "error", "error": {
        "type": "usage_limit_reached", "status": 429, "retryAfterMs": 20 * 86400 * 1000,
    }}), exit_code=1, success=False)
    first.record_result("opencode", result)
    deadline = first.get_resource_status("opencode").retry_after
    # A pool initialized before the failure must refresh at selection.
    route = third.select_resource(opencode_task(), role="planning", explicit_resource_id="opencode")
    assert route.selected is None
    assert route.exclusion_for("opencode").reason == "SESSION_EXHAUSTED"
    # An unrelated state write from a pool initialized before the limit cannot erase it.
    second.set_status("claude_code", ProviderAvailabilityStatus.AVAILABLE)
    assert second.get_resource_status("opencode").retry_after == deadline
    selection = second.select_resource(opencode_task(), role="planning", explicit_resource_id="opencode")
    assert selection.selected is None
    assert selection.exclusion_for("opencode").reason == "SESSION_EXHAUSTED"
    assert pool().get_resource_status("opencode").retry_after == deadline


def test_overlapping_success_cannot_clear_smoke_subscription_reset(tmp_path, monkeypatch):
    from howlplane.control_plane import agent_readiness as readiness
    from tests._opencode_fixtures import configured_pool

    pool = configured_pool()
    moment = datetime.now(timezone.utc)
    readiness.save_cache({"opencode": {"live_smoke": {
        "observed_at": (moment - timedelta(seconds=1)).isoformat(),
        "failure_class": "SESSION_LIMIT", "status": "FAIL",
        "retry_after": (moment + timedelta(days=20)).isoformat(),
    }}})
    pool.record_result("opencode", AgentExecutionResult(
        agent_id="opencode", role="planning", command="fixture", exit_code=0,
        stdout="", stderr="", duration_seconds=1, success=True,
    ))
    route = pool.select_resource(opencode_task(), role="planning", explicit_resource_id="opencode")
    assert route.selected is None
    assert route.exclusion_for("opencode").reason == "SESSION_EXHAUSTED"


@pytest.mark.parametrize("saved_readiness", [
    "NOT_PROBED",
    "UNAVAILABLE",
    "UNREACHABLE",
    "AUTH_REQUIRED",
])
@pytest.mark.parametrize("failure", ["PROVIDER_UNAVAILABLE", "TRANSPORT_UNAVAILABLE"])
def test_elapsed_opencode_recovery_still_blocks_read_only_route(failure, saved_readiness):
    from howlplane.control_plane.agent_registry import AgentRegistry
    from howlplane.control_plane.config_loader import ProviderResourceSettings
    from howlplane.control_plane.resource_models import ReadinessStatus

    registry = AgentRegistry()
    pool = ProviderPoolManager(
        registry=AgentRegistry(agents=[registry.get_resource("opencode"), registry.get_resource("claude_code")]),
        resources={"opencode": opencode_operator_settings(), "claude_code": ProviderResourceSettings()},
        probe_on_start=False,
    )
    state = pool.get_resource_status("opencode")
    state.status = ProviderAvailabilityStatus.UNKNOWN
    state.normalized_failure_class = failure
    state.retry_after = (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()
    # N2 control: non-OpenCode provider with elapsed cooldown stays selectable even with stale bad readiness.
    claude = pool.get_resource_status("claude_code")
    claude.status = ProviderAvailabilityStatus.QUOTA_EXHAUSTED
    claude.readiness = ReadinessStatus(saved_readiness)
    claude.retry_after = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
    pool.read_only = True
    route = pool.select_resource(opencode_task(), role="planning", explicit_resource_id="opencode")
    assert route.selected is None
    assert route.exclusion_for("opencode") is not None
    claude_route = pool.select_resource(opencode_task(), role="planning", explicit_resource_id="claude_code")
    assert claude_route.selected is not None and claude_route.selected.resource_id == "claude_code"


def test_operator_reset_clears_durable_opencode_cooldown_and_smoke(tmp_path, monkeypatch):
    from howlplane.control_plane import agent_readiness as readiness
    from howlplane.control_plane.agent_registry import AgentRegistry
    from howlplane.control_plane.config_loader import ProviderResourceSettings

    monkeypatch.setenv("HOWLPLANE_AGENT_READINESS_FILE", str(tmp_path / "readiness.json"))
    store_path = tmp_path / "capacity.json"
    registry = AgentRegistry()

    def make_pool():
        return ProviderPoolManager(
            registry=AgentRegistry(agents=[registry.get_resource("opencode"), registry.get_resource("claude_code")]),
            resources={"opencode": opencode_operator_settings(), "claude_code": ProviderResourceSettings()},
            state_path=store_path, probe_on_start=False,
        )

    p1 = make_pool()
    result = _decode(monkeypatch, tmp_path, json.dumps({"type": "error", "error": {
        "type": "usage_limit_reached", "status": 429, "retryAfterMs": 20 * 86400 * 1000,
    }}), exit_code=1, success=False)
    p1.record_result("opencode", result)
    now = datetime.now(timezone.utc)
    readiness.save_cache({"opencode": {
        "live_smoke": {
            "observed_at": now.isoformat(),
            "failure_class": "SESSION_LIMIT",
            "status": "FAIL",
            "retry_after": (now + timedelta(days=20)).isoformat(),
        },
        "limits": [readiness.limit_entry(
            "SESSION_EXHAUSTED", "agent", None, "provider pool", now,
            reset_at=(now + timedelta(days=20)).isoformat(), reason="SESSION_LIMIT",
        )],
    }})

    stale = make_pool()
    p2 = make_pool()
    p2.reset_resource("opencode", reprobe=False, operator_reset=True)
    assert p2.get_resource_status("opencode").retry_after is None
    assert make_pool().get_resource_status("opencode").retry_after is None
    # A stale writer saving an unrelated resource must not restore the cleared 20-day cooldown.
    stale.set_status("claude_code", ProviderAvailabilityStatus.AVAILABLE)
    assert stale.get_resource_status("opencode").retry_after is None
    assert make_pool().get_resource_status("opencode").retry_after is None
    cache = readiness.load_cache()["opencode"]
    assert cache.get("limits", []) == []
    assert "live_smoke" not in cache


def test_stale_writer_after_reset_and_post_reset_short_failure(tmp_path, monkeypatch):
    from howlplane.control_plane import agent_readiness as readiness
    from howlplane.control_plane.agent_registry import AgentRegistry
    from howlplane.control_plane.config_loader import ProviderResourceSettings

    monkeypatch.setenv("HOWLPLANE_AGENT_READINESS_FILE", str(tmp_path / "readiness.json"))
    store_path = tmp_path / "capacity.json"
    registry = AgentRegistry()

    def make_pool():
        return ProviderPoolManager(
            registry=AgentRegistry(agents=[registry.get_resource("opencode"), registry.get_resource("claude_code")]),
            resources={"opencode": opencode_operator_settings(), "claude_code": ProviderResourceSettings()},
            state_path=store_path, probe_on_start=False,
        )

    seed = make_pool()
    long_err = _decode(monkeypatch, tmp_path, json.dumps({"type": "error", "error": {
        "type": "usage_limit_reached", "status": 429, "retryAfterMs": 20 * 86400 * 1000,
    }}), exit_code=1, success=False)
    seed.record_result("opencode", long_err)
    now = datetime.now(timezone.utc)
    readiness.save_cache({"opencode": {
        "live_smoke": {
            "observed_at": now.isoformat(),
            "failure_class": "SESSION_LIMIT",
            "status": "FAIL",
            "retry_after": (now + timedelta(days=20)).isoformat(),
        },
        "limits": [readiness.limit_entry(
            "SESSION_EXHAUSTED", "agent", None, "provider pool", now,
            reset_at=(now + timedelta(days=20)).isoformat(), reason="SESSION_LIMIT",
        )],
    }})
    stale_cache = readiness.load_cache()
    stale_pool = make_pool()
    # Even if a later non-capacity failure bumps last_failure_at on stale_pool, cooldown_observed_at stays pre-reset.
    stale_pool.get_resource_status("opencode").last_failure_at = (now + timedelta(seconds=10)).isoformat()

    # Operator resets, then a short 5-minute RATE_LIMITED failure occurs.
    reset_pool = make_pool()
    reset_pool.reset_resource("opencode", reprobe=False, operator_reset=True)
    short_err = _decode(monkeypatch, tmp_path, json.dumps({"type": "error", "error": {
        "type": "rate_limit_error", "status": 429, "retryAfterMs": 300 * 1000,
    }}), exit_code=1, success=False)
    reset_pool.record_result("opencode", short_err)
    short_deadline = reset_pool.get_resource_status("opencode").retry_after
    assert short_deadline is not None

    # Stale pool saving must NOT resurrect the 20-day cooldown; it must keep the 5-minute post-reset cooldown.
    stale_pool.set_status("claude_code", ProviderAvailabilityStatus.AVAILABLE)
    after = make_pool().get_resource_status("opencode")
    assert after.retry_after == short_deadline
    assert after.normalized_failure_class == "RATE_LIMITED"

    # Stale readiness writer saving pre-reset cache must NOT resurrect pre-reset limits or smoke.
    stale_cache["claude_code"] = {"local": {"observed_at": now.isoformat()}}
    readiness.save_cache(stale_cache)
    oc_cache = readiness.load_cache()["opencode"]
    assert oc_cache.get("limits", []) == []
    assert "live_smoke" not in oc_cache


def test_post_reset_expired_cooldown_recovers_and_clears_durable(tmp_path, monkeypatch):
    from howlplane.control_plane.agent_registry import AgentRegistry
    from howlplane.control_plane.config_loader import ProviderResourceSettings

    monkeypatch.setenv("HOWLPLANE_AGENT_READINESS_FILE", str(tmp_path / "readiness.json"))
    store_path = tmp_path / "capacity.json"
    registry = AgentRegistry()

    def make_pool():
        pool = ProviderPoolManager(
            registry=AgentRegistry(agents=[registry.get_resource("opencode")]),
            resources={"opencode": opencode_operator_settings()},
            state_path=store_path, probe_on_start=False,
        )
        pool.read_only = False
        return pool

    p = make_pool()
    # Seed backdated state directly on a fresh store so operator_reset_at stays 1 hour ago on disk.
    st = p.get_resource_status("opencode")
    op_reset_dt = datetime.now(timezone.utc) - timedelta(hours=1)
    st.operator_reset_at = op_reset_dt.isoformat()
    st.reset_at = op_reset_dt.isoformat()
    st.status = ProviderAvailabilityStatus.SESSION_EXHAUSTED
    st.normalized_failure_class = "SESSION_LIMIT"
    st.cooldown_observed_at = (op_reset_dt + timedelta(minutes=1)).isoformat()
    st.last_failure_at = st.cooldown_observed_at
    expected_dl = (op_reset_dt + timedelta(minutes=2)).isoformat()
    st.retry_after = expected_dl
    p._persist()

    # Precondition check: a fresh pool must observe the expired post-reset cooldown before recovery.
    seeded = make_pool().get_resource_status("opencode")
    assert seeded.retry_after == expected_dl
    assert seeded.status == ProviderAvailabilityStatus.SESSION_EXHAUSTED

    from unittest.mock import patch
    from howlplane.control_plane.resource_models import ReadinessStatus

    p2 = make_pool()
    probes = []
    def _ready(resource_id, profile, state):
        probes.append(resource_id)
        state.status = ProviderAvailabilityStatus.AVAILABLE
        state.readiness = ReadinessStatus.READY
    with patch.object(p2, "_apply_readiness", side_effect=_ready):
        route = p2.select_resource(opencode_task(), role="planning", explicit_resource_id="opencode")
    assert probes == ["opencode"]
    assert route.selected is not None and route.selected.resource_id == "opencode"
    assert make_pool().get_resource_status("opencode").retry_after is None


def test_stale_writer_merge_preserves_durable_failure_reason():
    from howlplane.control_plane.synthesis.provider_pool import ProviderCapacityStore, ProviderStatus

    op_reset = datetime(2026, 12, 30, 12, 0, tzinfo=timezone.utc)
    local = ProviderStatus(
        agent_id="opencode",
        name="opencode",
        status=ProviderAvailabilityStatus.SESSION_EXHAUSTED,
        normalized_failure_class="SESSION_LIMIT",
        unavailable_reason="SESSION_EXHAUSTED",
        cooldown_observed_at=(op_reset - timedelta(minutes=5)).isoformat(),
        last_failure_at=(op_reset - timedelta(minutes=5)).isoformat(),
        retry_after=(op_reset + timedelta(days=20)).isoformat(),
    )
    durable = ProviderStatus(
        agent_id="opencode",
        name="opencode",
        status=ProviderAvailabilityStatus.AUTH_REQUIRED,
        normalized_failure_class="AUTHENTICATION_REQUIRED",
        unavailable_reason="AUTH_EXPIRED",
        operator_reset_at=op_reset.isoformat(),
        reset_at=op_reset.isoformat(),
        retry_after=None,
    )
    ProviderCapacityStore.merge_opencode_recovery(local, durable)
    assert local.retry_after is None
    assert local.status == ProviderAvailabilityStatus.AUTH_REQUIRED
    assert local.unavailable_reason == "AUTH_EXPIRED"
    assert local.normalized_failure_class == "AUTHENTICATION_REQUIRED"


def test_two_live_pools_propagate_post_deadline_recovery_over_stale_writer(tmp_path):
    from howlplane.control_plane.agent_registry import AgentRegistry
    from howlplane.control_plane.config_loader import ProviderResourceSettings

    store_path = tmp_path / "capacity.json"
    registry = AgentRegistry()

    def make_pool():
        return ProviderPoolManager(
            registry=AgentRegistry(agents=[registry.get_resource("opencode"), registry.get_resource("claude_code")]),
            resources={"opencode": opencode_operator_settings(), "claude_code": ProviderResourceSettings()},
            state_path=store_path, probe_on_start=False,
        )

    old = datetime.now(timezone.utc) - timedelta(hours=2)
    deadline = old + timedelta(hours=1)
    seed = make_pool()
    st = seed.get_resource_status("opencode")
    st.status = ProviderAvailabilityStatus.SESSION_EXHAUSTED
    st.normalized_failure_class = "SESSION_LIMIT"
    st.last_failure_at = old.isoformat()
    st.retry_after = deadline.isoformat()
    seed._persist()

    stale = make_pool()
    recovered = make_pool()
    rec_st = recovered.get_resource_status("opencode")
    rec_st.status = ProviderAvailabilityStatus.AVAILABLE
    rec_st.retry_after = None
    rec_st.reset_at = datetime.now(timezone.utc).isoformat()
    recovered._persist()

    # Stale writer still holds old deadline; save() must clear it from durable reset_at.
    stale.set_status("claude_code", ProviderAvailabilityStatus.AVAILABLE)
    assert stale.get_resource_status("opencode").retry_after is None
    assert make_pool().get_resource_status("opencode").retry_after is None
