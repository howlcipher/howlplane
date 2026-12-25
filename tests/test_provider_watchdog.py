"""Deterministic streamed-provider watchdog contracts."""

import sys
import time
from pathlib import Path

import pytest

from howlplane.control_plane.agent_execution import (
    PROVIDER_RETRY_AFTER_SECONDS_KEY,
    STALL_DETECTION_SILENT_OUTPUT_MODE,
    AgyBackend,
    ClaudeCodeBackend,
    CodexBackend,
    WATCHDOG_TERMINATION_KEY,
    WATCHDOG_TERMINATION_EXHAUSTION,
    WATCHDOG_TERMINATION_STALL,
    ProviderStreamObserver,
    SubprocessAgentBackend,
    trusted_terminal_provider_signal,
)
from howlplane.control_plane.resource_models import ProviderFailureClass
from howlplane.control_plane.synthesis.provider_pool import ProviderPoolManager
from howlplane.control_plane.task_spec import TaskSpec


def _backend(program: str) -> SubprocessAgentBackend:
    return SubprocessAgentBackend(
        "agy", sys.executable,
        lambda *_args, **_kwargs: [sys.executable, "-u", "-c", program],
    )


def _task() -> TaskSpec:
    return TaskSpec(task_id="WATCHDOG", repository="test", objective="test")


def test_session_limit_screen_terminates_live_process_promptly(tmp_path: Path):
    backend = _backend(
        "import sys,time; print('session limit reached', file=sys.stderr, flush=True); time.sleep(10)"
    )
    start = time.monotonic()
    result = backend.execute(
        _task(), tmp_path, watchdog_callback=lambda out, err, _: trusted_terminal_provider_signal(out, err),
    )

    assert time.monotonic() - start < 2
    assert result.metadata[WATCHDOG_TERMINATION_KEY] == WATCHDOG_TERMINATION_EXHAUSTION
    assert ProviderPoolManager().classify_failure("agy", result) == ProviderFailureClass.SESSION_LIMIT


def test_retry_after_from_trusted_terminal_control_is_retained(tmp_path: Path):
    backend = _backend(
        "import sys,time; print('quota exceeded\\nretry-after 7 seconds', file=sys.stderr, flush=True); time.sleep(10)"
    )
    result = backend.execute(
        _task(), tmp_path, watchdog_callback=lambda out, err, _: trusted_terminal_provider_signal(out, err),
    )

    assert result.metadata[PROVIDER_RETRY_AFTER_SECONDS_KEY] == 7
    pool = ProviderPoolManager(state_path=tmp_path / "capacity.json")
    pool.record_result("agy", result, task_id="WATCHDOG")
    assert pool.get_resource_status("agy").retry_after is not None


def test_stall_needs_no_output_and_no_repository_delta(tmp_path: Path):
    backend = _backend("import time; time.sleep(10)")
    last_activity = time.monotonic()

    def observer(_out, _err, _elapsed):
        if time.monotonic() - last_activity >= 0.2:
            return {"reason": WATCHDOG_TERMINATION_STALL}
        return None

    result = backend.execute(_task(), tmp_path, watchdog_callback=observer)

    assert result.metadata[WATCHDOG_TERMINATION_KEY] == WATCHDOG_TERMINATION_STALL
    assert ProviderPoolManager().classify_failure("agy", result) == ProviderFailureClass.PROVIDER_STALLED


def test_healthy_silent_process_is_not_killed_before_conservative_window(tmp_path: Path):
    backend = _backend("import time; time.sleep(.1)")
    started = time.monotonic()
    result = backend.execute(
        _task(), tmp_path,
        watchdog_callback=lambda *_: (
            {"reason": WATCHDOG_TERMINATION_STALL}
            if time.monotonic() - started > 0.5 else None
        ),
        watchdog_interval_seconds=0.05,
    )

    assert result.success is True


def test_normal_prose_quoting_quota_is_not_terminal_signal():
    signal = trusted_terminal_provider_signal(
        "I considered the phrase 'quota exceeded' in a proposed user message.", ""
    )
    assert signal is None


def test_spinner_and_unique_noise_do_not_reset_semantic_stall_timer():
    now = [0.0]
    observer = ProviderStreamObserver("agy", 120, lambda: "clean", clock=lambda: now[0])
    for second, frame in enumerate(("⠋ Working", "⠙ Working", "random 19a", "⠸ Working"), 1):
        now[0] = float(second * 30)
        result = observer(frame, "", now[0])
    assert result is not None
    assert result["reason"] == WATCHDOG_TERMINATION_STALL
    assert result["diagnostics"]["raw_output_activity"] is True
    assert result["diagnostics"]["last_semantic_event"] == "provider_started"


def test_ansi_redraw_does_not_reset_semantic_stall_timer():
    now = [0.0]
    observer = ProviderStreamObserver("agy", 120, lambda: "clean", clock=lambda: now[0])
    for second, frame in enumerate(("\x1b[2K\rWorking 00:01", "\x1b[2K\rWorking 00:02"), 1):
        now[0] = float(second * 59)
        assert observer(frame, "", now[0]) is None
    now[0] = 120.0
    result = observer("\x1b[2K\rWorking 00:03", "", now[0])
    assert result is not None
    assert result["reason"] == WATCHDOG_TERMINATION_STALL


def test_session_limit_countdown_is_terminal_without_newline():
    now = [0.0]
    observer = ProviderStreamObserver("agy", 120, lambda: "clean", clock=lambda: now[0])
    result = observer("\r\x1b[2KSession limit reached. Retry in 59:59", "", 0)
    assert result is not None
    assert result["reason"] == WATCHDOG_TERMINATION_EXHAUSTION


def test_semantic_output_and_source_delta_reset_stall_timer():
    now = [0.0]
    source = ["clean"]
    observer = ProviderStreamObserver("agy", 120, lambda: source[0], clock=lambda: now[0])
    now[0] = 80.0
    assert observer("Tool invocation: write_file src/feature.py", "", 80) is None
    now[0] = 170.0
    source[0] = "feature-delta"
    assert observer("", "", 170) is None
    assert observer.last_meaningful_progress_at == 170.0


def test_no_output_is_not_reported_as_raw_output_activity():
    """HP-SELF-30 reported raw_output=yes for an agy run that printed nothing."""
    now = [0.0]
    observer = ProviderStreamObserver("agy", 120, lambda: "clean", clock=lambda: now[0])
    for second in (30, 60, 90):
        now[0] = float(second)
        assert observer("", "", now[0]) is None
    now[0] = 120.0
    result = observer("", "", now[0])
    assert result["reason"] == WATCHDOG_TERMINATION_STALL
    assert result["diagnostics"]["raw_output_activity"] is False
    assert observer.last_output_activity_at == 0.0


def test_a_silent_output_mode_provider_is_never_reported_as_stalled():
    now = [0.0]
    observer = ProviderStreamObserver(
        "claude_code", 120, lambda: "clean", clock=lambda: now[0], streams_progress_events=False,
    )
    for second in (120, 600, 3600):
        now[0] = float(second)
        assert observer("", "", now[0]) is None
    assert observer._diagnostics(now[0])["stall_detection"] == STALL_DETECTION_SILENT_OUTPUT_MODE


def test_a_silent_output_mode_provider_still_stops_on_a_terminal_signal():
    now = [0.0]
    observer = ProviderStreamObserver(
        "agy", 120, lambda: "clean", clock=lambda: now[0], streams_progress_events=False,
    )
    result = observer("", "session limit reached", 5)
    assert result is not None
    assert result["reason"] == WATCHDOG_TERMINATION_EXHAUSTION


def test_only_backends_whose_cli_prints_nothing_until_exit_skip_stall_detection():
    assert ClaudeCodeBackend.streams_progress_events is False
    assert AgyBackend.streams_progress_events is False
    assert CodexBackend.streams_progress_events is True
    assert SubprocessAgentBackend.streams_progress_events is True


def test_control_plane_only_activity_does_not_reset_semantic_timer():
    now = [0.0]
    observer = ProviderStreamObserver("agy", 120, lambda: "task-delta-excludes-control-plane", clock=lambda: now[0])
    now[0] = 120.0
    result = observer("", "", 120)
    assert result is not None
    assert result["reason"] == WATCHDOG_TERMINATION_STALL


@pytest.mark.parametrize(
    ("output", "expected_reason"),
    [
        (
            "You've hit your 5-hour limit · resets 4:10pm (America/Detroit)",
            WATCHDOG_TERMINATION_EXHAUSTION,
        ),
        (
            "You've hit your weekly limit · resets Sep 16, 2pm (America/Detroit)",
            WATCHDOG_TERMINATION_EXHAUSTION,
        ),
        (
            "You've hit your Opus weekly limit",
            WATCHDOG_TERMINATION_EXHAUSTION,
        ),
        (
            "Daily limit reached!",
            WATCHDOG_TERMINATION_EXHAUSTION,
        ),
        (
            "You've hit your Opus limit · resets 3:45pm",
            WATCHDOG_TERMINATION_EXHAUSTION,
        ),
        # "4:10 PM" is rewritten to "<elapsed> PM" by normalize_terminal_text before matching.
        (
            "You've hit your 5-hour limit · resets 4:10 PM (America/Detroit)",
            WATCHDOG_TERMINATION_EXHAUSTION,
        ),
        (
            "You've hit your Opus limit · resets 3:45pm is an example.",
            None,
        ),
        (
            "You've hit your 5-hour limit · resets 4:10pm (America/Detroit) is the example in the runbook.",
            None,
        ),
        (
            "The worker mentioned a 5-hour limit while explaining provider windows.",
            None,
        ),
        (
            "5-hour limit resets every afternoon",
            None,
        ),
    ],
)
def test_trusted_terminal_provider_signal_matches_window_limit_control_lines(
    output,
    expected_reason,
):
    signal = trusted_terminal_provider_signal(output, "", provider_id="claude_code")
    if expected_reason is None:
        assert signal is None
    else:
        assert signal is not None
        assert signal["reason"] == expected_reason



@pytest.mark.parametrize("tail,stops", [
    (" · resets 9:10pm (America/Detroit)\n", True),
    (" is an example.\n", False),
])
def test_claude_watchdog_waits_for_complete_window_line(tail, stops):
    observer = ProviderStreamObserver("claude_code", 120, lambda: "clean", streams_progress_events=False)
    prefix = "You've hit your 5-hour limit"
    assert observer(prefix, "", 0) is None
    assert (observer(prefix + tail, "", 1) is not None) is stops


def test_other_provider_does_not_stop_on_claude_window_line():
    observer = ProviderStreamObserver("codex", 120, lambda: "clean")
    assert observer("You've hit your 5-hour limit · resets 9:10pm (America/Detroit)\n", "", 0) is None


def test_watchdog_stopped_claude_keeps_concrete_reset(tmp_path):
    from howlplane.control_plane.synthesis.provider_pool import claude_result_reset_at
    line = "You've hit your 5-hour limit · resets 9:10pm (America/Detroit)"
    program = f"import time; print({line!r}, flush=True); time.sleep(10)"
    backend = SubprocessAgentBackend(
        "claude_code", sys.executable,
        lambda *_args, **_kwargs: [sys.executable, "-u", "-c", program],
    )
    observer = ProviderStreamObserver("claude_code", 120, lambda: "clean", streams_progress_events=False)
    result = backend.execute(_task(), tmp_path, watchdog_callback=observer)
    assert result.metadata[WATCHDOG_TERMINATION_KEY] == WATCHDOG_TERMINATION_EXHAUSTION
    assert ProviderPoolManager.classify_result("claude_code", result) == ProviderFailureClass.SESSION_LIMIT
    assert claude_result_reset_at(result, "2026-12-24T23:37:15+00:00") == "2026-12-25T02:10:00+00:00"
