"""Find and describe the other Howl components HowlPlane runs.

Every component is run as its own executable with an argument list. This module
is the one place HowlPlane locates them, in the order the Howl interop contract
documents (https://github.com/howlcipher/howl/blob/main/docs/INTEROP.md):

1. ``HOWL<NAME>_BIN`` (and any legacy variable a component still honours); an
   explicit override that is not executable is not silently replaced;
2. ``PATH`` (the caller's ``env["PATH"]`` when one is given);
3. the Howl-managed release under ``$XDG_DATA_HOME/howl/components/<name>/``;
4. ``~/.local/bin/<name>``.

``describe`` reads a component's ``interop --json`` descriptor
(``howl.interop/v1``), so callers can check a command or flag exists, and read
the producer's version, before relying on it.
"""

from __future__ import annotations

import json
import math
import os
import shutil
import stat
import subprocess  # nosec B404 - fixed argv lists, no shell
from pathlib import Path
from typing import Any, Dict, Iterable, Mapping, Optional, Tuple

INTEROP_SCHEMA = "howl.interop/v1"
RESULT_SCHEMA = "howl.result/v1"
MAX_CURRENT_BYTES = 256


def env_var(name: str) -> str:
    """The override variable for a component, e.g. ``HOWLCHANGEOPS_BIN``."""
    return name.upper().replace("-", "_") + "_BIN"


def _executable(path: Path) -> bool:
    if "\x00" in os.fspath(path):
        return False
    try:
        return path.is_file() and os.access(path, os.X_OK)
    except (OSError, ValueError):
        return False


def _plain_name(value: str) -> bool:
    return (
        isinstance(value, str)
        and bool(value)
        and value != "."
        and ".." not in value
        and not any(ch in value for ch in ("\x00", "/", "\\"))
    )


def _read_current_version(path: Path) -> Optional[str]:
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        fd = os.open(path, flags)
    except (OSError, ValueError):
        return None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_size > MAX_CURRENT_BYTES:
            return None
        chunks = bytearray()
        while len(chunks) <= MAX_CURRENT_BYTES:
            chunk = os.read(fd, MAX_CURRENT_BYTES + 1 - len(chunks))
            if not chunk:
                break
            chunks.extend(chunk)
        if len(chunks) > MAX_CURRENT_BYTES:
            return None
        return chunks.decode("utf-8").strip()
    except (OSError, UnicodeDecodeError):
        return None
    finally:
        os.close(fd)


def managed_release(name: str, env: Mapping[str, str]) -> Optional[Path]:
    """The executable of the Howl-managed release of ``name``, if one is installed."""
    if not _plain_name(name):
        return None
    home = env.get("HOME") or str(Path.home())
    data_home_raw = env.get("XDG_DATA_HOME")
    if "\x00" in home or (data_home_raw is not None and "\x00" in data_home_raw):
        return None
    data_home = Path(data_home_raw or Path(home) / ".local" / "share")
    component = data_home / "howl" / "components" / name
    current = component / "current"
    try:
        if current.is_dir():
            root = component.resolve()
            candidate = current / name
        else:
            version = _read_current_version(current)
            if not version or not _plain_name(version):
                return None
            root = (component / "releases").resolve()
            release = (root / version).resolve()
            if root not in release.parents:
                return None
            candidate = release / name
        if not candidate.resolve().is_relative_to(root):
            return None
    except (OSError, RuntimeError, ValueError):
        return None
    return candidate if _executable(candidate) else None


def resolve(
    name: str,
    *,
    env: Optional[Mapping[str, str]] = None,
    legacy_env: Iterable[str] = (),
    aliases: Iterable[str] = (),
) -> Optional[str]:
    """Return the path of ``name``'s executable, or None when it cannot be found."""
    env = os.environ if env is None else env
    for var in (env_var(name), *legacy_env):
        value = (env.get(var) or "").strip()
        if value:
            if "\x00" in value:
                return None
            try:
                path = Path(value).expanduser()
                return str(path.resolve()) if _executable(path) else None
            except (OSError, RuntimeError, ValueError):
                return None
    for candidate in (name, *aliases):
        if "\x00" in candidate:
            continue
        try:
            found = shutil.which(candidate, path=env.get("PATH"))
        except ValueError:
            found = None
        if found:
            return found
    managed = managed_release(name, env)
    if managed is not None:
        return str(managed)
    home = env.get("HOME") or str(Path.home())
    if "\x00" in home or "\x00" in name:
        return None
    local = Path(home) / ".local" / "bin" / name
    return str(local) if _executable(local) else None


def _loads_strict(text: str) -> Any:
    def reject(token: str) -> Any:
        raise ValueError(f"invalid JSON constant: {token}")

    def finite(token: str) -> float:
        num = float(token)
        if not math.isfinite(num):
            raise ValueError("non-finite JSON number")
        return num

    return json.loads(text, parse_constant=reject, parse_float=finite)


_DESCRIPTORS: Dict[Tuple[str, int], Optional[Dict[str, Any]]] = {}


def describe(executable: str, *, timeout: float = 15.0) -> Optional[Dict[str, Any]]:
    """The component's ``howl.interop/v1`` descriptor, or None for a release without one.

    Cached per executable path and modification time, so an update is noticed.
    """
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not (0 < timeout < math.inf):
        raise ValueError(f"timeout must be a positive finite number, got {timeout!r}")
    try:
        key = (executable, Path(executable).stat().st_mtime_ns)
    except (OSError, TypeError, ValueError):
        return None
    if key in _DESCRIPTORS:
        return _DESCRIPTORS[key]
    descriptor: Optional[Dict[str, Any]] = None
    try:
        completed = subprocess.run(  # nosec B603
            [executable, "interop", "--json"],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
            stdin=subprocess.DEVNULL,
        )
        if completed.returncode == 0:
            parsed = _loads_strict(completed.stdout)
            if isinstance(parsed, dict) and parsed.get("schema") == INTEROP_SCHEMA:
                descriptor = parsed
    except (OSError, subprocess.TimeoutExpired, ValueError, TypeError, RecursionError):
        descriptor = None
    _DESCRIPTORS[key] = descriptor
    return descriptor


def offers(descriptor: Optional[Mapping[str, Any]], path: Iterable[str], *flags: str) -> bool:
    """Whether the descriptor lists command ``path`` accepting every flag in ``flags``."""
    if not isinstance(descriptor, Mapping):
        return False
    commands = descriptor.get("commands")
    if not isinstance(commands, list) or not all(isinstance(c, Mapping) for c in commands):
        return False
    want = list(path)
    for command in commands:
        if command.get("path") == want:
            cmd_flags = command.get("flags", [])
            if not isinstance(cmd_flags, (list, tuple, set)):
                return False
            offered = {str(f).lstrip("-") for f in cmd_flags}
            return all(f.lstrip("-") in offered for f in flags)
    return False


def parse_result(stdout: str, component: str) -> Optional[Dict[str, Any]]:
    """The ``howl.result/v1`` envelope a command printed on stdout, or None."""
    if not isinstance(stdout, str):
        return None
    try:
        parsed = _loads_strict(stdout)
    except (ValueError, TypeError, RecursionError):
        return None
    if (
        isinstance(parsed, dict)
        and parsed.get("schema") == RESULT_SCHEMA
        and parsed.get("component") == component
        and isinstance(parsed.get("status"), str)
    ):
        return parsed
    return None
