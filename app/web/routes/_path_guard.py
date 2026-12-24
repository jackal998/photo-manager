"""Shared path-traversal guard for file-mutating routes.

Extracted from image.py so every route that touches the filesystem
can call the same validation function rather than duplicating the
logic. A path-traversal hole in any of these routes means arbitrary
file deletion, so the guard lives in one place.

The membership test (is a path under an allowed root?) is delegated to
``core.app_service.path_safety`` so that the service layer
can reuse the same symlink-resolution logic without importing FastAPI.

Known exemption: ``fs.py`` (GET /api/fs/browse) intentionally does not use
this guard — the picker must browse the whole machine to select new roots.
See the decision record in fs.py's module docstring before adding routes
that skip the guard.
"""

from __future__ import annotations

import functools
import os
from pathlib import Path
import time

from fastapi import HTTPException

from core.app_service.path_safety import is_under_roots, place_by_name


# A drive letter can be given to another place while the app runs.
_ROOT_SECONDS = 600


@functools.lru_cache(maxsize=4096)
def _resolved_root(root: str, _period: int) -> Path:
    """Where ``root`` really is. Only names the file: what is allowed is decided before."""
    return Path(root).resolve()


def validate_under_roots(
    path: str, allowed_roots: list[Path]
) -> Path:
    """Resolve ``path`` and verify it falls under at least one allowed root.

    Status codes — do NOT collapse:
    - 400: empty, whitespace-only, or malformed path string (e.g. null bytes
           that make Path() raise ValueError/OSError).
    - 403: the resolved path escapes every allowed root (traversal guard).

    Note: 404 (not on disk) is the CALLER's responsibility, not this function's.
    The caller may want different 404 semantics (e.g. "missing means skip" for
    execute vs. "missing is an error" for save). This function only validates
    structure and authorization.

    Args:
        path: Raw path string from the client.
        allowed_roots: List of trusted root directories (from app.state).

    Returns:
        The resolved :class:`~pathlib.Path` object.

    Raises:
        HTTPException(400): Empty / malformed path.
        HTTPException(403): Path escapes all allowed roots.
    """
    if not path or not path.strip():
        raise HTTPException(
            status_code=400,
            detail={"code": "bad_request", "message": "path must not be empty"},
        )

    roots_as_str = [str(r) for r in allowed_roots]
    place = place_by_name(path, roots_as_str)
    if place is not None:
        root, rest = place
        return _resolved_root(root, int(time.monotonic() // _ROOT_SECONDS)) / rest

    try:
        resolved = Path(path).resolve()
    except (ValueError, OSError) as exc:
        raise HTTPException(
            status_code=400,
            detail={"code": "bad_request", "message": f"malformed path: {exc}"},
        ) from exc

    # Delegate the membership test to path_safety so service-layer code can
    # reuse identical resolution logic without importing FastAPI.
    if not is_under_roots(path, roots_as_str):
        raise HTTPException(
            status_code=403,
            detail={"code": "permission_denied", "message": "path is outside all allowed roots"},
        )

    return resolved


def list_key(path: str) -> str:
    """One name for one list file, however the client writes its path. Reads no disk."""
    return os.path.normcase(os.path.abspath(path))


def validate_manifest(path: str, allowed_roots: list[Path], opened_lists: set[str]) -> None:
    """Accept a list file that was opened, or one under an allowed root.

    ``allowed_roots`` are the folders of the PHOTOS in the opened lists. The list
    itself may be stored anywhere, so checking it against them alone refused to
    execute a list kept in another folder. Only a list that ``GET /api/manifest``
    loaded counts as opened; its photos are still checked against the roots.

    Raises:
        HTTPException(400 / 403): as :func:`validate_under_roots`.
    """
    if path and path.strip() and list_key(path) in opened_lists:
        return
    validate_under_roots(path, allowed_roots)


def validate_save_target(path: str, allowed_roots: list[Path], opened_lists: set[str]) -> None:
    """Accept a copy next to an opened list, or one under an allowed root."""
    folders = {os.path.dirname(opened) for opened in opened_lists}
    if path and path.strip() and os.path.dirname(list_key(path)) in folders:
        return
    validate_under_roots(path, allowed_roots)


def _is_relative_to(child: Path, parent: Path) -> bool:
    """Return True if ``child`` is equal to or under ``parent``.

    Polyfill for Path.is_relative_to() (Python 3.9+); written as a plain
    function so it's testable without mocking the Path API.

    NOTE: The canonical implementation now lives in
    ``core.app_service.path_safety._is_relative_to``.  This copy is kept so
    that any existing tests that import ``_is_relative_to`` from this module
    directly continue to work.
    """
    try:
        child.relative_to(parent)
        return True
    except ValueError:
        return False
