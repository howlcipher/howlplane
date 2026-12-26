#!/usr/bin/env python3
"""
durable_store.py

Atomic, idempotent durable store for schema-versioned JSON objects.

This began life inside the reasoning package, whose own module docstring
called it "intentionally internal". It is now shared: the factory's work-item
and proposal stores need exactly the same guarantees, and copying them would
both duplicate the path-traversal defence and drift from it. The reasoning
package keeps importing it from its original home through a re-export shim, so
no existing caller changes.

The guarantees a subclass inherits:

  * writes are atomic (`atomic_io.atomic_write_json`), so a crash mid-save
    leaves the previous object intact rather than a truncated one
  * object ids cannot escape the store directory (`_SAFE_OBJECT_ID`)
  * an optional `dedup_field` makes `save` idempotent for a re-run while
    refusing a silent overwrite that would change the object's identity
  * reads refuse symlinks and non-regular files and enforce strict bounded
    JSON objects (`MAX_OBJECT_BYTES`), writes refuse pre-existing symlinks,
    and quarantine stays inside the store directory without clobbering
"""

import errno
import json
import logging
import math
import os
import re
import stat
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, TypeVar, Union

from howlplane.control_plane.atomic_io import CorruptArtifactError, atomic_write_json

T = TypeVar("T")

logger = logging.getLogger("howlplane.durable_store")

_SAFE_OBJECT_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
MAX_OBJECT_BYTES = 16 * 1024 * 1024


def _read_regular_bytes(path: Path, max_bytes: int) -> bytes:
    """Read up to `max_bytes` from a regular non-symlink file without blocking."""
    if path.is_symlink():
        raise OSError(errno.ELOOP, f"Refusing symlink artifact: {path}")
    flags = (
        os.O_RDONLY
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_NONBLOCK", 0)
    )
    fd = os.open(path, flags)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise OSError(errno.EINVAL, f"Refusing non-regular artifact: {path}")
        chunks: List[bytes] = []
        remaining = max_bytes + 1
        while remaining > 0:
            chunk = os.read(fd, min(65536, remaining))
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
        data = b"".join(chunks)
        if len(data) > max_bytes:
            raise OSError(
                errno.EFBIG,
                f"Artifact '{path}' exceeds {max_bytes} byte limit.",
            )
        return data
    finally:
        os.close(fd)


def _reject_constant(token: str) -> Any:
    raise ValueError(f"Non-standard JSON constant {token!r} is not allowed.")


def _parse_finite_float(token: str) -> float:
    value = float(token)
    if not math.isfinite(value):
        raise ValueError(f"Non-finite JSON float {token!r} is not allowed.")
    return value


def _load_regular_json(path: Path, max_bytes: int = MAX_OBJECT_BYTES) -> Dict[str, Any]:
    """Load a bounded strict JSON object from a regular non-symlink file."""
    raw = _read_regular_bytes(path, max_bytes)
    try:
        text = raw.decode("utf-8")
        parsed = json.loads(
            text,
            parse_constant=_reject_constant,
            parse_float=_parse_finite_float,
        )
    except (ValueError, RecursionError) as exc:
        raise CorruptArtifactError(
            f"JSON artifact at '{path}' is invalid or unsupported: {exc}"
        ) from exc
    if not isinstance(parsed, dict):
        raise CorruptArtifactError(
            f"JSON artifact at '{path}' must decode to a JSON object."
        )
    return parsed


class ArtifactIdentityError(ValueError):
    """Raised when an artifact identifier could escape its durable store."""


class DurableObjectStore:
    """Atomic, idempotent durable store for schema-versioned JSON objects."""

    _filename_suffix: str = ".json"

    def __init__(
        self,
        base_dir: Union[str, Path],
        factory: Callable[[Dict[str, Any]], T],
        dedup_field: Optional[str] = None,
        id_attr: Optional[str] = None,
        *,
        read_only: bool = False,
    ):
        """
        `id_attr` names the attribute holding an object's own identifier. When
        set, `save_object` can derive the id from the object itself, which is
        what lets a subclass be a declaration rather than a reimplementation.
        """
        self.base_dir = Path(base_dir).resolve()
        self.read_only = read_only
        if not read_only:
            self.base_dir.mkdir(parents=True, exist_ok=True)
        self._factory = factory
        self._dedup_field = dedup_field
        self._id_attr = id_attr

    def _require_writable(self) -> None:
        if self.read_only:
            raise PermissionError("Writes are disabled for this read-only store.")

    def _path(self, obj_id: str) -> Path:
        if not isinstance(obj_id, str) or not _SAFE_OBJECT_ID.fullmatch(obj_id):
            raise ArtifactIdentityError(
                "Artifact IDs must be 1-128 safe filename characters."
            )
        return self.base_dir / f"{obj_id}{self._filename_suffix}"

    def save(self, obj_id: str, data: Dict[str, Any], *, create_only: bool = False) -> Path:
        self._require_writable()
        target = self._path(obj_id)
        if target.is_symlink():
            raise OSError(errno.ELOOP, f"Refusing to write through symlink: {target}")
        if not create_only and self._dedup_field:
            try:
                existing = _load_regular_json(target)
            except (FileNotFoundError, ValueError):
                pass
            else:
                if existing.get(self._dedup_field) == data.get(self._dedup_field):
                    return target
                raise FileExistsError(
                    f"Artifact '{obj_id}' already exists with different {self._dedup_field}."
                )
        atomic_write_json(target, data, create_only=create_only)
        return target

    def save_object(self, obj: Any, *, create_only: bool = False) -> Path:
        """Persist an object that carries its own id in `id_attr`.

        Deliberately binds `DurableObjectStore.save` rather than `self.save`.
        Subclasses predating this method expose a single-argument
        `save(object)` convenience that shadows the two-argument base, so
        dispatching through `self` would call the wrapper that called us.
        """
        self._require_writable()
        if not self._id_attr:
            raise ArtifactIdentityError(
                "save_object requires the store to declare id_attr."
            )
        return DurableObjectStore.save(
            self, getattr(obj, self._id_attr), obj.to_dict(), create_only=create_only
        )

    def load(self, obj_id: str) -> T:
        target = self._path(obj_id)
        return self._factory(_load_regular_json(target))

    def exists(self, obj_id: str) -> bool:
        target = self._path(obj_id)
        return not target.is_symlink() and target.is_file()

    def quarantine(self, path: Path) -> Optional[Path]:
        """Rename an unreadable file to `<name>.corrupt-<utc ts>`; never deletes."""
        self._require_writable()
        path = Path(path)
        if not path.name or ".." in path.parts or path.parent.resolve() != self.base_dir:
            raise ArtifactIdentityError(
                f"Refusing to quarantine path outside store directory: {path}"
            )
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        base_name = f"{path.name}.corrupt-{stamp}"
        target = self.base_dir / base_name
        counter = 1
        while os.path.lexists(target):
            target = self.base_dir / f"{base_name}-{counter}"
            counter += 1
        try:
            path.rename(target)
        except OSError:
            logger.warning("could not quarantine unreadable file %s", path, exc_info=True)
            return None
        return target

    def list_all(
        self, on_corrupt: Optional[Callable[[Path, Optional[Path], Exception], None]] = None
    ) -> List[T]:
        """All readable objects. An unreadable file is quarantined and skipped.

        One corrupt file must not take down callers such as the 24/7 supervisor
        loop. `on_corrupt(path, quarantined_path, error)` is called per skipped
        file; a warning is always logged.
        """
        objects: List[T] = []
        for p in sorted(self.base_dir.glob(f"*{self._filename_suffix}")):
            try:
                objects.append(self._factory(_load_regular_json(p)))
            except Exception as exc:
                moved = None if self.read_only else self.quarantine(p)
                logger.warning(
                    "skipping unreadable store file %s (%s): %s",
                    p, "preserved unchanged" if self.read_only else f"quarantined as {moved}", exc,
                )
                if on_corrupt is not None:
                    try:
                        on_corrupt(p, moved, exc)
                    except Exception:
                        logger.debug("on_corrupt callback failed", exc_info=True)
        return objects

    def find_by_field(self, name: str, value: Any) -> Optional[T]:
        """First stored object whose `name` attribute equals `value`.

        Linear by design. These stores hold work items and observations, not
        events, and an index over them would be a second source of truth for
        something a directory listing already answers correctly.
        """
        for obj in self.list_all():
            if getattr(obj, name, None) == value:
                return obj
        return None
