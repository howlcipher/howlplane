"""
test_doctor.py

Unit tests for src/infrastructure/doctor.py diagnostics.
"""

import json
from pathlib import Path
import sys

import pytest

from howlplane.control_plane import resources
from howlplane.control_plane.evidence_ledger import EvidenceEntry, EvidenceLedger
from howlplane.control_plane.doctor import (
    _MANIFEST_CAPABILITIES,
    check_python_environment,
    check_dependencies,
    check_go_toolchain,
    check_git_status,
    check_git_hooks,
    check_slopslint,
    check_control_plane_ledger,
    check_operating_mode,
    check_project_manifest,
    run_diagnostics,
    main as doctor_main,
)
from howlplane.control_plane.verification import VALID_STEP_CATEGORIES

REPO_ROOT = Path(__file__).resolve().parents[1]
EXAMPLE_MANIFESTS = sorted((REPO_ROOT / "examples" / "manifests").glob("*.toml"))
VALIDATE_ACTION = "howlplane project validate .ai-project.toml"

HOWLPROOF_STYLE_MANIFEST = """
schema_version = 1
name = "howlproof"
project_type = ["howlframe", "python", "cli"]
skills = ["howlframe-app-development", "python"]
future_extension = { channel = "stable", flags = ["v2"] }

[context]
include = ["src/**/*.howl", "docs/**/*.md", "README.md"]
exclude = [".git/**", "dist/**", "logs/**"]

[commands]
build = ["bash", "scripts/build.sh"]
test = ["bash", "scripts/test.sh"]
lint = ["flake8", "src/"]

[security]
capabilities = [
    "filesystem:repository",
    "process:project_commands",
    "git:read",
    "network:none",
    "secrets:none",
]

[routing]
implementation = ["claude", "codex"]
review = ["gemini", "claude"]

[verification.timeouts]
build = 120
lint = 60.5
unit_test = 600
"""


def _write_and_check(tmp_path: Path, body):
    manifest = tmp_path / ".ai-project.toml"
    if isinstance(body, bytes):
        manifest.write_bytes(body)
    else:
        manifest.write_text(body, encoding="utf-8")
    return check_project_manifest(tmp_path)


def test_check_python_environment(monkeypatch):
    monkeypatch.setenv("VIRTUAL_ENV", "/fake/venv")
    check = check_python_environment()
    assert check.status == "ok"
    assert "fake/venv" in check.message

    monkeypatch.delenv("VIRTUAL_ENV", raising=False)
    check_no_venv = check_python_environment()
    assert check_no_venv.status == "ok"  # a missing virtualenv is only a note
    assert "optional" in check_no_venv.message


def test_check_dependencies():
    check = check_dependencies()
    assert check.status == "ok"


def test_check_go_toolchain():
    check = check_go_toolchain()
    assert check.status in ("ok", "warning")


def test_check_git_status(tmp_path):
    git_dir = tmp_path / ".git"
    git_dir.mkdir()
    check = check_git_status(tmp_path)
    assert check.status == "ok"

    non_git = tmp_path / "empty_dir"
    non_git.mkdir()
    check_bad = check_git_status(non_git)
    assert check_bad.status == "warning"


def test_check_git_status_accepts_worktree_git_file(tmp_path):
    (tmp_path / ".git").write_text("gitdir: /elsewhere/.git/worktrees/x\n")
    assert check_git_status(tmp_path).status == "ok"


def test_check_git_status_says_git_is_not_installed(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", str(tmp_path))
    check = check_git_status(tmp_path)
    assert check.status == "error" and "not installed" in check.message
    assert "git init" not in check.message + check.details["action"]


def test_slopslint_problems_carry_an_action(monkeypatch):
    monkeypatch.setattr("shutil.which", lambda name: None)
    assert check_slopslint().details["action"] == "bash scripts/install_slopslint.sh"


def test_state_dir_and_disk_checks(tmp_path, monkeypatch):
    from howlplane.control_plane import doctor
    monkeypatch.setattr(doctor, "_state_dir", lambda: tmp_path / "new" / "state")
    assert doctor.check_state_dir().status == "ok"  # nothing is created
    assert not (tmp_path / "new").exists()
    assert doctor.check_disk_space().status == "ok"
    monkeypatch.setattr(doctor.shutil, "disk_usage", lambda p: type("U", (), {"free": 10 * 1024 ** 2})())
    low = doctor.check_disk_space()
    assert low.status == "warning" and "1 GB" in low.message
    monkeypatch.setattr(doctor.os, "access", lambda *a: False)
    assert doctor.check_state_dir().status == "warning"


def _fake_loginctl(monkeypatch, doctor, stdout, returncode=0, have=True):
    monkeypatch.setattr(doctor.sys, "platform", "linux")
    monkeypatch.setattr(doctor.shutil, "which", lambda n: "/bin/loginctl" if have else None)
    monkeypatch.setattr(doctor.Path, "is_dir", lambda self: True)
    monkeypatch.setenv("USER", "bob")
    monkeypatch.setattr(doctor.subprocess, "run", lambda *a, **k: type(
        "R", (), {"stdout": stdout, "returncode": returncode})())


def test_linger_warns_with_fix_and_skips_when_unavailable(monkeypatch):
    from howlplane.control_plane import doctor
    _fake_loginctl(monkeypatch, doctor, "Linger=no\n")
    check = doctor.check_linger()
    assert check.status == "warning" and check.details["action"] == "loginctl enable-linger bob"
    _fake_loginctl(monkeypatch, doctor, "Linger=yes\n")
    assert doctor.check_linger().status == "ok"
    _fake_loginctl(monkeypatch, doctor, "", have=False)
    assert doctor.check_linger() is None
    _fake_loginctl(monkeypatch, doctor, "", returncode=1)
    assert doctor.check_linger() is None


def test_check_git_hooks(tmp_path):
    hooks_dir = tmp_path / ".git" / "hooks"
    hooks_dir.mkdir(parents=True)

    # Missing hooks
    check_missing = check_git_hooks(tmp_path)
    assert check_missing.status == "warning"
    assert "missing" in check_missing.message

    # Create dummy hooks
    pre_commit = hooks_dir / "pre-commit"
    pre_push = hooks_dir / "pre-push"
    pre_commit.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    pre_push.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    pre_commit.chmod(0o755)
    pre_push.chmod(0o755)

    check_ok = check_git_hooks(tmp_path)
    assert check_ok.status == "ok"


def test_check_slopslint():
    check = check_slopslint()
    assert check.status in ("ok", "warning")


def test_check_control_plane_ledger(tmp_path):
    check_empty = check_control_plane_ledger(tmp_path)
    assert check_empty.status == "ok"

    logs_dir = tmp_path / "logs" / "control_plane"
    logs_dir.mkdir(parents=True)
    ledger_file = logs_dir / "evidence_ledger.jsonl"
    ledger = EvidenceLedger(str(ledger_file))
    for task_id in ("T1", "T2"):
        ledger.append_entry(EvidenceEntry(task_id=task_id, agent_id="a", action="task_created"))

    check_valid = check_control_plane_ledger(tmp_path)
    assert check_valid.status == "ok"
    assert "2 schema-valid" in check_valid.message

    with open(ledger_file, "a", encoding="utf-8") as f:
        f.write("{not json\n")
    check_bad = check_control_plane_ledger(tmp_path)
    assert check_bad.status == "error"
    assert "line 3" in check_bad.message and "malformed" in check_bad.message


def test_check_control_plane_ledger_validates_history_that_only_exists_in_archives(tmp_path):
    ledger_file = tmp_path / "logs" / "control_plane" / "evidence_ledger.jsonl"
    ledger = EvidenceLedger(str(ledger_file))
    ledger.append_entry(EvidenceEntry(task_id="T1", agent_id="a", action="task_created"))
    with open(ledger_file, "a", encoding="utf-8") as f:
        f.write("{not json\n")
    archive = ledger.rotate()
    assert archive is not None and not ledger_file.exists()

    check = check_control_plane_ledger(tmp_path)

    assert check.status == "error"
    assert f"line 2 of {archive.name}" in check.message


def test_check_operating_mode():
    check_local = check_operating_mode({"operating_mode": "local_only"})
    assert check_local.status == "ok"
    assert "local_only" in check_local.message
    assert "100% Local Privacy" in check_local.message

    check_conn = check_operating_mode({"operating_mode": "connected"})
    assert check_conn.status == "ok"
    assert "connected" in check_conn.message

    check_invalid = check_operating_mode({"operating_mode": "invalid_mode"})
    assert check_invalid.status == "error"
    assert "Invalid operating mode" in check_invalid.message


def test_run_diagnostics():
    checks = run_diagnostics()
    assert len(checks) >= 9
    names = [c.name for c in checks]
    assert "AI Resource Configuration" in names
    assert names.index("Project Manifest") == names.index("Disk Space") + 1
    assert all(c.status in ("ok", "warning", "error") for c in checks)


def test_doctor_main():
    code = doctor_main()
    assert code in (0, 1)


def test_project_manifest_absent_is_optional_and_read_only(tmp_path):
    check = check_project_manifest(tmp_path)
    assert check.name == "Project Manifest"
    assert check.status == "ok"
    assert check.message == "No .ai-project.toml manifest found (optional)."
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(
    "body,expected_msg",
    [
        (
            'schema_version = 1\nname = "minimal-app"\n',
            "Valid .ai-project.toml manifest (project=minimal-app, schema_version=1).",
        ),
        (
            HOWLPROOF_STYLE_MANIFEST,
            "Valid .ai-project.toml manifest (project=howlproof, schema_version=1).",
        ),
    ],
    ids=["minimal", "howlproof_style_with_unknown_top_level"],
)
def test_project_manifest_valid_manifests(tmp_path, body, expected_msg):
    check = _write_and_check(tmp_path, body)
    assert check.status == "ok"
    assert check.message == expected_msg


@pytest.mark.parametrize("example_path", EXAMPLE_MANIFESTS, ids=lambda p: p.name)
def test_project_manifest_accepts_every_example_manifest(tmp_path, example_path):
    check = _write_and_check(tmp_path, example_path.read_bytes())
    assert check.status == "ok"
    assert "schema_version=1" in check.message


@pytest.mark.parametrize(
    "kind,expected_fragment",
    [
        ("malformed_toml", "Invalid TOML"),
        ("invalid_utf8", "Invalid TOML"),
        ("directory", "not a regular file"),
        ("symlink_valid", "symlink"),
        ("symlink_dangling", "symlink"),
        ("unreadable", "Could not read"),
    ],
)
def test_project_manifest_file_problems_warn_with_action(tmp_path, monkeypatch, kind, expected_fragment):
    target = tmp_path / ".ai-project.toml"
    if kind == "malformed_toml":
        target.write_text("schema_version = [\n", encoding="utf-8")
    elif kind == "invalid_utf8":
        target.write_bytes(b"\xff\xfe\x00")
    elif kind == "directory":
        target.mkdir()
    elif kind == "symlink_valid":
        real = tmp_path / "real.toml"
        real.write_text('schema_version = 1\nname = "linked"\n', encoding="utf-8")
        target.symlink_to(real)
        monkeypatch.setattr(Path, "read_bytes", lambda self: (_ for _ in ()).throw(AssertionError("opened symlink")))
    elif kind == "symlink_dangling":
        target.symlink_to(tmp_path / "missing.toml")
    elif kind == "unreadable":
        target.write_text('schema_version = 1\nname = "demo"\n', encoding="utf-8")
        monkeypatch.setattr(Path, "read_bytes", lambda self: (_ for _ in ()).throw(PermissionError("denied")))

    check = check_project_manifest(tmp_path)
    assert check.status == "warning"
    assert expected_fragment in check.message
    assert check.details and check.details["action"]


VIOLATION_CASES = [
    ("version_two", 'schema_version = 2\nname = "a"\n', "schema_version"),
    ("version_str", 'schema_version = "1"\nname = "a"\n', "schema_version"),
    ("version_bool", 'schema_version = true\nname = "a"\n', "schema_version"),
    ("version_float", 'schema_version = 1.0\nname = "a"\n', "schema_version"),
    ("missing_name", "schema_version = 1\n", "name"),
    ("empty_name", 'schema_version = 1\nname = ""\n', "name"),
    ("bad_skills_type", 'schema_version = 1\nname = "a"\nskills = "python"\n', "skills"),
    ("unknown_security_key", 'schema_version = 1\nname = "a"\n[security]\nallow_all = true\n', "security"),
    ("unknown_context_key", 'schema_version = 1\nname = "a"\n[context]\nignore = ["dist/**"]\n', "context"),
    ("unknown_verification_key", 'schema_version = 1\nname = "a"\n[verification]\nretries = 2\n', "verification"),
    ("string_command", 'schema_version = 1\nname = "a"\n[commands]\ntest = "pytest"\n', "commands"),
    ("empty_command", 'schema_version = 1\nname = "a"\n[commands]\ntest = []\n', "commands"),
    ("shell_metachar", 'schema_version = 1\nname = "a"\n[commands]\ntest = ["sh", "-c", "pytest && echo REDACT_MARKER"]\n', "commands"),
    ("escaping_context", 'schema_version = 1\nname = "a"\n[context]\nexclude = ["../../outside/**"]\n', "context.exclude"),
    ("absolute_context", 'schema_version = 1\nname = "a"\n[context]\ninclude = ["/etc/passwd"]\n', "context.include"),
    ("unknown_capability", 'schema_version = 1\nname = "a"\n[security]\ncapabilities = ["magic:allow"]\n', "magic:allow"),
    ("bad_routing", 'schema_version = 1\nname = "a"\n[routing]\nimplementation = "codex"\n', "routing"),
    ("bad_timeout_cat", 'schema_version = 1\nname = "a"\n[verification.timeouts]\nbogus = 10\n', "bogus"),
    ("bad_timeout_zero", 'schema_version = 1\nname = "a"\n[verification.timeouts]\nunit_test = 0\n', "unit_test"),
    ("bad_timeout_bool", 'schema_version = 1\nname = "a"\n[verification.timeouts]\nunit_test = true\n', "unit_test"),
]


@pytest.mark.parametrize("fallback", [False, True], ids=["with_schemas", "wheel_fallback"])
@pytest.mark.parametrize("case_id,body,expected_field", VIOLATION_CASES, ids=[c[0] for c in VIOLATION_CASES])
def test_project_manifest_violations(tmp_path, monkeypatch, fallback, case_id, body, expected_field):
    if fallback:
        empty_root = tmp_path / "empty_checkout"
        empty_root.mkdir()
        monkeypatch.setattr(resources, "CHECKOUT_ROOT", empty_root)
    repo = tmp_path / "repo"
    repo.mkdir()
    check = _write_and_check(repo, body)
    assert check.status == "warning"
    assert expected_field in check.message
    assert "REDACT_MARKER" not in check.message
    assert check.details == {"action": VALIDATE_ACTION}


def test_project_manifest_wheel_fallback_and_missing_jsonschema(tmp_path, monkeypatch):
    empty_root = tmp_path / "empty_checkout"
    empty_root.mkdir()
    monkeypatch.setattr(resources, "CHECKOUT_ROOT", empty_root)
    monkeypatch.setitem(sys.modules, "jsonschema", None)
    repo = tmp_path / "repo"
    repo.mkdir()
    ok_check = _write_and_check(repo, HOWLPROOF_STYLE_MANIFEST)
    assert ok_check.status == "ok" and "howlproof" in ok_check.message
    bad_check = _write_and_check(repo, 'schema_version = 1\nname = "a"\n[security]\ncapabilities = ["bogus:cap"]\n')
    assert bad_check.status == "warning" and "bogus:cap" in bad_check.message


def test_project_manifest_schema_layer_is_live_and_ignores_target_schemas(tmp_path, monkeypatch):
    strict_root = tmp_path / "strict_checkout"
    (strict_root / "schemas").mkdir(parents=True)
    strict_schema = json.loads((REPO_ROOT / "schemas" / "ai-project.schema.json").read_text(encoding="utf-8"))
    strict_schema["required"] = ["schema_version", "name", "owner"]
    (strict_root / "schemas" / "ai-project.schema.json").write_text(json.dumps(strict_schema), encoding="utf-8")
    (strict_root / "schemas" / "capability.schema.json").write_text(
        (REPO_ROOT / "schemas" / "capability.schema.json").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    monkeypatch.setattr(resources, "CHECKOUT_ROOT", strict_root)

    target_repo = tmp_path / "target_repo"
    (target_repo / "schemas").mkdir(parents=True)
    (target_repo / "schemas" / "ai-project.schema.json").write_text("{}", encoding="utf-8")
    (target_repo / "schemas" / "capability.schema.json").write_text("{}", encoding="utf-8")

    check = _write_and_check(target_repo, 'schema_version = 1\nname = "demo"\n')
    assert check.status == "warning"
    assert "owner" in check.message
    assert check.details == {"action": VALIDATE_ACTION}


def test_project_manifest_vocabularies_match_schemas():
    cap_schema = json.loads((REPO_ROOT / "schemas" / "capability.schema.json").read_text(encoding="utf-8"))
    proj_schema = json.loads((REPO_ROOT / "schemas" / "ai-project.schema.json").read_text(encoding="utf-8"))
    assert len(_MANIFEST_CAPABILITIES) == 25
    assert _MANIFEST_CAPABILITIES == set(cap_schema["enum"])
    schema_categories = set(
        proj_schema["properties"]["verification"]["properties"]["timeouts"]["propertyNames"]["enum"]
    )
    assert VALID_STEP_CATEGORIES == schema_categories
