"""
test_project_adapter.py

Unit and regression tests for ProjectAdapter discovery, HowlFrame stack recognition,
script convention resolution, nested module awareness, and sovereign command overrides.
"""

import errno
import os
from pathlib import Path
import pytest

from howlplane.control_plane import project_adapter
from howlplane.control_plane.project_adapter import ProjectAdapter, ProjectContext


def test_synthetic_howlframe_repo_discovery(tmp_path: Path):
    app_dir = tmp_path / "app"
    app_dir.mkdir()
    (app_dir / "backend.howl").write_text(
        '(http_server 8080\n  (route "/" (lambda (req) (print "ok"))))\n',
        encoding="utf-8",
    )
    (app_dir / "frontend.howl").write_text(
        '(web_app\n  (defun render () (print "ui")))\n',
        encoding="utf-8",
    )

    ctx = ProjectAdapter.discover(tmp_path)
    assert ctx.name == tmp_path.name
    assert "howlframe" in ctx.project_types
    assert ctx.metadata["howl_source_count"] == 2
    assert sorted(ctx.metadata["howl_sources"]) == ["app/backend.howl", "app/frontend.howl"]
    assert sorted(ctx.metadata["apparent_targets"]) == ["http_server", "web_app"]
    assert ctx.test_commands == []
    assert ctx.build_commands == []


def test_howlframe_with_scripts_and_pinned_revision(tmp_path: Path):
    app_dir = tmp_path / "app"
    app_dir.mkdir()
    (app_dir / "cli.howl").write_text('(cli_app (print "hello"))\n', encoding="utf-8")

    scripts_dir = tmp_path / "scripts"
    scripts_dir.mkdir()
    (scripts_dir / "build.sh").write_text("#!/bin/bash\necho build\n", encoding="utf-8")
    (scripts_dir / "test.sh").write_text("#!/bin/bash\necho test\n", encoding="utf-8")
    (scripts_dir / "lint.sh").write_text("#!/bin/bash\necho lint\n", encoding="utf-8")
    (scripts_dir / "bootstrap.sh").write_text(
        '#!/bin/bash\nPINNED_HOWLFRAME_REV="abcdef1234567890"\n',
        encoding="utf-8",
    )

    tests_dir = tmp_path / "tests"
    tests_dir.mkdir()
    (tests_dir / "go.mod").write_text("module example.com/tests\n\ngo 1.22\n", encoding="utf-8")

    ctx = ProjectAdapter.discover(tmp_path)
    assert ctx.project_types == ["howlframe"]
    assert ctx.metadata["howlframe_pinned_rev"] == "abcdef1234567890"
    assert ctx.metadata["test_module"] == "tests/go.mod"
    assert ctx.metadata["nested_modules"] == [{"type": "go", "path": "tests"}]
    assert ctx.build_commands == [["bash", "scripts/build.sh"]]
    assert ctx.test_commands == [["bash", "scripts/test.sh"]]
    assert ctx.lint_commands == [["bash", "scripts/lint.sh"]]

    plan = ProjectAdapter.create_verification_plan(ctx, "TASK-HN")
    assert len(plan.steps) == 3
    assert plan.steps[0].category == "lint"
    assert plan.steps[0].command == ["bash", "scripts/lint.sh"]
    assert plan.steps[1].category == "build"
    assert plan.steps[1].command == ["bash", "scripts/build.sh"]
    assert plan.steps[2].category == "unit_test"
    assert plan.steps[2].command == ["bash", "scripts/test.sh"]


def test_explicit_manifest_overrides_heuristics_and_scripts(tmp_path: Path):
    app_dir = tmp_path / "app"
    app_dir.mkdir()
    (app_dir / "main.howl").write_text('(cli_app (print "run"))\n', encoding="utf-8")

    scripts_dir = tmp_path / "scripts"
    scripts_dir.mkdir()
    (scripts_dir / "build.sh").write_text("#!/bin/bash\nexit 0\n", encoding="utf-8")
    (scripts_dir / "test.sh").write_text("#!/bin/bash\nexit 0\n", encoding="utf-8")

    (tmp_path / ".ai-project.toml").write_text(
        """
name = "sovereign-app"
project_type = ["howlframe", "custom"]
skills = ["software_development"]

[commands]
build = ["custom-builder", "--release"]
test = ["custom-runner", "--all"]
lint = ["custom-linter"]
""",
        encoding="utf-8",
    )

    ctx = ProjectAdapter.discover(tmp_path)
    assert ctx.name == "sovereign-app"
    assert ctx.has_manifest is True
    assert ctx.project_types == ["howlframe", "custom"]
    assert ctx.build_commands == [["custom-builder", "--release"]]
    assert ctx.test_commands == [["custom-runner", "--all"]]
    assert ctx.lint_commands == [["custom-linter"]]


def test_unrelated_arbitrary_shell_scripts_not_executed_as_commands(tmp_path: Path):
    scripts_dir = tmp_path / "scripts"
    scripts_dir.mkdir()
    (scripts_dir / "deploy.sh").write_text("#!/bin/bash\necho deploy\n", encoding="utf-8")
    (scripts_dir / "clean_up.sh").write_text("#!/bin/bash\necho cleanup\n", encoding="utf-8")
    (scripts_dir / "setup_infra.sh").write_text("#!/bin/bash\necho infra\n", encoding="utf-8")

    tools_dir = tmp_path / "tools"
    tools_dir.mkdir()
    (tools_dir / "helper.sh").write_text("#!/bin/bash\necho helper\n", encoding="utf-8")

    ctx = ProjectAdapter.discover(tmp_path)
    assert ctx.build_commands == []
    assert ctx.test_commands == []
    assert ctx.lint_commands == []
    assert ctx.project_types == []


def test_nested_go_module_without_scripts_falls_back_to_cd(tmp_path: Path):
    tests_dir = tmp_path / "tests"
    tests_dir.mkdir()
    (tests_dir / "go.mod").write_text("module tests\n\ngo 1.22\n", encoding="utf-8")
    (tests_dir / "suite_test.go").write_text("package main\n", encoding="utf-8")

    ctx = ProjectAdapter.discover(tmp_path)
    assert ctx.test_commands == [["bash", "-c", "cd tests && go test ./..."]]
    assert ctx.metadata["test_module"] == "tests/go.mod"


def test_standard_stacks_discovery(tmp_path: Path):
    # Python
    py_dir = tmp_path / "py_proj"
    py_dir.mkdir()
    (py_dir / "pyproject.toml").write_text("[project]\nname = 'test'\n", encoding="utf-8")
    ctx_py = ProjectAdapter.discover(py_dir)
    assert "python" in ctx_py.project_types
    assert ctx_py.test_commands == [["pytest"]]
    assert ctx_py.lint_commands == [["flake8"]]

    # Go
    go_dir = tmp_path / "go_proj"
    go_dir.mkdir()
    (go_dir / "go.mod").write_text("module mypkg\n\ngo 1.22\n", encoding="utf-8")
    ctx_go = ProjectAdapter.discover(go_dir)
    assert "go" in ctx_go.project_types
    assert ctx_go.test_commands == [["go", "test", "./..."]]
    assert ctx_go.build_commands == [["go", "build", "./..."]]
    assert ctx_go.lint_commands == [["go", "vet", "./..."]]

    # Node
    node_dir = tmp_path / "node_proj"
    node_dir.mkdir()
    (node_dir / "package.json").write_text('{"name": "test"}\n', encoding="utf-8")
    ctx_node = ProjectAdapter.discover(node_dir)
    assert "javascript" in ctx_node.project_types
    assert ctx_node.test_commands == [["npm", "test"]]

    # Rust
    rust_dir = tmp_path / "rust_proj"
    rust_dir.mkdir()
    (rust_dir / "Cargo.toml").write_text('[package]\nname = "test"\n', encoding="utf-8")
    ctx_rust = ProjectAdapter.discover(rust_dir)
    assert "rust" in ctx_rust.project_types
    assert ctx_rust.test_commands == [["cargo", "test"]]
    assert ctx_rust.build_commands == [["cargo", "build"]]


def test_howlplane_root_discovery_regression():
    repo_root = Path(__file__).resolve().parents[1]
    ctx = ProjectAdapter.discover(repo_root)

    assert "go" in ctx.project_types
    assert "python" in ctx.project_types
    assert "howlframe" in ctx.project_types
    assert ctx.has_agents_md is True
    assert ctx.test_commands == [["make", "test"]]
    assert ctx.build_commands == [["make", "build"]]
    assert ctx.lint_commands == [["make", "lint"]]
    assert "integrations/howlframe/project_context_audit.howl" in ctx.metadata["howl_sources"]
    assert "cli_app" in ctx.metadata["apparent_targets"]


# --- Formatting command discovery (HOWLFRAM-SLOPFIX-07) -----------------------
#
# A Claude implementation attempt was denied `gofmt -l` and `go fmt` because no
# formatting command was discoverable for any language, so the bounded allow
# list could never contain one.


def test_go_project_discovers_both_formatter_forms(tmp_path: Path):
    (tmp_path / "go.mod").write_text("module example.com/x\n\ngo 1.22\n", encoding="utf-8")

    ctx = ProjectAdapter.discover(tmp_path)

    assert ["go", "fmt", "./..."] in ctx.format_commands
    assert ["gofmt", "-l", "."] in ctx.format_commands


def test_format_discovery_survives_fully_specified_command_set(tmp_path: Path):
    """Formatting is discovered even when test/build/lint are all explicit.

    The stack heuristics only run when one of those three is still missing. A
    formatter discovered inside that block would be silently unavailable to
    exactly the mature projects most likely to gate on formatting in CI.
    """
    (tmp_path / "go.mod").write_text("module example.com/x\n\ngo 1.22\n", encoding="utf-8")
    (tmp_path / ".ai-project.toml").write_text(
        '[commands]\ntest = ["go", "test", "./..."]\n'
        'build = ["go", "build", "./..."]\n'
        'lint = ["go", "vet", "./..."]\n',
        encoding="utf-8",
    )

    ctx = ProjectAdapter.discover(tmp_path)

    assert ctx.test_commands and ctx.build_commands and ctx.lint_commands
    assert ctx.format_commands, "formatter must be discovered outside the heuristics gate"


def test_makefile_target_is_added_alongside_the_language_default(tmp_path: Path):
    """A wrapper target must not suppress the language-native formatter.

    An agent told to format Go code reaches for `gofmt`. Granting only
    `make fmt` leaves that blocked, which is the original failure again.
    """
    (tmp_path / "go.mod").write_text("module example.com/x\n\ngo 1.22\n", encoding="utf-8")
    (tmp_path / "Makefile").write_text("fmt:\n\tgo fmt ./...\n", encoding="utf-8")

    ctx = ProjectAdapter.discover(tmp_path)

    assert ["make", "fmt"] in ctx.format_commands
    assert ["gofmt", "-l", "."] in ctx.format_commands


def test_python_formatter_only_granted_when_configured(tmp_path: Path):
    (tmp_path / "pyproject.toml").write_text(
        "[tool.black]\nline-length = 100\n", encoding="utf-8"
    )

    ctx = ProjectAdapter.discover(tmp_path)

    assert ["black", "."] in ctx.format_commands


def test_project_without_known_formatter_gets_none(tmp_path: Path):
    """No language gets a formatter it has no toolchain for."""
    (tmp_path / "package.json").write_text('{"name": "x"}\n', encoding="utf-8")

    ctx = ProjectAdapter.discover(tmp_path)

    assert ctx.format_commands == []


def test_formatting_never_enters_the_verification_plan(tmp_path: Path):
    """Formatting is implementation work, not a deterministic gate.

    Adding it to the plan would change what every change is verified against.
    """
    (tmp_path / "go.mod").write_text("module example.com/x\n\ngo 1.22\n", encoding="utf-8")

    ctx = ProjectAdapter.discover(tmp_path)
    plan = ProjectAdapter.create_verification_plan(ctx, "TASK-FMT-01")

    assert ctx.format_commands
    rendered = [
        step.command if isinstance(step.command, str) else " ".join(step.command)
        for step in plan.steps
    ]
    assert not any("fmt" in command for command in rendered), rendered


# --- Malformed and wrong-typed manifests --------------------------------------
#
# Discovery reads files the repository controls, so no manifest content may
# crash it. Each case sits beside a go.mod, whose heuristics are the fallback.

TOML = ".ai-project.toml"
YAML = "project_manifest.yaml"
BOTH_FORMATS = pytest.mark.parametrize("filename", [TOML, YAML])


def _discover_beside_go_mod(root: Path, filename: str = "", content: "str | bytes" = b""):
    """Discover a Go repository holding the manifest, and check it can be planned."""
    (root / "go.mod").write_text("module example.com/x\n", encoding="utf-8")
    if filename:
        raw = content.encode("utf-8") if isinstance(content, str) else content
        (root / filename).write_bytes(raw)
    ctx = ProjectAdapter.discover(root)
    ProjectAdapter.create_verification_plan(ctx, "TASK-MANIFEST")
    return ctx


def _assert_go_fallback(ctx: ProjectContext, root: Path, filename: str) -> None:
    assert ctx.has_manifest is True
    assert ctx.metadata["manifest_error"].startswith(f"{filename}: ")
    assert "manifest_warnings" not in ctx.metadata
    assert ctx.name == root.name
    assert ctx.project_types == ["go"]
    assert ctx.test_commands == [["go", "test", "./..."]]
    assert ctx.build_commands == [["go", "build", "./..."]]
    assert ctx.lint_commands == [["go", "vet", "./..."]]


@pytest.mark.parametrize(
    "filename, content, diagnostic",
    [
        (TOML, 'name = "x"\ntoken = s3cret\n', "TOMLDecodeError at line 2"),
        (TOML, 'name = "x', "TOMLDecodeError"),
        (TOML, b'name = "\xff"\n', "UnicodeDecodeError"),
        (TOML, "a = " + "[" * 100_000, "RecursionError"),
        (YAML, "name: x\ntoken: [s3cret\n", "ParserError at line 3"),
        (YAML, b"name: \xff\n", "ReaderError"),
        (YAML, "a: " + "[" * 100_000, "RecursionError"),
        (YAML, "flag: !!bool s3cret\n", "KeyError"),
        (YAML, "day: 2026-13-45\n", "ValueError"),
        (YAML, "day: !!timestamp s3cret\n", "AttributeError"),
        (YAML, "- name\n- x\n", "got list"),
        (YAML, "s3cret\n", "got str"),
        (YAML, "false\n", "got bool"),
        (YAML, "[]\n", "got list"),
    ],
)
def test_broken_manifest_falls_back_to_heuristics(tmp_path: Path, filename, content, diagnostic):
    ctx = _discover_beside_go_mod(tmp_path, filename, content)

    _assert_go_fallback(ctx, tmp_path, filename)
    assert diagnostic in ctx.metadata["manifest_error"]
    assert "s3cret" not in ctx.metadata["manifest_error"]


@BOTH_FORMATS
@pytest.mark.parametrize("kind", ["symlink", "dangling symlink", "directory", "fifo"])
def test_non_regular_manifest_is_refused_unopened(tmp_path: Path, filename, kind):
    root = tmp_path / "repo"
    root.mkdir()
    manifest = root / filename
    if kind == "directory":
        manifest.mkdir()
    elif kind == "fifo":
        os.mkfifo(manifest)  # opening it would block forever
    else:
        target = tmp_path / "outside"
        if kind == "symlink":
            target.write_text("", encoding="utf-8")
        manifest.symlink_to(target)

    ctx = _discover_beside_go_mod(root)

    _assert_go_fallback(ctx, root, filename)
    expected = "a symbolic link" if "symlink" in kind else "not a regular file"
    assert expected in ctx.metadata["manifest_error"]


@BOTH_FORMATS
def test_unreadable_manifest_falls_back(tmp_path: Path, monkeypatch, filename):
    """chmod does not stop root, so the open itself is made to fail."""

    def deny(path, *args, **kwargs):
        if Path(path).name == filename:
            raise PermissionError(errno.EACCES, "Permission denied", str(path))
        return open(path, *args, **kwargs)

    monkeypatch.setattr(project_adapter, "open", deny, raising=False)
    ctx = _discover_beside_go_mod(tmp_path, filename)

    _assert_go_fallback(ctx, tmp_path, filename)
    assert "Permission denied" in ctx.metadata["manifest_error"]


def test_broken_toml_does_not_fall_through_to_yaml(tmp_path: Path):
    (tmp_path / YAML).write_text(
        "name: from-yaml\ncommands:\n  test: [yaml-runner]\n", encoding="utf-8"
    )
    _assert_go_fallback(_discover_beside_go_mod(tmp_path, TOML, "name ="), tmp_path, TOML)


@BOTH_FORMATS
@pytest.mark.parametrize("content", ["", "# only a comment\n"])
def test_empty_manifest_is_not_an_error(tmp_path: Path, filename, content):
    ctx = _discover_beside_go_mod(tmp_path, filename, content)

    assert ctx.has_manifest is True
    assert ctx.metadata == {}
    assert ctx.name == tmp_path.name
    assert ctx.test_commands == [["go", "test", "./..."]]


# JSON values are valid YAML flow values and, for these cases, valid TOML ones.
@pytest.mark.parametrize(
    "filename, line, field",
    [
        (filename, f"{key} {'=' if filename == TOML else ':'} {value}", key)
        for filename, types_key in ((TOML, "project_type"), (YAML, "project_types"))
        for key, values in (
            ("name", ("7", '""', '"  "', "[]")),
            (types_key, ('"go"', '["go", 1]', '[""]')),
            ("skills", ('"python"', '["python", 1]', '[" "]')),
            ("commands", ('"make"', "[]")),
            ("security", ('"none"', "[]")),
            ("metadata", ('"x"', "[]")),
            ("verification", ('"x"', "[]")),
        )
        for value in values
    ]
    + [
        (TOML, 'security.capabilities = "git:read"', "security.capabilities"),
        (TOML, "security.capabilities = [1]", "security.capabilities"),
        (YAML, "capabilities: git:read", "capabilities"),
        (YAML, "capabilities: [1]", "capabilities"),
        (YAML, "skills:", "skills"),
        (YAML, "commands:", "commands"),
        (TOML, 'verification.timeouts = "fast"', "verification.timeouts"),
        (YAML, "verification: {timeouts: [ab]}", "verification.timeouts"),
    ],
)
def test_wrong_typed_field_is_ignored_and_reported(tmp_path: Path, filename, line, field):
    """A .howl source makes discovery append to project_types and skills."""
    (tmp_path / "main.howl").write_text("(cli_app)\n", encoding="utf-8")

    ctx = _discover_beside_go_mod(tmp_path, filename, line + "\n")

    (warning,) = ctx.metadata["manifest_warnings"]
    assert warning.startswith(f"{field}: expected ")
    assert "manifest_error" not in ctx.metadata
    assert ctx.has_manifest is True
    assert ctx.name == tmp_path.name
    assert ctx.project_types == ["howlframe", "go"]
    assert ctx.skills == ["howlframe-app-development"]
    assert ctx.capabilities == []
    assert ctx.step_timeouts == {}
    assert ctx.test_commands == [["go", "test", "./..."]]


@BOTH_FORMATS
@pytest.mark.parametrize("value", ["7", '""', "[]", '["go", 1]', '["go", ""]', '[" "]', "{}"])
def test_invalid_command_is_ignored_and_valid_siblings_kept(tmp_path: Path, filename, value):
    content = (
        f'[commands]\ntest = {value}\nbuild = "builder"\nlint = ["cut", "-d", " "]\n'
        if filename == TOML
        else f'commands:\n  test: {value}\n  build: builder\n  lint: ["cut", "-d", " "]\n'
    )
    ctx = _discover_beside_go_mod(tmp_path, filename, content)

    (warning,) = ctx.metadata["manifest_warnings"]
    assert warning.startswith("commands.test: expected ")
    assert ctx.test_commands == [["go", "test", "./..."]]
    assert ctx.build_commands == [["builder"]]
    assert ctx.lint_commands == [["cut", "-d", " "]]


def test_invalid_hygiene_command_falls_through_to_its_alias(tmp_path: Path):
    ctx = _discover_beside_go_mod(
        tmp_path, TOML, '[commands]\nhygiene = 1\nrepository_hygiene = ["tidy"]\nfmt = false\n'
    )
    assert ctx.hygiene_commands == [["tidy"]]
    assert [w.split(":")[0] for w in ctx.metadata["manifest_warnings"]] == [
        "commands.fmt", "commands.hygiene",
    ]


@pytest.mark.parametrize(
    "content",
    [
        '[tool.howlplane.verification]\ntimeouts = "fast"\n',
        '[tool.howlplane.verification]\ntimeouts = ["ab"]\n',
        "[tool.howlplane.verification]\ntimeouts = [1]\n",
        '[tool.howlplane]\nverification = "x"\n',
        "tool = 1\n",
        b"\xff",
    ],
)
def test_unusable_pyproject_timeouts_do_not_crash_discovery(tmp_path: Path, content):
    ctx = _discover_beside_go_mod(tmp_path, "pyproject.toml", content)
    assert ctx.step_timeouts == {}
    assert ctx.metadata == {}


def test_manifest_cannot_forge_discovery_metadata(tmp_path: Path):
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "go.mod").write_text("module tests\n", encoding="utf-8")
    ctx = _discover_beside_go_mod(
        tmp_path,
        TOML,
        "[metadata]\nowner = 'me'\nmanifest_error = 'forged'\nmanifest_warnings = 'forged'\n"
        "invalid_step_timeouts = 'forged'\nnested_modules = 'forged'\n"
        "[verification.timeouts]\nlint = 0\n",
    )
    assert ctx.metadata["owner"] == "me"
    assert "manifest_error" not in ctx.metadata
    assert ctx.metadata["invalid_step_timeouts"] == {"lint": 0}
    assert ctx.metadata["nested_modules"] == [{"type": "go", "path": "tests"}]
    assert [w.split(":")[0] for w in ctx.metadata["manifest_warnings"]] == [
        "metadata.manifest_error",
        "metadata.manifest_warnings",
        "metadata.invalid_step_timeouts",
        "metadata.nested_modules",
    ]


def test_valid_yaml_manifest_with_aliased_lists(tmp_path: Path):
    """Appending a discovered type must not leak into a list YAML aliases."""
    ctx = _discover_beside_go_mod(
        tmp_path,
        YAML,
        "name: demo\nproject_types: &shared [custom]\nskills: *shared\n"
        "capabilities: ['git:read']\nmetadata: {owner: me}\ncommands: {test: runner}\n",
    )
    assert ctx.name == "demo"
    assert ctx.project_types == ["custom", "go"]
    assert ctx.skills == ["custom"]
    assert ctx.capabilities == ["git:read"]
    assert ctx.test_commands == [["runner"]]
    assert ctx.metadata == {"owner": "me"}
