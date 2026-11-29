"""A failed `howlplane work` exits with HowlPlane's own codes, and its follow-ups are refused cleanly.

Exit codes (issues.md #39). A failed task used to exit with the provider CLI's
own code: a failure that does not fail over passed the implementer's code
through, and a failed remediation passed the remediator's. A remediator stopped
at its time limit (-1) therefore reached the shell as 255, as in HP-SELF-30A,
and a provider that exits 2 read as HowlPlane's "awaiting a human decision".
The provider's code is still recorded in the attempt's `result.json`.

Refusals (issues.md #40). `resume` or `approve` on the failed task, or on a
task id that does not exist, reported INTERNAL_ERROR ("likely a HowlPlane bug")
and saved a traceback, although HowlPlane had refused the request on purpose.
"""

import json
from pathlib import Path

import pytest

from howlplane.control_plane import cli
from howlplane.control_plane.agent_execution import TIMEOUT_SOURCE_HARNESS, TIMEOUT_SOURCE_KEY, AgentExecutionResult
from howlplane.control_plane.interop_descriptor import EXIT_CODES
from tests.test_work_implementation_timeout import RecordingBackend, world  # noqa: F401  (world is the fixture)

pytestmark = pytest.mark.contract

ENGINEERING_FAILURE = "SyntaxError: invalid syntax at opcode.go:10\n"


class FailsInOneRole(RecordingBackend):
    """Writes the candidate as usual; in the named role the provider fails with its own exit code."""

    def __init__(self, role, exit_code, *, timed_out=False, stderr=ENGINEERING_FAILURE):
        super().__init__()
        self.failing = (role, exit_code, timed_out, stderr)

    def execute(self, task, cwd, role="implementation", **kwargs):
        result = super().execute(task, cwd, role=role, **kwargs)
        failing_role, code, timed_out, stderr = self.failing
        if role != failing_role:
            return result
        return AgentExecutionResult(
            agent_id=self.agent_id, role=role, command="fake", exit_code=code, stdout="", stderr=stderr,
            duration_seconds=0.05, success=False, timed_out=timed_out, error_message=f"Exit code {code}",
            metadata={TIMEOUT_SOURCE_KEY: TIMEOUT_SOURCE_HARNESS} if timed_out else {})


def provider_record(doc, role):
    """The provider's own result for a role, as the run directory recorded it."""
    for path in sorted(Path(doc["run_dir"]).rglob("result.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict) and data.get("role") == role and "exit_code" in data:
            return data
    raise AssertionError(f"no {role} result.json under {doc['run_dir']}")


def failed_run(world, backend, **options):
    code, out = world("--execute", "--json", backend=backend, **options)
    doc = json.loads(out.out)
    assert (doc["final_state"], doc["exit_code"], code) == ("failed", 1, 1)
    assert str(code) in EXIT_CODES
    return doc


@pytest.mark.parametrize("provider_code", [2, 3, 127, -1])
def test_a_failed_implementation_exits_1_whatever_the_provider_exited_with(world, provider_code):
    doc = failed_run(world, FailsInOneRole("implementation", provider_code))

    assert provider_record(doc, "implementation")["exit_code"] == provider_code


def test_a_remediator_stopped_at_its_limit_fails_the_task_with_exit_1(world):
    # HP-SELF-30A: the remediation ran out its limit and `work --json` said exit_code -1, which is 255.
    doc = failed_run(world, FailsInOneRole("remediation", -1, timed_out=True, stderr=""), finding=True, cycles=1)

    assert provider_record(doc, "remediation")["exit_code"] == -1


def test_resuming_or_approving_the_failed_task_is_refused_without_a_traceback(world, monkeypatch, capsys):
    diagnostics = world.tmp_path / "diagnostics"
    monkeypatch.setenv("HOWLPLANE_DIAGNOSTICS_DIR", str(diagnostics))
    task = failed_run(world, FailsInOneRole("implementation", 2))["task_id"]

    for command in ("resume", "approve"):
        assert cli.main([command, task, "--json", "--repo", str(world.repo)]) == 1
        error = json.loads(capsys.readouterr().err)
        assert (error["code"], error["retry_safe"]) == ("INVALID_TASK_STATE", "NEVER_AUTO_RETRY"), command
        assert task in error["message"] and "FAILED" in error["message"]
        assert error["command"] == "howlplane status --verbose" and "howlplane work" in error["next_action"]

    assert cli.main(["resume", "NO-SUCH-TASK", "--json", "--repo", str(world.repo)]) == 1
    assert json.loads(capsys.readouterr().err)["code"] == "TASK_NOT_FOUND"
    assert not diagnostics.exists(), "a refusal is not a HowlPlane bug, so no traceback is saved"
