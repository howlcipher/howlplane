"""
test_howlframe_app_skill.py

Deterministic tests verifying Improvement #54:
1. General HowlFrame application development skill exists with valid frontmatter.
2. Skill is indexed in skills manifest and .agents/skills.json.
3. ProjectAdapter automatically assigns 'howlframe-app-development' to discovered HowlFrame projects.
4. ReviewRunner exposes HowlFrame application rules in reviewer briefs, for diffs that change `.howl` source.
5. GovernedTaskOrchestrator provides HowlFrame guidance in implementation prompts.
6. Real HowlNotes repository discovers 'howlframe-app-development' skill.
"""

import json
from pathlib import Path

import pytest
import yaml

from howlplane.control_plane.agent_execution import AgentExecutionResult

from howlplane.control_plane.orchestrator import GovernedTaskOrchestrator, OrchestrationConfig
from howlplane.control_plane.project_adapter import ProjectAdapter
from howlplane.control_plane.review_runner import ReviewRunner
from howlplane.control_plane.reviewers import build_skill_context, diff_touches_howl
from howlplane.control_plane.task_spec import TaskSpec


REPO_ROOT = Path(__file__).resolve().parent.parent


def test_howlframe_app_skill_file_and_frontmatter():
    """Proves that .agents/skills/howlframe-app-development/SKILL.md exists and has valid metadata."""
    skill_file = REPO_ROOT / ".agents" / "skills" / "howlframe-app-development" / "SKILL.md"
    assert skill_file.is_file(), f"Skill file missing at {skill_file}"

    content = skill_file.read_text(encoding="utf-8")
    assert content.startswith("---")
    parts = content.split("---", 2)
    assert len(parts) >= 3, "Frontmatter not properly bounded by ---"

    meta = yaml.safe_load(parts[1])
    assert meta["name"] == "howlframe-app-development"
    assert meta["tier"] == 2
    assert "HowlFrame" in meta["description"]
    assert "(http_server" in content
    assert "(web_app" in content
    assert "(cli_app" in content
    assert "(store_open" in content
    assert "scripts/build.sh" in content
    assert "scripts/test.sh" in content


def test_skills_manifest_and_index_include_howlframe_app_dev():
    """Proves skills manifest in AGENTS.md and .agents/skills.json include the new skill."""
    agents_md = (REPO_ROOT / "AGENTS.md").read_text(encoding="utf-8")
    assert "howlframe-app-development" in agents_md
    assert ".agents/skills/howlframe-app-development/SKILL.md" in agents_md

    skills_json_path = REPO_ROOT / ".agents" / "skills.json"
    if skills_json_path.is_file():
        data = json.loads(skills_json_path.read_text(encoding="utf-8"))
        skills_list = data.get("skills", []) if isinstance(data, dict) else data
        skill_names = [s.get("name") for s in skills_list]
        assert "howlframe-app-development" in skill_names


def test_project_adapter_auto_selects_howlframe_skill(tmp_path: Path):
    """Proves ProjectAdapter auto-assigns howlframe-app-development skill on .howl detection."""
    app_dir = tmp_path / "app"
    app_dir.mkdir()
    (app_dir / "backend.howl").write_text('(http_server 8080 (print "ok"))\n', encoding="utf-8")

    ctx = ProjectAdapter.discover(tmp_path)
    assert "howlframe" in ctx.project_types
    assert "howlframe-app-development" in ctx.skills


HOWL_DIFF = (
    "diff --git a/apps/notes/backend.howl b/apps/notes/backend.howl\n"
    "--- a/apps/notes/backend.howl\n+++ b/apps/notes/backend.howl\n"
    "@@ -1 +1,2 @@\n+(route '/tags' (lambda (req) (res_json 200 (list))))\n"
)
PYTHON_DIFF = (
    "diff --git a/src/tags.py b/src/tags.py\n--- a/src/tags.py\n+++ b/src/tags.py\n"
    "@@ -1 +1,2 @@\n+def tags():\n+    return []\n"
)


class _BriefCapture:
    """A reviewer backend that keeps the brief it is given and answers clean."""

    agent_id = "claude_code"
    enforces_read_only = True

    def __init__(self):
        self.briefs = []

    def is_available(self):
        return True

    def execute(self, task, cwd, role, prompt_override=None, **kwargs):
        self.briefs.append(prompt_override)
        return AgentExecutionResult(agent_id=self.agent_id, role=role, command="capture", exit_code=0,
                                    stdout="findings: []\n", stderr="", duration_seconds=0.1, success=True)


@pytest.mark.parametrize("diff, rules", [(HOWL_DIFF, True), (PYTHON_DIFF, False)],
                         ids=["howl_change", "python_change"])
def test_review_runner_context_exposure(tmp_path, diff, rules):
    """Reviewers get the HowlFrame rules only for a diff that changes `.howl` source (issues.md #30).

    A repository holding any `.howl` file gives every task the skill, so a pure
    Python change was reviewed against HowlFrame rules. The brief is captured
    from the real path. An earlier version of this test rebuilt the context
    inside its own reviewer function, so it checked nothing ReviewRunner did.
    """
    task = TaskSpec(
        task_id="TASK-HF-01",
        repository="howlnotes",
        objective="Add tag filtering to notes backend",
        required_skills=["howlframe-app-development"],
    )
    backend = _BriefCapture()
    ReviewRunner.execute_review_cycle(task=task, diff_content=diff, reviewer_roles=["correctness-reviewer"],
                                      cwd=tmp_path, backend=backend)

    (brief,) = backend.briefs
    assert "howlframe-app-development" in brief
    assert ("HowlFrame Application Rules & Invariants" in brief) is rules


@pytest.mark.parametrize("diff, touches", [
    (HOWL_DIFF, True),
    (PYTHON_DIFF, False),
    ("diff --git a/old.howl b/new.py\n--- a/old.howl\n+++ b/new.py\n", True),   # renamed away
    ("diff --git a/gone.howl b/gone.howl\ndeleted file mode 100644\n--- a/gone.howl\n+++ /dev/null\n", True),
    ('diff --git "a/my app.howl" "b/my app.howl"\n', True),                       # quoted path
    ("diff --git a/notes.md b/notes.md\n+see backend.howl for details\n", False),  # only mentioned
], ids=["changed", "python", "renamed_away", "deleted", "quoted", "mentioned_only"])
def test_a_diff_touches_howl_source_only_through_its_file_headers(diff, touches):
    assert diff_touches_howl(diff) is touches


def test_no_diff_yet_keeps_the_rules():
    task = TaskSpec(task_id="T", repository="r", objective="o", required_skills=["howlframe-app-development"])
    assert "HowlFrame Application Rules & Invariants" in build_skill_context(task)
    plain = TaskSpec(task_id="T", repository="r", objective="o", required_skills=["python"])
    assert "HowlFrame" not in (build_skill_context(plain, HOWL_DIFF) or "")


def test_orchestrator_implementation_prompt_guidance():
    """Proves GovernedTaskOrchestrator includes HowlFrame application guidance in implementation prompt."""
    orch = GovernedTaskOrchestrator(REPO_ROOT, config=OrchestrationConfig(record_evidence=False))
    task = TaskSpec(
        task_id="TASK-HF-02",
        repository="howlnotes",
        objective="Implement note deletion route",
        required_skills=["howlframe-app-development"],
    )

    prompt = orch._build_implementation_prompt(task)
    assert "HowlFrame Application Guidance" in prompt
    assert "bash scripts/build.sh" in prompt
    assert "bash scripts/test.sh" in prompt
    assert "capability gates" in prompt


def test_real_howlnotes_discovery():
    """Proves discovery against real HowlNotes repo (if present) includes howlframe-app-development."""
    howlnotes_path = Path("/run/media/system/tallgeese/dev/howlnotes")
    if howlnotes_path.is_dir():
        ctx = ProjectAdapter.discover(howlnotes_path)
        assert "howlframe" in ctx.project_types
        assert "howlframe-app-development" in ctx.skills
        assert ctx.build_commands == [["bash", "scripts/build.sh"]]
        assert ctx.test_commands == [["bash", "scripts/test.sh"]]
