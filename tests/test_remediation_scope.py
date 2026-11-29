"""Remediation keeps to the acceptance criteria (improvements.md #87, issues.md #23).

A finding the reviewer says concerns none of the task's acceptance criteria
is recorded as a follow-up instead of driving remediation, unless it is
BLOCKER or HIGH, or about security or a regression the change introduced.
Follow-ups are never dropped: they reach follow_ups.yaml/.md, the ledger, the
summary, the reconciliation report, `work --json` and every decision packet.
"""

from types import SimpleNamespace

import pytest
import yaml

from howlplane.control_plane.agent_execution import FakeAgentBackend
from howlplane.control_plane.orchestrator import (
    FOLLOW_UP_LOW_AT_LIMIT,
    FOLLOW_UP_OUTSIDE_CRITERIA,
    FollowUp,
    deferrable_follow_ups,
)
from howlplane.control_plane.presentation.work_result import work_result_document
from howlplane.control_plane.reconciliation import ReviewFinding
from howlplane.control_plane.review_runner import (
    is_outside_acceptance_criteria,
    normalize_criterion,
    parse_and_validate_findings,
)
from howlplane.control_plane.reviewers import get_reviewer_role
from howlplane.control_plane.task_spec import TaskSpec
from tests._tia_helpers import record_valid_tia
from tests.test_closed_loop_orchestrator import (
    _RAISED_FINDING,
    _GOOD_SOURCE,
    _actions,
    _cycle,
    _finding,
    _init_test_git_repo,
    _orchestrator,
    _run_review_unavailable,
    _touch_auth,
)

pytestmark = pytest.mark.contract

CRITERIA = ["Rejects an empty token", "Pass deterministic verification suite"]


def finding_yaml(fid, severity, *, title, criterion=None, category="test_gap"):
    lines = [f'  - id: "{fid}"', f'    title: "{title}"', f'    severity: "{severity}"', f'    category: "{category}"',
             '    location: "src/auth.py"', '    claim: "c"', '    evidence: "e"', '    suggested_fix: "fix it"']
    if criterion is not None:
        lines.append(f"    criterion: {criterion}")
    return "\n".join(lines)


def findings(*items):
    return "findings:\n" + "\n".join(items) + "\n"


MEDIUM_NONE = findings(finding_yaml("F001", "medium", criterion="none", title="Fraction zero undocumented"))


def answers(**by_role):
    """A reviewer per role: one answer, or a list whose last answer repeats. Others are clean."""
    calls = {}

    def reviewer(role, diff, task):
        script = by_role.get(role.replace("_", "-"))
        if script is None:
            return "findings: []\n"
        if isinstance(script, str):
            return script
        n = calls[role] = calls.get(role, 0) + 1
        return script[min(n, len(script)) - 1]
    return reviewer


def run(tmp_path, task_id, reviewer, *, criteria=CRITERIA, cycles=2, planned_actions=None, remediate_in_backend=False):
    repo = _init_test_git_repo(tmp_path / task_id)
    spec = TaskSpec(task_id=task_id, repository="auth_service", objective="Tighten auth input checks",
                    acceptance_criteria=list(criteria))
    remediated = []
    backend = FakeAgentBackend(agent_id="claude_code", side_effect=_touch_auth)
    config = dict(custom_backend=backend, custom_reviewer_fn=reviewer, max_remediation_cycles=cycles)
    if not remediate_in_backend:
        config["custom_remediation_fn"] = lambda task, cwd, found: remediated.append(list(found))
    orchestrator = _orchestrator(repo, tmp_path, **config)
    record_valid_tia(orchestrator.ledger, task_id)
    res = orchestrator.run(spec, planned_actions=planned_actions or [])
    entries = [e for e in orchestrator.ledger.read_entries()[0] if e.task_id == task_id]
    return SimpleNamespace(res=res, run_dir=repo / ".task_runs" / task_id, remediated=remediated,
                           entries=entries, backend=backend)


def follow_ups(run_dir):
    path = run_dir / "follow_ups.yaml"
    return yaml.safe_load(path.read_text(encoding="utf-8"))["follow_ups"] if path.is_file() else []


# -- the reviewer's answer ------------------------------------------------------------------------

@pytest.mark.parametrize("raw, expected", [
    ("AC2", "AC2"), ("ac 02", "AC2"), (2, "AC2"), ("none", "none"), (" None ", "none"),
    ("AC0", None), (0, None), (-1, None), (True, None), (False, None), (None, None), ([1], None), ("n/a", None),
])
def test_a_criterion_answer_is_normalized_or_ignored(raw, expected):
    assert normalize_criterion(raw) == expected


@pytest.mark.parametrize("answer, expected", [
    ("AC2", "AC2"), ("2", "AC2"), ("none", "none"), ("None", "none"),
    ("no", None), ("null", None), ("", None), ("AC0", None), ("[1]", None),
])
def test_the_parser_reads_the_criterion_from_raw_yaml(answer, expected):
    (finding,), err, valid = parse_and_validate_findings(
        findings(finding_yaml("F001", "medium", title="t", criterion=answer)), "test-falsifier")
    assert valid and err is None and finding.criterion == expected


@pytest.mark.parametrize("severity_line", ['    severity: "critical"', None], ids=["unknown", "missing"])
def test_a_criterion_beside_an_unknown_or_missing_severity_is_ignored(severity_line):
    # Both default to medium, which must not make the finding a follow-up.
    item = finding_yaml("F001", "medium", title="t", criterion="none").replace('    severity: "medium"', severity_line or "")
    (finding,), _, _ = parse_and_validate_findings(findings(item.replace("\n\n", "\n")), "test-falsifier")
    assert (finding.severity, finding.criterion) == ("medium", None)


def test_the_brief_numbers_the_criteria_and_asks_which_one_a_finding_concerns():
    role = get_reviewer_role("test-falsifier")
    with_criteria = role.render_brief(TaskSpec(task_id="T", repository="r", objective="o",
                                               acceptance_criteria=CRITERIA), "diff")
    assert "AC1. Rejects an empty token" in with_criteria and "AC2. Pass deterministic verification suite" in with_criteria
    assert 'criterion: "AC1"' in with_criteria and "recorded as a follow-up" in with_criteria
    without = role.render_brief(TaskSpec(task_id="T", repository="r", objective="o"), "diff")
    assert "criterion:" not in without and "None specified." in without


@pytest.mark.parametrize("changes, outside", [
    ({}, True),
    ({"status": "likely"}, True), ({"status": "confirmed"}, True),  # reconciliation moves open findings in place
    ({"status": "false_positive"}, False),
    ({"severity": "high"}, False), ({"severity": "blocker"}, False),
    ({"criterion": "AC1"}, False), ({"criterion": None}, False),
    ({"category": "security"}, False), ({"category": "auth"}, False), ({"category": "regression"}, False),
    ({"reviewer_role": "security-reviewer"}, False), ({"reviewer_role": "regression-reviewer"}, False),
])
def test_which_findings_fall_outside_the_criteria(changes, outside):
    fields = {"severity": "medium", "criterion": "none", "category": "test_gap", "reviewer_role": "test-falsifier",
              "status": "open", **changes}
    finding = ReviewFinding(id="F001", title="t", description="d", **fields)
    task = TaskSpec(task_id="T", repository="r", objective="o", acceptance_criteria=CRITERIA)
    assert is_outside_acceptance_criteria(finding, task) is outside
    assert is_outside_acceptance_criteria(finding, TaskSpec(task_id="T", repository="r", objective="o")) is False


def test_the_limit_deferral_leaves_scope_follow_ups_out_and_matches_by_identity():
    low = _finding("F001", "low")
    dismissed_twin = _finding("F001", "medium", status="false_positive", resolution_reason="covered")
    outside = _finding("F002", "medium", criterion="none")
    cycle = _cycle(low, dismissed_twin, outside)
    cycle.scope_follow_ups = [outside]
    # Matching by id dropped the LOW finding along with its dismissed twin.
    assert deferrable_follow_ups(cycle) == [low]
    assert cycle.remediation_findings == [low, dismissed_twin]


def test_follow_ups_are_merged_with_the_file_and_only_new_ones_reach_the_ledger(tmp_path):
    repo = _init_test_git_repo(tmp_path / "repo")
    orchestrator = _orchestrator(repo, tmp_path)
    spec = TaskSpec(task_id="MERGE", repository="r", objective="o")
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    # A file written before #87: no reason, a LOW left at the limit; and the same
    # finding met again after a resume.
    earlier = _finding("NIT-3", "low")
    (run_dir / "follow_ups.yaml").write_text(yaml.dump({"follow_ups": [earlier.to_dict()]}), encoding="utf-8")
    outside = _finding("F009", "medium", criterion="none")
    entries = orchestrator._record_follow_ups(spec, run_dir, [
        FollowUp(earlier, FOLLOW_UP_LOW_AT_LIMIT, 2), FollowUp(outside, FOLLOW_UP_OUTSIDE_CRITERIA, 1),
        FollowUp(outside, FOLLOW_UP_OUTSIDE_CRITERIA, 2)])
    assert [(e["id"], e.get("follow_up_reason")) for e in entries] == [("NIT-3", None), ("F009", FOLLOW_UP_OUTSIDE_CRITERIA)]
    assert orchestrator._record_follow_ups(spec, run_dir, [FollowUp(outside, FOLLOW_UP_OUTSIDE_CRITERIA, 3)]) == entries
    logged = [e for e in orchestrator.ledger.read_entries()[0] if e.action == "findings_deferred_as_follow_ups"]
    assert [e.metadata["finding_ids"] for e in logged] == [["F009"]]


# -- the closed loop ------------------------------------------------------------------------------

def test_a_medium_finding_outside_the_criteria_is_a_follow_up_and_the_task_completes(tmp_path):
    r = run(tmp_path, "SCOPE-ONLY", answers(**{"test-falsifier": MEDIUM_NONE}))

    assert r.res.final_state == "complete", r.res.error_message
    assert r.remediated == [] and r.res.remediation_cycles_count == 0
    (entry,) = follow_ups(r.run_dir)
    assert (entry["title"], entry["criterion"], entry["follow_up_reason"], entry["follow_up_cycle"]) == (
        "Fraction zero undocumented", "none", FOLLOW_UP_OUTSIDE_CRITERIA, 1)
    assert "outside the acceptance criteria" in (r.run_dir / "follow_ups.md").read_text(encoding="utf-8")
    assert "## Follow-ups" in (r.run_dir / "summary.md").read_text(encoding="utf-8")
    assert "Recorded as Follow-ups" in (r.run_dir / "reconciliation_report.md").read_text(encoding="utf-8")
    (deferred,) = _actions(r.entries, "findings_deferred_as_follow_ups")
    assert deferred.metadata["reasons"] == [FOLLOW_UP_OUTSIDE_CRITERIA]
    (shown,) = work_result_document(r.res, [])["follow_ups"]
    assert (shown["title"], shown["reason"], shown["criterion"]) == ("Fraction zero undocumented",
                                                                     FOLLOW_UP_OUTSIDE_CRITERIA, "none")


@pytest.mark.parametrize("item, criteria", [
    pytest.param(finding_yaml("F001", "medium", criterion="AC1", title="t"), CRITERIA, id="tied_to_a_criterion"),
    pytest.param(finding_yaml("F001", "medium", title="t"), CRITERIA, id="no_answer"),
    pytest.param(finding_yaml("F001", "high", criterion="none", title="t"), CRITERIA, id="high"),
    pytest.param(finding_yaml("F001", "medium", criterion="none", category="security", title="t"), CRITERIA, id="security"),
    pytest.param(finding_yaml("F001", "medium", criterion="none", category="regression", title="t"), CRITERIA,
                 id="regression"),
    pytest.param(finding_yaml("F001", "medium", criterion="none", title="t"), [], id="task_without_criteria"),
])
def test_these_findings_still_drive_remediation(tmp_path, item, criteria):
    r = run(tmp_path, "SCOPE-KEPT", answers(**{"test-falsifier": findings(item)}), criteria=criteria)

    assert r.remediated and [f.id for f in r.remediated[0]] == ["F001"]
    assert follow_ups(r.run_dir) == []


def test_remediation_gets_only_the_findings_inside_the_criteria_even_when_ids_collide(tmp_path):
    reviewer = answers(**{
        "correctness-reviewer": findings(finding_yaml("F001", "medium", criterion="AC1", title="Empty token accepted")),
        "test-falsifier": MEDIUM_NONE,
    })
    r = run(tmp_path, "SCOPE-MIXED", reviewer, cycles=1, remediate_in_backend=True)

    prompts = [c["prompt"] for c in r.backend.executed_calls if c["role"] == "remediation"]
    assert prompts, "the finding inside the criteria is remediated"
    assert "Empty token accepted" in prompts[0] and "Fraction zero undocumented" not in prompts[0]
    assert [e.metadata["findings_count"] for e in _actions(r.entries, "remediation_timeout_derived")][0] == 1
    assert [e["title"] for e in follow_ups(r.run_dir)] == ["Fraction zero undocumented"]


def test_a_follow_up_from_a_role_that_is_not_re_run_survives_later_cycles(tmp_path):
    reviewer = answers(**{
        "correctness-reviewer": [findings(finding_yaml("C1", "medium", criterion="AC1", category="architecture",
                                                       title="Layering broken")), "findings: []\n"],
        "simplicity-reviewer": findings(finding_yaml("S1", "low", criterion="none", category="simplicity",
                                                     title="Helper could be inlined")),
    })
    r = run(tmp_path, "SCOPE-SURVIVES", reviewer)

    assert r.res.final_state == "complete", r.res.error_message
    assert r.res.remediation_cycles_count == 1
    assert "simplicity-reviewer" not in r.res.review_cycles[-1].reviewer_results
    assert [(e["title"], e["follow_up_cycle"]) for e in follow_ups(r.run_dir)] == [("Helper could be inlined", 1)]


def test_at_the_limit_a_low_inside_and_a_medium_outside_the_criteria_are_both_follow_ups(tmp_path):
    reviewer = answers(**{"test-falsifier": findings(
        finding_yaml("L1", "low", criterion="AC1", title="One more input"),
        finding_yaml("M1", "medium", criterion="none", title="Decimal zero undocumented"))})
    r = run(tmp_path, "SCOPE-LIMIT", reviewer, cycles=1)

    assert r.res.final_state == "complete", r.res.error_message
    assert {e["title"]: e["follow_up_reason"] for e in follow_ups(r.run_dir)} == {
        "Decimal zero undocumented": FOLLOW_UP_OUTSIDE_CRITERIA, "One more input": FOLLOW_UP_LOW_AT_LIMIT}
    assert not (r.run_dir / "decision_packet.md").exists()


def test_without_independent_review_only_follow_ups_park_at_once_and_reach_the_packet(tmp_path):
    # Per role: the regression reviewer's copy would be exempt and drive remediation.
    outside = _RAISED_FINDING + "    criterion: none\n"
    res, run_dir, entries = _run_review_unavailable(tmp_path, "SCOPE-UNAVAIL", _GOOD_SOURCE,
                                                    reviews={"correctness-reviewer": outside},
                                                    max_remediation_cycles=2)

    assert res.final_state == "awaiting_human" and not _actions(entries, "remediation_started")
    packet = (run_dir / "decision_packet.md").read_text(encoding="utf-8")
    assert "Follow-up (outside the acceptance criteria): [MEDIUM] Extra helper is untested (correctness-reviewer)" in packet


def test_a_stage_7_decision_packet_lists_the_follow_ups(tmp_path):
    # Accepting a tombstone is a boundary only the post-review gate checks.
    r = run(tmp_path, "SCOPE-STAGE7", answers(**{"test-falsifier": MEDIUM_NONE}),
            planned_actions=["accept a tombstone for the duplicated helper"])

    assert r.res.final_state == "awaiting_human" and r.res.review_cycles, r.res.error_message
    packet = (r.run_dir / "decision_packet.md").read_text(encoding="utf-8")
    assert "slop_debt_acceptance" in packet
    assert "Follow-up (outside the acceptance criteria): [MEDIUM] Fraction zero undocumented (test-falsifier)" in packet
