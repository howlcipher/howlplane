#!/usr/bin/env python3
"""
atomic_io.py

Atomic filesystem persistence and fail-closed artifact loading for HowlPlane.
Guarantees that process interruption during a write never leaves a truncated
or corrupt file in place, and malformed state artifacts fail closed.
"""

import json
import os
from pathlib import Path
import tempfile
from typing import Any, Dict, Optional, Union
import yaml


def _initial_file_mode() -> int:
    if not hasattr(os, "umask"):
        return 0o644
    mask = os.umask(0o077)
    os.umask(mask)
    return 0o666 & ~mask


_DEFAULT_FILE_MODE = _initial_file_mode()


class CorruptArtifactError(ValueError):
    """Raised when a critical state artifact is empty, truncated, or unparseable."""
    pass


def atomic_write_text(
    file_path: Union[str, Path],
    content: str,
    encoding: str = "utf-8",
    sync: bool = True,
    *,
    create_only: bool = False,
    mode: Optional[int] = None,
) -> Path:
    """
    Atomically writes string content to target path using a tempfile and os.replace.
    Ensures parent directories exist and syncs to disk before replacement.
    """
    path = Path(file_path)
    target = path.parent.resolve() / path.name if create_only else path.resolve()
    target.parent.mkdir(parents=True, exist_ok=True)

    # Use same directory to ensure same filesystem for atomic rename (os.replace)
    fd, temp_name = tempfile.mkstemp(
        prefix=f".{target.name}.",
        suffix=".tmp",
        dir=target.parent,
    )
    temp_file = Path(temp_name)

    try:
        with os.fdopen(fd, "w", encoding=encoding) as f:
            f.write(content)
            f.flush()
            if hasattr(os, "fchmod"):
                os.fchmod(f.fileno(), _DEFAULT_FILE_MODE if mode is None else mode)
            if sync:
                os.fsync(f.fileno())
        if create_only:
            os.link(temp_file, target)
            temp_file.unlink()
        else:
            os.replace(temp_file, target)
        return target
    except BaseException:
        try:
            temp_file.unlink()
        except OSError:
            pass
        raise


def atomic_write_json(
    file_path: Union[str, Path],
    data: Any,
    indent: int = 2,
    sync: bool = True,
    *,
    create_only: bool = False,
    mode: Optional[int] = None,
) -> Path:
    """Serializes data to formatted JSON and writes atomically."""
    content = json.dumps(data, indent=indent)
    return atomic_write_text(
        file_path,
        content,
        sync=sync,
        create_only=create_only,
        mode=mode,
    )


def atomic_write_yaml(
    file_path: Union[str, Path],
    data: Any,
    sort_keys: bool = False,
    sync: bool = True,
) -> Path:
    """Serializes data to YAML and writes atomically."""
    content = yaml.dump(data, sort_keys=sort_keys)
    return atomic_write_text(file_path, content, sync=sync)


def safe_load_text(file_path: Union[str, Path], encoding: str = "utf-8") -> str:
    """Loads file content, raising FileNotFoundError or CorruptArtifactError if empty."""
    p = Path(file_path).resolve()
    if not p.is_file():
        raise FileNotFoundError(f"State file not found: {file_path}")
    content = p.read_text(encoding=encoding)
    if not content or not content.strip():
        raise CorruptArtifactError(f"Critical artifact at '{file_path}' is empty or truncated (0 bytes).")
    return content


def _safe_parse(file_path: Union[str, Path], parser_fn, format_name: str) -> Any:
    text = safe_load_text(file_path)
    try:
        parsed = parser_fn(text)
        if parsed is None or not isinstance(parsed, (dict, list)):
            raise CorruptArtifactError(f"{format_name} artifact at '{file_path}' is empty or not an object/list.")
        return parsed
    except CorruptArtifactError:
        raise
    except Exception as exc:
        raise CorruptArtifactError(f"{format_name} artifact at '{file_path}' is corrupted/truncated: {exc}") from exc


def safe_load_json(file_path: Union[str, Path]) -> Dict[str, Any]:
    """Safely loads and validates JSON artifact, failing closed on corruption."""
    return _safe_parse(file_path, json.loads, "JSON")


def safe_load_yaml(file_path: Union[str, Path]) -> Dict[str, Any]:
    """Safely loads and validates YAML artifact, failing closed on corruption."""
    return _safe_parse(file_path, yaml.safe_load, "YAML")


def private_state_path(override_env: str, name: str) -> Path:
    """`$<override_env>` if absolute, else `$XDG_STATE_HOME/howlplane/<name>` (default ~/.local/state)."""
    override = os.environ.get(override_env)
    if override and Path(override).is_absolute():
        return Path(override)
    base = os.environ.get("XDG_STATE_HOME")
    if not base or not Path(base).is_absolute():
        base = str(Path.home() / ".local" / "state")
    return Path(base) / "howlplane" / name


def load_schema_section(path: Path, schema: str, key: str) -> Dict[str, Any]:
    """The `key` mapping of a JSON document with this `schema`, or {} when absent, foreign, or unreadable."""
    try:
        document = safe_load_json(path) if path.exists() else {}
    except Exception:
        return {}
    if not isinstance(document, dict) or document.get("schema") != schema or not isinstance(document.get(key), dict):
        return {}
    return document[key]


def write_private_json(path: Path, data: Any) -> None:
    """Atomic JSON write readable only by the owner (directory 0700, file 0600)."""
    target_path = Path(path)
    target_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    parent = target_path.parent.resolve()
    target = parent / target_path.name
    if os.name == "posix":
        os.chmod(parent, 0o700)
    if target.is_symlink():
        raise OSError(f"Refusing to write private state through symlink: {target}")
    atomic_write_json(target, data, mode=0o600)
