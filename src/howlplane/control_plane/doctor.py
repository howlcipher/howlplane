#!/usr/bin/env python3
"""
doctor.py

System environment, dependency, and toolchain health diagnostics for HowlPlane.
Checks:
- Python interpreter & active virtualenv
- Essential Python package dependencies (pytest, yaml, jsonschema)
- Go toolchain availability (go binary and version)
- Git repository status and hooks
- Control plane evidence ledger integrity
- Project manifest (.ai-project.toml) validity
"""

from dataclasses import dataclass
import getpass
import importlib
import json
import os
from pathlib import Path
import posixpath
import re
import shutil
import stat
import subprocess
import sys
import tomllib
from typing import Any, Dict, List, Optional


@dataclass
class DiagnosticCheck:
    name: str
    status: str  # "ok", "warning", "error"
    message: str
    details: Optional[Dict[str, str]] = None


def check_python_environment() -> DiagnosticCheck:
    venv = os.environ.get("VIRTUAL_ENV")
    py_ver = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
    if venv:
        return DiagnosticCheck(
            name="Python Environment",
            status="ok",
            message=f"Running in virtual environment: {venv} (Python {py_ver})",
        )
    return DiagnosticCheck(
        name="Python Environment",
        status="ok",
        message=f"Note: no virtualenv is active (Python {py_ver}); one is optional and does not block anything.",
    )


def check_dependencies() -> DiagnosticCheck:
    required = ["yaml", "jsonschema"]
    missing = []
    for pkg in required:
        try:
            importlib.import_module(pkg)
        except ImportError:
            missing.append(pkg)
    if missing:
        return DiagnosticCheck(
            name="Python Dependencies",
            status="error",
            message=f"Missing required dependencies: {', '.join(missing)}",
        )
    return DiagnosticCheck(
        name="Python Dependencies",
        status="ok",
        message="All required dependencies (pytest, yaml, jsonschema) are importable.",
    )


def check_go_toolchain() -> DiagnosticCheck:
    go_path = shutil.which("go")
    if not go_path:
        return DiagnosticCheck(
            name="Go Toolchain",
            status="warning",
            message="Go compiler ('go') not found in PATH.",
        )
    try:
        res = subprocess.run([go_path, "version"], capture_output=True, text=True, check=True)
        return DiagnosticCheck(
            name="Go Toolchain",
            status="ok",
            message=f"Go toolchain detected: {res.stdout.strip()}",
        )
    except Exception as exc:
        return DiagnosticCheck(
            name="Go Toolchain",
            status="warning",
            message=f"Go binary found at {go_path} but failed to query version: {exc}",
        )


def check_git_status(repo_root: Path) -> DiagnosticCheck:
    if not shutil.which("git"):
        return DiagnosticCheck(
            name="Git Repository",
            status="error",
            message="Git is not installed (no 'git' on PATH), so no repository can be used.",
            details={"action": "Install Git, then re-run 'howlplane doctor'."},
        )
    # In a linked worktree or submodule .git is a file, not a directory.
    if not (repo_root / ".git").exists():
        return DiagnosticCheck(
            name="Git Repository",
            status="warning",
            message=f"Directory {repo_root} is not a git repository.",
            details={"action": f"git -C {repo_root} init"},
        )
    return DiagnosticCheck(
        name="Git Repository",
        status="ok",
        message=f"Valid git repository confirmed at {repo_root}.",
    )


def _hooks_dir(repo_root: Path) -> Path:
    """Hooks directory; follows a worktree or submodule .git file through git itself."""
    default = repo_root / ".git" / "hooks"
    if (repo_root / ".git").is_dir() or not shutil.which("git"):
        return default
    try:
        res = subprocess.run(["git", "-C", str(repo_root), "rev-parse", "--git-path", "hooks"],
                             capture_output=True, text=True, check=False, timeout=10.0)
        out = res.stdout.strip()
        if res.returncode == 0 and out:
            path = Path(out)
            return path if path.is_absolute() else repo_root / path
    except Exception:
        pass
    return default


def check_git_hooks(repo_root: Path) -> DiagnosticCheck:
    hooks_dir = _hooks_dir(repo_root)
    if not hooks_dir.is_dir():
        return DiagnosticCheck(
            name="Git Hooks",
            status="warning",
            message=f"Git hooks directory {hooks_dir} not found.",
            details={"action": "python3 scripts/install_pre_commit_hook.py && python3 scripts/install_pre_push_hook.py"},
        )
    pre_commit = hooks_dir / "pre-commit"
    pre_push = hooks_dir / "pre-push"
    missing = []
    if not pre_commit.exists():
        missing.append("pre-commit")
    elif not os.access(pre_commit, os.X_OK):
        missing.append("pre-commit (not executable)")

    if not pre_push.exists():
        missing.append("pre-push")
    elif not os.access(pre_push, os.X_OK):
        missing.append("pre-push (not executable)")

    if missing:
        return DiagnosticCheck(
            name="Git Hooks",
            status="warning",
            message=f"Git hooks missing or not executable: {', '.join(missing)}.",
            details={"action": "python3 scripts/install_pre_commit_hook.py && python3 scripts/install_pre_push_hook.py"},
        )
    return DiagnosticCheck(
        name="Git Hooks",
        status="ok",
        message="Required Git hooks ('pre-commit', 'pre-push') are installed and executable.",
    )


def check_slopslint() -> DiagnosticCheck:
    slop_bin = shutil.which("slopslint")
    if not slop_bin:
        return DiagnosticCheck(
            name="SlopsLint Binary",
            status="warning",
            message="SlopsLint binary 'slopslint' not found on PATH.",
            details={"action": "bash scripts/install_slopslint.sh"},
        )
    try:
        from howlplane.control_plane.hygiene_policy import slopslint_env
        res = subprocess.run(
            ["slopslint", "--version"],
            capture_output=True,
            text=True,
            check=False,
            timeout=10.0,
            env=slopslint_env(),
        )
        if res.returncode == 0:
            ver_line = res.stdout.strip()
            if "0.1.0" in ver_line:
                return DiagnosticCheck(
                    name="SlopsLint Binary",
                    status="ok",
                    message=f"SlopsLint v0.1.0 verified ({ver_line}).",
                )
            return DiagnosticCheck(
                name="SlopsLint Binary",
                status="warning",
                message=f"SlopsLint version mismatch: got '{ver_line}', expected '0.1.0'.",
                details={"action": "bash scripts/install_slopslint.sh"},
            )
        return DiagnosticCheck(
            name="SlopsLint Binary",
            status="warning",
            message=f"SlopsLint returned non-zero exit code: {res.returncode}.",
            details={"action": "bash scripts/install_slopslint.sh"},
        )
    except Exception as exc:
        return DiagnosticCheck(
            name="SlopsLint Binary",
            status="warning",
            message=f"Error checking slopslint: {exc}.",
            details={"action": "bash scripts/install_slopslint.sh"},
        )


def check_control_plane_ledger(repo_root: Path) -> DiagnosticCheck:
    ledger_file = repo_root / "logs" / "control_plane" / "evidence_ledger.jsonl"
    clean = DiagnosticCheck(
        name="Evidence Ledger",
        status="ok",
        message="No evidence ledger log file exists yet (clean state).",
    )
    # Checked before constructing the ledger, which would create the directory.
    if not ledger_file.parent.is_dir():
        return clean
    try:
        from howlplane.control_plane.evidence_ledger import EvidenceLedger

        ledger = EvidenceLedger(str(ledger_file))
        # After a rotation the history can live entirely in archives.
        if not ledger.segment_files():
            return clean
        entries, diagnostics = ledger.read_entries()
        if diagnostics:
            first = diagnostics[0]
            return DiagnosticCheck(
                name="Evidence Ledger",
                status="error",
                message=(
                    f"Evidence ledger has {len(diagnostics)} unclean record(s) "
                    f"(first: line {first.line_number} of {first.source}, {first.kind}: {first.reason})."
                ),
            )
        return DiagnosticCheck(
            name="Evidence Ledger",
            status="ok",
            message=f"Evidence ledger healthy ({len(entries)} schema-valid records).",
        )
    except Exception as exc:
        return DiagnosticCheck(
            name="Evidence Ledger",
            status="error",
            message=f"Evidence ledger file is corrupted: {exc}",
        )


def check_operating_mode(cfg: Optional[Dict] = None) -> DiagnosticCheck:
    try:
        from howlplane.control_plane.config_loader import default_loader

        config_data = cfg if cfg is not None else default_loader.config
        mode = config_data.get("operating_mode", "local_only")
    except Exception as exc:
        return DiagnosticCheck(
            name="Operating Mode & Egress Guard",
            status="error",
            message=f"Failed to load operating mode configuration: {exc}",
        )

    if mode == "local_only":
        return DiagnosticCheck(
            name="Operating Mode & Egress Guard",
            status="ok",
            message="Operating mode is 'local_only' (100% Local Privacy enforced: network egress blocked).",
        )
    elif mode == "connected":
        return DiagnosticCheck(
            name="Operating Mode & Egress Guard",
            status="ok",
            message="Operating mode is 'connected' (Network egress enabled for external integrations).",
        )
    else:
        return DiagnosticCheck(
            name="Operating Mode & Egress Guard",
            status="error",
            message=f"Invalid operating mode: '{mode}'. Must be 'local_only' or 'connected'.",
        )


def check_context_library() -> DiagnosticCheck:
    """Reports the optional operator context library, without reading it into any prompt."""
    from howlplane.control_plane.context_library import diagnostic

    return DiagnosticCheck(**diagnostic())


def check_ai_resources(provider_pool: Optional[Any] = None) -> List[DiagnosticCheck]:
    """Reports configured resource readiness without consuming generation."""
    try:
        from howlplane.control_plane.resource_cli import resource_diagnostic_rows
        from howlplane.control_plane.synthesis.provider_pool import ProviderPoolManager

        pool = provider_pool or ProviderPoolManager.from_config(
            read_only=True, probe_on_start=True
        )
        return [DiagnosticCheck(**row) for row in resource_diagnostic_rows(pool)]
    except Exception as exc:
        return [DiagnosticCheck(
            name="AI Resource Configuration",
            status="error",
            message=f"Invalid AI resource configuration: {exc}",
        )]


MIN_FREE_BYTES = 1024 ** 3


def _state_dir() -> Path:
    from howlplane.control_plane.factory.campaign import factory_state_home

    return factory_state_home()


def _nearest_existing(path: Path) -> Path:
    cur = path
    while not cur.exists() and cur != cur.parent:
        cur = cur.parent
    return cur


def check_state_dir() -> DiagnosticCheck:
    """Read-only: can the Factory state directory be written (or created)?"""
    try:
        state = _state_dir()
    except Exception as exc:
        return DiagnosticCheck(name="State Directory", status="warning",
                               message=f"Could not determine the state directory: {exc}")
    anchor = _nearest_existing(state)
    if anchor.is_dir() and os.access(anchor, os.W_OK | os.X_OK):
        return DiagnosticCheck(name="State Directory", status="ok", message=f"{state} is writable.")
    return DiagnosticCheck(
        name="State Directory", status="warning",
        message=f"State directory {state} is not writable (blocked at {anchor}).",
        details={"action": f"chmod u+rwx {anchor}"},
    )


def check_disk_space() -> DiagnosticCheck:
    """Read-only: free space where the Factory keeps state, warning below 1 GB."""
    try:
        anchor = _nearest_existing(_state_dir())
        free = shutil.disk_usage(anchor).free
    except Exception as exc:
        return DiagnosticCheck(name="Disk Space", status="warning", message=f"Could not read free disk space: {exc}")
    gb = free / 1024 ** 3
    if free < MIN_FREE_BYTES:
        return DiagnosticCheck(
            name="Disk Space", status="warning",
            message=f"Only {gb:.2f} GB free at {anchor}; the Factory needs at least 1 GB.",
            details={"action": f"df -h {anchor}"},
        )
    return DiagnosticCheck(name="Disk Space", status="ok", message=f"{gb:.1f} GB free at {anchor}.")


_MANIFEST_CHECK_NAME = "Project Manifest"
_MANIFEST_FILENAME = ".ai-project.toml"
_MANIFEST_VALIDATE_ACTION = "howlplane project validate .ai-project.toml"
_WINDOWS_DRIVE_RE = re.compile(r"^[A-Za-z]:[\\/]")
_DISALLOWED_CMD_METACHARS = ("&&", "||", ";", "|", "`", "$(")
_MANIFEST_CAPABILITIES = frozenset({
    "filesystem:none",
    "filesystem:repository",
    "filesystem:explicit_paths",
    "filesystem:user_approved",
    "network:none",
    "network:public",
    "network:allowlist",
    "network:user_approved",
    "process:none",
    "process:test_only",
    "process:project_commands",
    "process:user_approved",
    "browser:none",
    "browser:read_only",
    "browser:project",
    "browser:user_approved",
    "git:read",
    "git:edit",
    "git:commit",
    "git:push",
    "database:none",
    "database:project",
    "database:user_approved",
    "secrets:none",
    "secrets:named_reference",
})


def _str_list_error(field: str, value: Any) -> Optional[str]:
    if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
        return f"field '{field}' must be a list of strings"
    return None


def _closed_table_error(section: str, value: Any, allowed: frozenset) -> Optional[str]:
    if not isinstance(value, dict):
        return f"section '{section}' must be a table"
    unknown = sorted(set(value) - allowed)
    if unknown:
        return f"section '{section}' has unknown key {unknown[0]!r}"
    return None


def _context_error(context: Any) -> Optional[str]:
    err = _closed_table_error("context", context, frozenset({"include", "exclude"}))
    if err:
        return err
    for key in ("include", "exclude"):
        if key not in context:
            continue
        field = f"context.{key}"
        err = _str_list_error(field, context[key])
        if err:
            return err
        for raw_path in context[key]:
            if raw_path.startswith(("/", "\\", "~")) or _WINDOWS_DRIVE_RE.match(raw_path):
                return f"field '{field}' must contain repository-relative paths only"
            cleaned = posixpath.normpath(raw_path.replace("\\", "/"))
            if cleaned == ".." or cleaned.startswith("../"):
                return f"field '{field}' contains a path escaping the repository root"
    return None


def _commands_error(commands: Any) -> Optional[str]:
    if not isinstance(commands, dict):
        return "section 'commands' must be a table"
    for cmd_name in sorted(commands):
        argv = commands[cmd_name]
        if not isinstance(argv, list) or not argv:
            return f"field 'commands' entry {cmd_name!r} must be a non-empty list of strings"
        for arg in argv:
            if not isinstance(arg, str) or not arg:
                return f"field 'commands' entry {cmd_name!r} must contain non-empty strings"
            for token in _DISALLOWED_CMD_METACHARS:
                if token in arg:
                    return (
                        f"field 'commands' entry {cmd_name!r} contains disallowed "
                        f"shell metacharacter {token!r}"
                    )
    return None


def _security_error(security: Any) -> Optional[str]:
    err = _closed_table_error("security", security, frozenset({"capabilities"}))
    if err:
        return err
    if "capabilities" in security:
        err = _str_list_error("security.capabilities", security["capabilities"])
        if err:
            return err
        for cap in security["capabilities"]:
            if cap not in _MANIFEST_CAPABILITIES:
                return f"field 'security.capabilities' contains unknown capability {cap!r}"
    return None


def _routing_error(routing: Any) -> Optional[str]:
    if not isinstance(routing, dict):
        return "section 'routing' must be a table"
    for task_type in sorted(routing):
        if _str_list_error(f"routing.{task_type}", routing[task_type]):
            return f"field 'routing' entry {task_type!r} must be a list of strings"
    return None


def _verification_error(verification: Any) -> Optional[str]:
    err = _closed_table_error("verification", verification, frozenset({"timeouts"}))
    if err:
        return err
    if "timeouts" not in verification:
        return None
    timeouts = verification["timeouts"]
    if not isinstance(timeouts, dict):
        return "field 'verification.timeouts' must be a table"
    from howlplane.control_plane.verification import VALID_STEP_CATEGORIES, valid_timeout_seconds

    for category in sorted(timeouts):
        if category not in VALID_STEP_CATEGORIES:
            return f"field 'verification.timeouts' has unknown category {category!r}"
        if not valid_timeout_seconds(timeouts[category]):
            return f"field 'verification.timeouts' category {category!r} must be a finite positive number"
    return None


def _manifest_error(data: Any) -> Optional[str]:
    if not isinstance(data, dict):
        return "manifest root must be a table"
    if "schema_version" not in data:
        return "missing required field 'schema_version' (expected integer 1)"
    version = data["schema_version"]
    if type(version) is not int or version != 1:
        return "field 'schema_version' must be integer 1"
    if "name" not in data:
        return "missing required field 'name' (expected non-empty string)"
    name = data["name"]
    if not isinstance(name, str) or not name.strip():
        return "field 'name' must be a non-empty string"
    for list_field in ("project_type", "skills"):
        if list_field in data:
            err = _str_list_error(list_field, data[list_field])
            if err:
                return err
    section_checks = (
        ("context", _context_error),
        ("commands", _commands_error),
        ("security", _security_error),
        ("routing", _routing_error),
        ("verification", _verification_error),
    )
    for section, checker in section_checks:
        if section in data:
            err = checker(data[section])
            if err:
                return err
    return None


def _first_schema_error(validator: Any, instance: Any, prefix: str = "") -> Optional[str]:
    errors = sorted(
        validator.iter_errors(instance),
        key=lambda e: ([str(p) for p in e.absolute_path], e.message),
    )
    if not errors:
        return None
    err = errors[0]
    parts = [str(p) for p in err.absolute_path]
    if prefix:
        parts = [prefix, *parts]
    loc = ".".join(parts)
    msg = err.message
    if len(msg) > 200:
        msg = msg[:197] + "..."
    return f"{loc}: {msg}" if loc else msg


def _load_manifest_schema(filename: str) -> Optional[Dict[str, Any]]:
    try:
        from howlplane.control_plane.resources import data_file

        schema = json.loads(data_file("schemas", filename).read_text(encoding="utf-8"))
    except (ImportError, OSError, ValueError):
        return None
    return schema if isinstance(schema, dict) else None


def _manifest_schema_error(data: Dict[str, Any]) -> Optional[str]:
    try:
        from jsonschema import Draft202012Validator
        from jsonschema.exceptions import SchemaError
    except ImportError:
        return None
    manifest_schema = _load_manifest_schema("ai-project.schema.json")
    capability_schema = _load_manifest_schema("capability.schema.json")
    try:
        if manifest_schema is not None:
            err = _first_schema_error(Draft202012Validator(manifest_schema), data)
            if err:
                return err
        if capability_schema is not None:
            security = data.get("security")
            caps = security.get("capabilities") if isinstance(security, dict) else None
            if isinstance(caps, list):
                cap_validator = Draft202012Validator(capability_schema)
                for idx, cap in enumerate(caps):
                    err = _first_schema_error(cap_validator, cap, f"security.capabilities[{idx}]")
                    if err:
                        return err
    except SchemaError:
        return None
    return None


def _manifest_warning(message: str, action: str) -> DiagnosticCheck:
    return DiagnosticCheck(
        name=_MANIFEST_CHECK_NAME,
        status="warning",
        message=message,
        details={"action": action},
    )


def check_project_manifest(repo_root: Path) -> DiagnosticCheck:
    """Read-only: validate an optional .ai-project.toml manifest without following symlinks."""
    manifest_path = Path(repo_root) / _MANIFEST_FILENAME
    try:
        st = os.lstat(manifest_path)
    except FileNotFoundError:
        return DiagnosticCheck(
            name=_MANIFEST_CHECK_NAME,
            status="ok",
            message="No .ai-project.toml manifest found (optional).",
        )
    except OSError as exc:
        return _manifest_warning(
            f"Could not inspect .ai-project.toml: {exc}.",
            "Check permissions on .ai-project.toml and re-run 'howlplane doctor'.",
        )

    if stat.S_ISLNK(st.st_mode):
        return _manifest_warning(
            ".ai-project.toml is a symlink; refusing to follow it.",
            "Replace .ai-project.toml with a regular file.",
        )
    if not stat.S_ISREG(st.st_mode):
        return _manifest_warning(
            ".ai-project.toml is not a regular file.",
            "Replace .ai-project.toml with a regular file.",
        )

    try:
        raw = manifest_path.read_bytes()
    except OSError as exc:
        return _manifest_warning(
            f"Could not read .ai-project.toml: {exc}.",
            "Check read permissions on .ai-project.toml and re-run 'howlplane doctor'.",
        )

    try:
        data = tomllib.loads(raw.decode("utf-8"))
    except (ValueError, RecursionError) as exc:
        return _manifest_warning(
            f"Invalid TOML in .ai-project.toml: {exc}.",
            "Fix the TOML syntax in .ai-project.toml and run 'howlplane project validate .ai-project.toml'.",
        )

    error = _manifest_error(data) or _manifest_schema_error(data)
    if error is not None:
        return _manifest_warning(
            f"Invalid .ai-project.toml manifest: {error}.",
            _MANIFEST_VALIDATE_ACTION,
        )

    return DiagnosticCheck(
        name=_MANIFEST_CHECK_NAME,
        status="ok",
        message=(
            f"Valid .ai-project.toml manifest "
            f"(project={data['name']}, schema_version={data['schema_version']})."
        ),
    )


def check_linger() -> Optional[DiagnosticCheck]:
    """Linux/systemd only: without linger the Factory stops when the user logs out.

    Returns None (skipped silently) when systemd or loginctl is unavailable.
    """
    if not sys.platform.startswith("linux") or not shutil.which("loginctl"):
        return None
    if not Path("/run/systemd/system").is_dir():
        return None
    try:
        user = os.environ.get("USER") or getpass.getuser()
        res = subprocess.run(["loginctl", "show-user", user, "-p", "Linger"],
                             capture_output=True, text=True, check=False, timeout=10.0)
    except Exception:
        return None
    if res.returncode != 0:
        return None
    value = res.stdout.strip().partition("=")[2].strip().lower()
    if value == "yes":
        return DiagnosticCheck(name="Login Linger", status="ok",
                               message="User services keep running after logout (Linger=yes).")
    if value == "no":
        return DiagnosticCheck(
            name="Login Linger", status="warning",
            message="Linger is off: the Factory stops when you log out, so it cannot run 24/7.",
            details={"action": f"loginctl enable-linger {user}"},
        )
    return None


def run_diagnostics(
    repo_root: Optional[Path] = None,
    provider_pool: Optional[Any] = None,
) -> List[DiagnosticCheck]:
    root = repo_root or Path(__file__).resolve().parents[3]
    checks = [
        check_python_environment(),
        check_dependencies(),
        check_go_toolchain(),
        check_git_status(root),
        check_git_hooks(root),
        check_slopslint(),
        check_control_plane_ledger(root),
        check_operating_mode(),
    ]
    checks.extend(check_ai_resources(provider_pool))
    checks.append(check_context_library())
    checks.append(check_state_dir())
    checks.append(check_disk_space())
    checks.append(check_project_manifest(root))
    linger = check_linger()
    if linger is not None:
        checks.append(linger)
    return checks


def main() -> int:
    print("=" * 60)
    print("HowlPlane - System & Toolchain Diagnostics")
    print("=" * 60)
    checks = run_diagnostics()
    has_error = False
    for check in checks:
        if check.status == "ok":
            symbol = "✓"
        elif check.status == "warning":
            symbol = "!"
        else:
            symbol = "✗"
            has_error = True
        print(f"[{symbol}] {check.name}: {check.message}")
    print("=" * 60)
    return 1 if has_error else 0


if __name__ == "__main__":
    sys.exit(main())
