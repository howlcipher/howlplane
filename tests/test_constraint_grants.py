"""`work` warns before a run when the task names a command the worker may not run (improvements.md #88).

HP-SELF-30A told the worker to run only its own test file while Claude held
only `make test` (issues.md #32). The contradiction showed up only as a refusal
partway through the run. Now each command the constraints or acceptance
criteria quote after "run", "execute" or "invoke" is checked against the
worker's own execution profile before every attempt. It is a warning only:
nothing is refused and no grant changes.
"""

import io

import pytest

from howlplane.control_plane.agent_execution import FakeAgentBackend
from howlplane.control_plane.orchestrator import GovernedTaskOrchestrator, OrchestrationConfig
from howlplane.control_plane.provider_execution_profile import (
    ProviderExecutionProfile,
    command_is_granted,
    quoted_commands,
)
from howlplane.control_plane.synthesis.provider_pool import ProviderPoolManager
from howlplane.control_plane.task_spec import TaskSpec
from tests._tia_helpers import record_valid_tia
from tests.test_closed_loop_orchestrator import _init_test_git_repo
from tests.test_refused_commands_continue_to_review import RefusedClaude, keep_behavior

pytestmark = pytest.mark.contract


# -- which commands a task names ------------------------------------------------------------------

@pytest.mark.parametrize("texts, expected", [
    (["Run only `pytest tests/test_auth.py`."], ["pytest tests/test_auth.py"]),
    (["Execute `make  lint` and `go vet ./...` first"], ["make lint", "go vet ./..."]),
    (["Invoking `npm test` is required"], ["npm test"]),
    (["Only edit `src/auth.py`; run `pytest -q`"], ["pytest -q"]),  # the file name is not a command
    (["Keep `AuthError` stable. Then document it."], []),
    (["Run this:\n```\npytest -q\n```"], []),  # a fence is not a quote
    (["Run `pytest 'unbalanced`"], []),  # cannot be split, so it is not a command
    (["Run `pytest -q`", "run `pytest  -q` again"], ["pytest -q"]),
    ([None, 3, "run `ls`"], ["ls"]),
])
def test_only_commands_the_task_says_to_run_are_checked(texts, expected):
    assert quoted_commands(texts) == expected


# -- the matcher ----------------------------------------------------------------------------------

def profile(allowed=(), denied=(), tools=("Read", "Edit")):
    return ProviderExecutionProfile(role="implementation", tools=tuple(tools), bash_specifiers=tuple(allowed),
                                    disallowed_tools=tuple(denied))


@pytest.mark.parametrize("command, allowed, denied, granted", [
    ("pytest", ["Bash(pytest:*)"], [], True),
    ("pytest -q tests/x.py", ["Bash(pytest:*)"], [], True),
    ("pytestx", ["Bash(pytest:*)"], [], False),  # a prefix is a whole word
    ("make test", ["Bash(make test)"], [], True),
    ("make test-all", ["Bash(make test)"], [], False),  # an exact rule is exact
    ("pytest   -q", ["Bash(pytest -q:*)"], [], True),  # whitespace is normalised
    ("git status", ["Bash(git:*)"], ["Bash(git push:*)"], True),
    ("git push origin main", ["Bash(git:*)"], ["Bash(git push:*)"], False),  # a deny rule wins
    ("pytest", ["Bash(pytest:*)"], ["Bash"], False),  # a bare Bash deny refuses everything
    ("pytest -q && rm -rf /", ["Bash(pytest:*)"], [], False),  # metacharacters never count as granted
    ("pytest $(id)", ["Bash(pytest:*)"], [], False),
    ("npm test", ["Bash(pytest:*)"], [], False),
    ("", ["Bash(pytest:*)"], [], False),
])
def test_a_command_is_granted_only_as_the_profile_rules_allow(command, allowed, denied, granted):
    assert command_is_granted(command, profile(allowed, denied)) is granted


def test_a_bare_bash_grant_allows_any_plain_command_but_never_a_denied_one():
    assert command_is_granted("npm test", profile(tools=("Read", "Bash")))
    assert not command_is_granted("npm test", profile(tools=("Read", "Bash"), denied=["Bash(npm:*)"]))


# -- before each attempt --------------------------------------------------------------------------

def run(tmp_path, backend, constraints, criteria=()):
    repo = _init_test_git_repo(tmp_path / "repo")
    stream = io.StringIO()
    orchestrator = GovernedTaskOrchestrator(repo, control_plane_root=tmp_path / "control_plane", config=OrchestrationConfig(
        custom_backend=backend, provider_pool=ProviderPoolManager(probe_on_start=False),
        custom_reviewer_fn=lambda role, diff, task: "findings: []\n", acquire_locks=False,
        progress_mode="human", progress_stream=stream,
    ))
    task = TaskSpec(task_id="T-88", repository="fixture", objective="Fix a defect",
                    constraints=list(constraints), acceptance_criteria=list(criteria))
    record_valid_tia(orchestrator.ledger, task.task_id)
    result = orchestrator.run(task)
    events = [(e.action, e.metadata) for e in orchestrator.ledger.list_all_entries()]
    return result, events, stream.getvalue(), repo, task


def warnings(stream):
    return [line for line in stream.splitlines() if "CONSTRAINT NOT GRANTED" in line]


def test_a_command_the_worker_may_not_run_is_reported_before_the_attempt_and_nothing_changes(tmp_path):
    backend = RefusedClaude({"implementation": keep_behavior}, refuse=())
    # A command the worker's real profile does grant, read from that profile.
    probe = _init_test_git_repo(tmp_path / "probe")
    granted_rule = next(r for r in backend.build_execution_profile(TaskSpec(task_id="P", repository="r", objective="o"),
                                                                   probe, "implementation").bash_specifiers
                        if r.endswith(":*)") and r.startswith("Bash(pytest"))
    granted = granted_rule[len("Bash("):-len(":*)")] + " -q"

    result, events, stream, repo, task = run(tmp_path, backend, [f"Run only `{granted}`."],
                                             criteria=["Run `npm test` before finishing"])

    resource = result.implementation_attempts[0]["resource_id"]  # the routed resource; this backend runs it
    assert [line.split(" | ", 2)[1:] for line in warnings(stream)] == [
        [resource, "npm test is named in the task, but no grant allows it"]]
    assert [m["command"] for a, m in events if a == "constraint_command_not_granted"] == ["npm test"]
    assert "implementation" in backend.calls and result.final_state == "complete", result.error_message
    before = backend.build_execution_profile(task, repo, "implementation")
    assert backend.build_execution_profile(task, repo, "implementation").allowed_tools() == before.allowed_tools()


def test_a_worker_without_an_execution_profile_is_recorded_as_unchecked(tmp_path):
    result, events, stream, _, _ = run(tmp_path, FakeAgentBackend(agent_id="claude_code"), ["Run `npm test`"])

    assert warnings(stream) == []
    (unchecked,) = [m for a, m in events if a == "constraint_commands_unchecked"]
    assert (unchecked["commands"], unchecked["reason"]) == (["npm test"], "no execution profile")


def test_a_task_that_names_no_command_records_nothing(tmp_path):
    _, events, stream, _, _ = run(tmp_path, RefusedClaude({"implementation": keep_behavior}, refuse=()),
                                  ["Adhere to project AGENTS.md and control plane policies"])

    assert warnings(stream) == []
    assert not [a for a, _ in events if a.startswith("constraint_command")]
