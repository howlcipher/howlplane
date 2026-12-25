"""Deterministic precedence tests for normalized provider failures."""

import json
from types import SimpleNamespace
from typing import Any, Dict, Optional
from unittest.mock import patch

import pytest

from howlplane.control_plane.agent_execution import (
    AgentExecutionResult,
    ClaudeCodeBackend,
    LAUNCH_OUTCOME_KEY,
    LAUNCH_OUTCOME_LAUNCHED,
    TERMINAL_PROVIDER_ERROR_KEY,
    TIMEOUT_SOURCE_HARNESS,
    TIMEOUT_SOURCE_KEY,
    TIMEOUT_SOURCE_TRANSCRIPT,
    TOOL_PERMISSION_DENIED,
    TOOL_PERMISSION_KEY,
)
from howlplane.control_plane.resource_models import ProviderFailureClass
from howlplane.control_plane.synthesis.provider_pool import ProviderPoolManager
from howlplane.control_plane.task_spec import TaskSpec


def _failed_result(
    *,
    stdout: str = "",
    stderr: str = "",
    error_message: Optional[str] = None,
    exit_code: int = 1,
    timed_out: bool = False,
    metadata: Optional[Dict[str, Any]] = None,
) -> AgentExecutionResult:
    structural_metadata = {LAUNCH_OUTCOME_KEY: LAUNCH_OUTCOME_LAUNCHED}
    structural_metadata.update(metadata or {})
    return AgentExecutionResult(
        agent_id="claude_code",
        role="implementation",
        command="claude",
        exit_code=exit_code,
        stdout=stdout,
        stderr=stderr,
        duration_seconds=1.0,
        success=False,
        timed_out=timed_out,
        error_message=error_message,
        metadata=structural_metadata,
    )


def _classify(result: AgentExecutionResult) -> ProviderFailureClass:
    return ProviderPoolManager().classify_failure("claude_code", result)


def test_session_limit_only_is_session_limit():
    result = _failed_result(
        stdout="You've hit your session limit · resets 10pm (America/Detroit)"
    )

    assert _classify(result) == ProviderFailureClass.SESSION_LIMIT


def test_permission_denial_only_requires_execution_permission():
    result = _failed_result(
        stdout="The required Bash command was denied.",
        metadata={TOOL_PERMISSION_KEY: TOOL_PERMISSION_DENIED},
    )

    assert _classify(result) == ProviderFailureClass.EXECUTION_PERMISSION_REQUIRED


def _run_claude_envelope_with_denial(
    tmp_path,
    terminal_error: str,
) -> AgentExecutionResult:
    envelope = json.dumps(
        {
            "type": "result",
            "subtype": "error_during_execution",
            "is_error": True,
            "result": terminal_error,
            "permission_denials": [{"tool_name": "Bash"}],
        }
    )
    backend = ClaudeCodeBackend()
    task = TaskSpec(
        task_id="CLASSIFICATION_PRECEDENCE",
        repository="test_repository",
        objective="Exercise provider failure precedence",
    )

    with patch.object(backend, "is_available", return_value=True):
        with patch("subprocess.run") as run:
            run.return_value = SimpleNamespace(
                returncode=0,
                stdout=envelope,
                stderr="",
            )
            return backend.execute(task, cwd=tmp_path)


def test_terminal_session_limit_outranks_earlier_permission_denial(tmp_path):
    terminal_error = "You've hit your session limit · resets 10pm (America/Detroit)"
    result = _run_claude_envelope_with_denial(tmp_path, terminal_error)

    assert result.success is False
    assert result.metadata[TOOL_PERMISSION_KEY] == TOOL_PERMISSION_DENIED
    assert result.metadata[TERMINAL_PROVIDER_ERROR_KEY] == terminal_error
    assert _classify(result) == ProviderFailureClass.SESSION_LIMIT


@pytest.mark.parametrize(
    ("terminal_error", "expected"),
    [
        ("Error: quota exceeded", ProviderFailureClass.QUOTA_EXHAUSTED),
        ("Error: rate limit exceeded", ProviderFailureClass.RATE_LIMITED),
    ],
)
def test_terminal_capacity_error_outranks_earlier_permission_denial(
    terminal_error,
    expected,
):
    result = _failed_result(
        stderr=terminal_error,
        metadata={TOOL_PERMISSION_KEY: TOOL_PERMISSION_DENIED},
    )

    assert _classify(result) == expected


def test_terminal_permission_denial_outranks_earlier_session_warning_prose():
    result = _failed_result(
        stdout=(
            "The task quoted an earlier message saying session limit reached.\n"
            "The required command is currently blocked on approval."
        ),
        metadata={TOOL_PERMISSION_KEY: TOOL_PERMISSION_DENIED},
    )

    assert _classify(result) == ProviderFailureClass.EXECUTION_PERMISSION_REQUIRED


def test_harness_timeout_outranks_incidental_command_not_found_text():
    result = _failed_result(
        stderr="bash: formatter: command not found\nTimeout after 600s.",
        exit_code=-1,
        timed_out=True,
        metadata={TIMEOUT_SOURCE_KEY: TIMEOUT_SOURCE_HARNESS},
    )

    assert _classify(result) == ProviderFailureClass.EXECUTION_BUDGET_EXCEEDED


def test_provider_transport_timeout_is_transport_unavailable():
    result = _failed_result(
        stderr="Error: timeout waiting for response",
        timed_out=True,
        metadata={TIMEOUT_SOURCE_KEY: TIMEOUT_SOURCE_TRANSCRIPT},
    )

    assert _classify(result) == ProviderFailureClass.TRANSPORT_UNAVAILABLE


def test_authentication_expiration_requires_authentication():
    result = _failed_result(
        stderr="Authentication expired. Please log in again."
    )

    assert _classify(result) == ProviderFailureClass.AUTHENTICATION_REQUIRED


@pytest.mark.parametrize("earlier_denial", [False, True])
def test_claude_expired_oauth_terminal_error_requires_authentication(earlier_denial):
    """Reproduce the real factory error, including a prior denied tool."""
    message = "Failed to authenticate: OAuth session expired and could not be refreshed"
    metadata = {TERMINAL_PROVIDER_ERROR_KEY: message}
    if earlier_denial:
        metadata[TOOL_PERMISSION_KEY] = TOOL_PERMISSION_DENIED
    result = _failed_result(error_message=message, metadata=metadata)

    assert _classify(result) == ProviderFailureClass.AUTHENTICATION_REQUIRED


def test_quoted_oauth_failure_does_not_override_tool_denial():
    result = _failed_result(
        stdout="Failed to authenticate: OAuth session expired and could not be refreshed",
        metadata={TOOL_PERMISSION_KEY: TOOL_PERMISSION_DENIED},
    )

    assert _classify(result) == ProviderFailureClass.EXECUTION_PERMISSION_REQUIRED


def test_malformed_and_ambiguous_output_fail_closed():
    malformed = _failed_result(stderr="Invalid JSON in provider response")
    ambiguous = _failed_result(stderr="Provider stopped without a reason")

    assert _classify(malformed) == ProviderFailureClass.MALFORMED_OUTPUT
    assert _classify(ambiguous) == ProviderFailureClass.ENGINEERING_FAILURE


def test_trailing_session_prose_cannot_override_structured_permission_denial():
    """An adversarial probe whose stdout trailing line quotes session limits
    must not override a structured tool denial unless authenticated in metadata."""
    result = _failed_result(
        stdout=(
            "I could not execute the command because tool permission was denied.\n"
            "An earlier attempt gave this message: You've hit your session limit"
        ),
        metadata={TOOL_PERMISSION_KEY: TOOL_PERMISSION_DENIED},
    )

    assert _classify(result) == ProviderFailureClass.EXECUTION_PERMISSION_REQUIRED


@pytest.mark.parametrize(
    ("stdout", "expected"),
    [
        (
            "You've hit your 5-hour limit · resets 4:10pm (America/Detroit)",
            ProviderFailureClass.SESSION_LIMIT,
        ),
        (
            "You’ve hit your 12-hour limit · resets 9am (UTC)",
            ProviderFailureClass.SESSION_LIMIT,
        ),
        (
            "Error: 5-hour limit reached.",
            ProviderFailureClass.SESSION_LIMIT,
        ),
        (
            "You've hit your weekly limit · resets Sep 16, 2pm (America/Detroit)",
            ProviderFailureClass.SESSION_LIMIT,
        ),
        (
            "You've hit your weekly limit · resets Sep 16 at 2pm (America/Detroit)",
            ProviderFailureClass.SESSION_LIMIT,
        ),
        (
            "You've hit your daily limit · resets Sep 16, 2026 at 2pm (America/Detroit)",
            ProviderFailureClass.SESSION_LIMIT,
        ),
        (
            "You've hit your weekly limit · resets Sep 16 at 2pm (America/Detroit) as an example",
            ProviderFailureClass.ENGINEERING_FAILURE,
        ),
        (
            "You've hit your Opus weekly limit",
            ProviderFailureClass.SESSION_LIMIT,
        ),
        (
            "Opus weekly limit reached · resets Mon 10am (America/Detroit)",
            ProviderFailureClass.SESSION_LIMIT,
        ),
        (
            "You've hit your daily limit",
            ProviderFailureClass.SESSION_LIMIT,
        ),
        (
            "Daily limit reached!",
            ProviderFailureClass.SESSION_LIMIT,
        ),
        # Documented wordings (code.claude.com/docs/en/errors) carry no "weekly" for model limits.
        (
            "You've hit your Opus limit · resets 3:45pm",
            ProviderFailureClass.SESSION_LIMIT,
        ),
        (
            "You've hit your Sonnet limit",
            ProviderFailureClass.SESSION_LIMIT,
        ),
        (
            "Error during compaction: You've hit your weekly limit · resets 1pm (Europe/London)",
            ProviderFailureClass.SESSION_LIMIT,
        ),
        (
            "You've hit your Opus limit · resets 3:45pm is an example.",
            ProviderFailureClass.ENGINEERING_FAILURE,
        ),
        # A sentence that quotes the control line and keeps going is prose.
        (
            "You've hit your 5-hour limit · resets 4:10pm (America/Detroit) is the example in the runbook.",
            ProviderFailureClass.ENGINEERING_FAILURE,
        ),
        (
            "The worker noted the 5-hour limit in its summary of provider tiers.",
            ProviderFailureClass.ENGINEERING_FAILURE,
        ),
        (
            "The documentation quotes 'you've hit your weekly limit' as an example.",
            ProviderFailureClass.ENGINEERING_FAILURE,
        ),
        (
            "The runbook explains how you've hit your daily limit appears in logs.",
            ProviderFailureClass.ENGINEERING_FAILURE,
        ),
        (
            "5-hour limit",
            ProviderFailureClass.ENGINEERING_FAILURE,
        ),
        (
            "5-hour limit resets every afternoon",
            ProviderFailureClass.ENGINEERING_FAILURE,
        ),
    ],
)
def test_claude_window_limit_lines_are_session_limits_but_prose_is_not(
    stdout,
    expected,
):
    result = _failed_result(stdout=stdout)

    assert _classify(result) == expected


@pytest.mark.parametrize(
    ("terminal_error", "expected"),
    [
        (
            "You've hit your 5-hour limit · resets 4:10pm (America/Detroit)",
            ProviderFailureClass.SESSION_LIMIT,
        ),
        (
            "You've hit your weekly limit · resets Sep 16, 2pm (America/Detroit)",
            ProviderFailureClass.SESSION_LIMIT,
        ),
    ],
)
def test_claude_envelope_limit_outranks_earlier_permission_denial(
    tmp_path,
    terminal_error,
    expected,
):
    result = _run_claude_envelope_with_denial(tmp_path, terminal_error)

    assert result.success is False
    assert result.metadata[TOOL_PERMISSION_KEY] == TOOL_PERMISSION_DENIED
    assert result.metadata[TERMINAL_PROVIDER_ERROR_KEY] == terminal_error
    assert _classify(result) == expected


def test_redrawn_limit_line_on_stderr_is_a_session_limit():
    # A redrawn terminal line keeps its escape codes; the pool strips them before the anchored match.
    result = _failed_result(stderr="\r\x1b[2KYou've hit your weekly limit · resets Sep 16, 2pm (America/Detroit)")

    assert _classify(result) == ProviderFailureClass.SESSION_LIMIT


@pytest.mark.parametrize("line,finished,expected", [
    ("You've hit your 5-hour limit · resets 9:10pm (America/Detroit)", "2026-12-24T23:37:15+00:00", "2026-12-25T02:10:00+00:00"),
    ("You've hit your 5-hour limit · resets 9:10pm (America/Detroit)", "2026-12-25T02:10:05+00:00", "2026-12-25T02:11:00+00:00"),
    ("You've hit your 5-hour limit · resets 9:10pm (America/Detroit)", "2026-12-25T02:11:00+00:00", None),
    ("Error: You've hit your  5-hour limit · resets 9:10pm (America/Detroit).", "2026-12-24T23:37:15+00:00", "2026-12-25T02:10:00+00:00"),
    ("5-hour limit reached · resets 9:10pm (America/Detroit)!", "2026-12-24T23:37:15+00:00", "2026-12-25T02:10:00+00:00"),
    ("You've hit your 5-hour limit · resets 9:10pm (America)", "2026-12-24T23:37:15+00:00", None),
    ("You've hit your 5-hour limit · resets 1:10am (UTC)", "2026-12-24T23:37:15+00:00", "2026-12-25T01:10:00+00:00"),
    ("You've hit your 5-hour limit · resets 9:10pm (Invalid/Zone)", "2026-12-24T23:37:15+00:00", None),
    ("You've hit your 5-hour limit · resets 9:99pm (America/Detroit)", "2026-12-24T23:37:15+00:00", None),
    ("You've hit your 5-hour limit · resets 9:10pm (America/Detroit) is prose", "2026-12-24T23:37:15+00:00", None),
    ("You've hit your 5-hour limit · resets 1:30am (America/Detroit)", "2026-11-01T04:00:00+00:00", None),
    ("You've hit your 5-hour limit · resets 9:10pm", "2026-12-24T23:37:15+00:00", None),
    ("You've hit your 5-hour limit · resets 4:10pm (America/Detroit)", "2026-12-24T23:37:15+00:00", None),
])
def test_claude_reset_time_is_bounded_to_real_window(line, finished, expected):
    from howlplane.control_plane.agent_execution import claude_window_reset_at
    assert claude_window_reset_at(line, finished) == expected
