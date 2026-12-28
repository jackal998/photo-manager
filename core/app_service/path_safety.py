"""Pure, headless path-safety predicate shared between route and service layers.

The route layer (app/web/routes/_path_guard.py) raises HTTPException on
violations; the service layer (core/app_service/execute_service.py) does not
import FastAPI — it calls this module's predicate directly and builds its own
refused/failed lists.  Keeping the membership test here means both layers
resolve symlinks identically.
"""

from __future__ import annotations

import functools
import os
from collections.abc import Callable, Iterable
from pathlib import Path
import re
import stat

# "\\\\nas\\photo", and not "\\\\?\\C:\\photo", which is a long way to write a drive.
_SHARE = re.compile(r"[\\/]{2}(?![?.][\\/][A-Za-z]:)")


def _is_relative_to(child: Path, parent: Path) -> bool:
    """Return True if ``child`` is equal to or under ``parent``.

    Polyfill for Path.is_relative_to() (Python 3.9+), matching the
    implementation in app/web/routes/_path_guard.py exactly so symlink
    resolution is identical across both callers.
    """
    try:
        child.relative_to(parent)
        return True
    except ValueError:
        return False


def is_under_roots(path: str, allowed_roots: list[str]) -> bool:
    """Return True iff ``path`` resolves to a location under at least one allowed root.

    Returns False (never raises) for:
    - empty or whitespace-only ``path``
    - paths that raise ValueError / OSError during resolution (e.g. null bytes)
    - empty ``allowed_roots``
    - paths that escape every allowed root
    - a network place that is below no root by its name (see :func:`is_foreign_share`)

    Args:
        path: Raw path string (typically a source_path read from SQLite).
        allowed_roots: Trusted root directories as plain strings.

    Returns:
        True if the resolved path is under at least one resolved allowed root.
        False otherwise.
    """
    if not path or not path.strip():
        return False

    if not allowed_roots:
        return False

    if is_foreign_share(path, allowed_roots):
        return False

    if place_by_name(path, allowed_roots) is not None:
        return True

    try:
        resolved = Path(path).resolve()
    except (ValueError, OSError):
        return False

    for root in allowed_roots:
        try:
            root_resolved = Path(root).resolve()
        except (ValueError, OSError):
            continue
        if _is_relative_to(resolved, root_resolved):
            return True

    return False


def place_by_name(path: str, allowed_roots: list[str]) -> tuple[str, str] | None:
    """The root that holds ``path``, and the rest of the path below it. None: not known.

    A path below a root by name, with no link between the two, is below it after
    resolving as well, so this answers without resolving anything. That matters on a
    network drive: ``Path.resolve`` there is slow, once for each of some hundred
    roots, and it keeps every other Python thread waiting for a part of that time.
    ``os.lstat`` does not. None means that the caller has to resolve.
    """
    try:
        full = os.path.abspath(path)
        roots = {os.path.normcase(root): root for root in allowed_roots}
        here = full
        while os.path.normcase(here) not in roots:
            info = os.lstat(here)
            above = os.path.dirname(here)
            if above == here or stat.S_ISLNK(info.st_mode) or (
                getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
            ):
                return None
            here = above
    except (ValueError, OSError):
        return None
    return roots[os.path.normcase(here)], full[len(here):].lstrip("\\/")


def _plain(path: str) -> str:
    return os.path.normcase(os.path.abspath(path))


def without_foreign_shares(paths: Iterable[str], allowed_roots: list[str]) -> list[str]:
    return [path for path in paths if not is_foreign_share(path, allowed_roots)]


def split_by_roots(paths: Iterable[str], allowed_roots: list[str]) -> tuple[list[str], list[str]]:
    """Return (the ``paths`` below an allowed root, the others), each in order.

    For taking many files out of the review, or back. ``is_under_roots`` is asked once
    for each folder and not for each file, so a folder that is a link out of the roots is
    refused, and so is all below it. Only a link that is a file itself is not looked at:
    nothing here touches a file, and Execute checks every one.
    """
    folders: dict[str, bool] = {}
    inside: list[str] = []
    outside: list[str] = []
    for path in paths:
        folder, name = os.path.split(path or "")
        if not folder or name.strip(". ") == "" or "\0" in name:
            is_inside = is_under_roots(path, allowed_roots)
        else:
            if folder not in folders:
                folders[folder] = is_under_roots(folder, allowed_roots)
            is_inside = folders[folder]
        (inside if is_inside else outside).append(path)
    return inside, outside


@functools.lru_cache(maxsize=8)
def _plain_roots(roots: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(_plain(root) for root in roots if root and root.strip())


def _by_name(allowed_roots: list[str]) -> Callable[[str], bool]:
    """Whether a folder is below one of the roots by its name alone. Asks no disk."""
    roots = _plain_roots(tuple(allowed_roots))

    def is_below(folder: str) -> bool:
        plain = _plain(folder)
        return any(plain == root or plain.startswith(root.rstrip(os.sep) + os.sep) for root in roots)

    return is_below


def is_share(path: str) -> bool:
    return _SHARE.match(path) is not None


def is_foreign_share(path: str, allowed_roots: list[str]) -> bool:
    """A network place that is below no root by its name. Any look at it makes Windows sign in
    there, with the name and the password of the user, and a list can name any place."""
    return is_share(path) and not _by_name(allowed_roots)(path)


def below_by_name(paths: Iterable[str], allowed_roots: list[str]) -> list[str]:
    """Return the ``paths`` whose folder is below an allowed root by its name, in order. Asks no disk.

    For what comes before the check of each file: a link can still lead out of the roots."""
    is_below = _by_name(allowed_roots)
    folders: dict[str, bool] = {}
    found = []
    for path in paths:
        folder, name = os.path.split(path or "")
        if not folder or name.strip(". ") == "" or "\0" in path:
            continue
        if folder not in folders:
            folders[folder] = is_below(folder)
        if folders[folder]:
            found.append(path)
    return found


def files_under_roots(paths: list[str], allowed_roots: list[str]) -> list[str]:
    """Return the ``paths`` whose folder lies under an allowed root, in order.

    For marking many files. The names are compared first, which asks no disk; only
    a folder that does not match by name is resolved, once. ``is_under_roots``
    resolves every file, which over a network took minutes for some thousands.
    The difference is a link that leads out of the roots: a file behind it can be
    marked here, and Execute, which checks every file, refuses to delete it.
    """
    folders: dict[str, bool] = {}
    is_below = _by_name(allowed_roots)
    kept = []
    for path in paths:
        folder, name = os.path.split(path or "")
        if not folder or name.strip() in ("", ".", ".."):
            continue
        if folder not in folders:
            folders[folder] = is_below(folder) or is_under_roots(folder, allowed_roots)
        if folders[folder] and "\0" not in name:
            kept.append(path)
    return kept
