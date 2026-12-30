"""Walk source directories and build FileRecord lists with Live Photo pairing."""

from __future__ import annotations

import os
import re
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Callable, Iterator, Optional

from loguru import logger

from scanner.fact_codec import NO_FACT
from scanner.file_stamp import FileStamp
from scanner.media import (
    EDITED_SUFFIXES,
    MEDIA_EXTENSIONS,
    SKIP_DIRECTORIES,
    SKIP_FILENAMES,
    get_file_type,
    is_type_in_file,
    type_by_name,
    parse_media_filename,
)


_PATH_SEPARATOR_RE = re.compile(r"[\\/]+")

# Windows gives a junction and a volume mounted in a folder this tag. The module
# ``stat`` names it on Windows only.
_IO_REPARSE_TAG_MOUNT_POINT = 0xA0000003


def _path_segments(path: "Path | str") -> list[str]:
    """Split ``path`` into its non-empty components on either separator.

    Pure string work — deliberately NOT ``PurePath``: manifest rows hold
    Windows paths (``J:\\photo-library\\…``) that a ``PurePosixPath`` would collapse
    into a single component, and the reconcile caller must parse them the
    same way on any platform.
    """
    return [seg for seg in _PATH_SEPARATOR_RE.split(str(path)) if seg]


def has_skip_directory_ancestor(
    path: "Path | str", root: "Path | None" = None
) -> bool:
    """Return True if any ancestor DIRECTORY of ``path`` is in
    :data:`SKIP_DIRECTORIES` (case-insensitive).

    Catches files inside Windows ``$RECYCLE.BIN`` / ``System Volume
    Information`` / ``.Trashes`` / Synology ``#recycle`` regardless of
    where the user pointed the scan root. The walker's normal filename /
    extension filters would happily pull a recycle-bin ``$Rxxxxxx.jpg``
    into the manifest — leading to the user-reported "send2trash WinError
    -2147024809" cluster when the user tries to delete via Execute
    Action (already-in-recycle-bin files can't be sent to the
    recycle bin again).

    This is the SINGLE definition of the skip-prefix rule. Two callers:

      * the walker (below), which passes its scan ``root`` so a source
        deliberately pointed AT a recycle bin still walks its contents;
      * the #821 manifest reconcile
        (``ManifestRepository.reconcile_skip_directory_rows``), which has
        no root to bound with and passes ``None`` — every ancestor is
        checked. Divergence, stated because it is real: a manifest whose
        source root sits INSIDE a skip directory has its rows dismissed
        on open, where the walker would have indexed them.

    The final component of ``path`` is never tested — it is the file's
    own name, and this is an *ancestor* predicate. No filesystem access:
    safe to call per manifest row for paths on an offline NAS.

    Args:
        path: The candidate file path.
        root: Scan root to bound the ancestor walk at (exclusive), or
            ``None`` to check every ancestor.
    """
    segments = _path_segments(path)
    start = 0
    if root is not None:
        root_segments = _path_segments(root)
        prefix = [s.lower() for s in segments[: len(root_segments)]]
        if prefix == [s.lower() for s in root_segments]:
            start = len(root_segments)
    return any(
        seg.lower() in SKIP_DIRECTORIES for seg in segments[start:-1]
    )


def _has_win32_unsafe_name(name: str) -> bool:
    """True if a filename ends in '.' or whitespace.

    NTFS preserves these characters but the Win32 GUI layer (Explorer, file
    dialogs, most third-party tools) silently strips them on display. Worse,
    pathlib's ``is_dir`` / ``exists`` / ``rglob`` recurse FAIL on such paths
    unless they are accessed via the ``\\\\?\\`` NT-prefix raw API — so any
    files INSIDE a trailing-dot folder are silently invisible to a normal
    pathlib walk. See photo-manager#169.
    """
    return bool(name) and (name[-1] == "." or name[-1].isspace())


@dataclass
class FileRecord:
    """A single media file discovered during a source scan."""

    path: Path
    source_label: str        # user-supplied label (e.g. folder name or custom key)
    file_type: str           # 'jpeg' | 'heic' | 'raw' | 'png' | 'mp4' | 'mov' | …
    pair_cluster: tuple[Path, ...] = ()  # Peers with same exact stem in same dir
    misnamed: bool = False   # True if magic bytes differ from file extension
    # Modification time of the very bytes the hash pass read; None until then.
    mtime_ns: int | None = None
    # What the system says this file is, whatever path led to it: its number and when
    # it was created. Taken with ``mtime_ns``, from the open file.
    file_id: tuple[int, int] | None = None
    size: int | None = None  # in bytes; taken with ``mtime_ns``
    # Taken with ``mtime_ns``. None: this file cannot be known again without reading it.
    stamp: FileStamp | None = field(default=None, metadata=NO_FACT)
    # False: ``file_type`` is only what the ending says, and that one is often wrong.
    is_type_sure: bool = field(default=True, metadata=NO_FACT)


def scan_sources(
    sources: dict[str, Path],
    limit: int | None = None,
    recursive_map: dict[str, bool] | None = None,
    progress_callback: Callable[[], None] | None = None,
    cancel_check: Callable[[], bool] | None = None,
    types_later: bool = False,
) -> list[FileRecord]:
    """Walk each source directory and return all discovered FileRecords.

    Args:
        sources: Mapping of label → root path.
        limit: If set, stop after this many files per source (for debug/dry-run).
        recursive_map: Optional per-label recursive flag.  ``True`` (or absent)
            means walk all subdirectories; ``False`` means top-level files only.
            When ``None`` all sources are scanned recursively (original behaviour).
        progress_callback: Optional zero-arg hook fired once each time a
            media file is accepted into the result set (after the
            media-extension + skip-name + symlink filters). Lets the
            caller render a live "Walking sources — N files…" indicator
            on long NAS scans where the synchronous ``rglob`` would
            otherwise sit silent for minutes. See #448.
        cancel_check: Optional zero-arg predicate polled at the top of
            the per-file ``rglob`` loop and between source iterations.
            When it returns ``True`` the walker breaks out and returns
            whatever has been collected so far — partial results, not
            an exception. Lets a UI thread (typically the ScanWorker
            QThread polling its own ``isInterruptionRequested``) stop
            a long NAS walk within one file-tick instead of waiting
            for ``rglob`` to exhaust. See #491.
        types_later: Open no file. The caller finds the types that are not sure in its
            memory, or with :func:`with_types`.
    """
    records: list[FileRecord] = []
    for label, root in sources.items():
        if cancel_check is not None and cancel_check():
            break
        if not root.exists():
            raise FileNotFoundError(f"Source directory not found: {root}")
        recursive = True if recursive_map is None else recursive_map.get(label, True)
        records.extend(_scan_dir(
            root, label, limit=limit, recursive=recursive,
            progress_callback=progress_callback, cancel_check=cancel_check,
        ))
    return records if types_later else with_types(records, cancel_check)


def with_types(
    records: list[FileRecord], cancel_check: Callable[[], bool] | None = None
) -> list[FileRecord]:
    """``records`` with the types that the files themselves tell.

    Most types but JPEG are opened for their first bytes. On a NAS that is some
    milliseconds of waiting for each, and it answers several at once. Each source has its own
    threads, so that a slow one does not hold up the others.
    """

    def look(record: FileRecord) -> FileRecord:
        if record.is_type_sure or (cancel_check is not None and cancel_check()):
            return record
        try:
            file_type, misnamed = get_file_type(record.path)
        except OSError:
            return record  # the scan goes on with the ending, and the next one looks again
        return replace(record, file_type=file_type, misnamed=misnamed, is_type_sure=True)

    typed = list(records)
    sources: dict[str, list[int]] = {}
    for at, record in enumerate(records):
        sources.setdefault(record.source_label, []).append(at)

    def look_at_source(places: list[int]) -> None:
        with ThreadPoolExecutor(_TYPE_LOOKERS) as pool:
            for at, record in zip(places, pool.map(look, [records[at] for at in places]), strict=True):
                typed[at] = record

    with ThreadPoolExecutor(max(1, len(sources))) as pool:
        list(pool.map(look_at_source, sources.values()))
    return typed


_TYPE_LOOKERS = 8


def _is_junction(entry: os.DirEntry) -> bool:
    """Whether the folder ``entry`` is a junction, or a volume mounted in a folder.

    Only the tag tells: OneDrive folders are reparse points too, and hold their own
    files. On Windows it comes with the directory listing and costs nothing.
    """
    tag = getattr(entry.stat(follow_symlinks=False), "st_reparse_tag", 0)
    return tag == _IO_REPARSE_TAG_MOUNT_POINT


def _holds(folder: str, inner: str) -> bool:
    """Whether ``inner`` is ``folder`` or lies in it, by name."""
    return os.path.join(inner, "").startswith(os.path.join(folder, ""))


def _is_new_place(junction: Path, root: Path, entered: dict[object, Path]) -> bool:
    """Whether the walk of ``root`` has to enter ``junction``; if so it is noted in ``entered``.

    Not when it leads back up to a folder that holds it, in the source or above it, and not
    when the walk was in the same folder by another junction. When in doubt it is entered.
    """
    if has_skip_directory_ancestor(junction / "file", root):
        return False  # no file there is listed, and another junction may lead there too
    place: object = None
    try:
        real, above, top = (os.path.realpath(p) for p in (junction, junction.parent, root))
        is_way_back = _holds(real, above) and (_holds(real, top) or _holds(top, real))
        known = real if is_way_back else entered.get(real)
        if known is None and real != os.path.join(above, junction.name):
            place = real
        elif known is not None and os.path.samefile(junction, known):  # a server can give a wrong name
            return False
    except OSError:
        pass
    if place is None:
        # Another PC does not say where a junction in its shared folder leads, and a mounted
        # volume may have no other name. Then the number of the folder tells.
        try:
            info = os.stat(junction)
            place = (info.st_dev, info.st_ino or (junction.name, info.st_ctime_ns, info.st_mtime_ns))
        except OSError:
            place = junction.name
        if place in entered:
            return False
    try:
        with os.scandir(junction):
            entered[place] = junction
    except OSError:
        pass  # nobody may open it (Windows has such ones), so the walk was not there
    return True


def _iter_tree(root: Path, recursive: bool) -> Iterator[tuple[Path, bool]]:
    """Yield every entry under ``root`` and whether it is a file, see :func:`_iter_folder`,
    also through junctions.

    Junctions come after all ordinary folders, so of a file with two names the real one
    is found first, and :mod:`scanner.repeats` keeps that one.
    """
    junctions: deque[Path] = deque()
    yield from _iter_folder(root, recursive, junctions)
    entered: dict[object, Path] = {}
    while junctions:
        junction = junctions.popleft()
        yield junction, False  # once more, so that the caller can stop here
        if _is_new_place(junction, root, entered):
            yield from _iter_folder(junction, True, junctions)


def _iter_folder(root: Path, recursive: bool, junctions: deque[Path]) -> Iterator[tuple[Path, bool]]:
    """Yield every entry under ``root`` (files and dirs), skip-on-error, and whether it is a
    file. A link is none: what it leads to would be deleted outside of the source later.
    Links to folders are not entered. The listing of a folder tells all this, so no file
    costs a question to the disk, which on a NAS takes a millisecond each.

    #509 — replaces the bare ``root.rglob("*")`` / ``root.glob("*")``
    traversal. ``rglob`` is a *generator*: when recursive descent
    reaches an inaccessible reparse point (a broken symlink/junction,
    e.g. ``node_modules\\.bin\\acorn``), the underlying ``os.scandir``
    raises ``OSError`` [WinError 1920] *from inside* the generator, the
    exception propagates out of the ``for`` loop, ``ScanWorker.run()``
    emits ``failed``, and the ENTIRE scan aborts on the first bad
    entry — even though thousands of good files remain.

    A generator can't resume after raising mid-iteration, so the fix is
    a different traversal primitive. This is a manual ``os.scandir``
    stack: every ``scandir`` call and every ``entry.is_dir()`` probe is
    wrapped in ``try/except OSError`` so one inaccessible entry is
    logged once and skipped while the walk keeps going. The yield order
    matches ``rglob`` closely enough for the existing tests (entries of
    a directory before descending into its subdirectories), and — like
    ``rglob`` — yields BOTH files and directories so the caller's
    per-path guards (Win32-unsafe warning, symlink/skip-dir/extension
    filters) run unchanged.

    Args:
        root: Directory to walk.
        recursive: When ``True`` descend into subdirectories; when
            ``False`` yield only the immediate entries of ``root``.
        junctions: Gets the junctions found on the way; they are not entered here.
    """
    try:
        with os.scandir(root) as it:
            entries = list(it)
    except OSError as exc:
        # The root itself (or a subdirectory mid-descent) is
        # inaccessible — log once and skip rather than abort the scan.
        logger.warning(
            f"Skipping unreadable directory '{root}' during scan walk: "
            f"{exc!r}"
        )
        return
    subdirs: list[Path] = []
    for entry in entries:
        path = Path(entry.path)
        try:
            yield path, entry.is_file(follow_symlinks=False)
        except OSError:
            yield path, False
        if not recursive:
            continue
        try:
            is_dir = entry.is_dir(follow_symlinks=False)
            is_junction = is_dir and _is_junction(entry)
        except OSError as exc:
            # Inaccessible reparse point (broken junction/symlink) —
            # the exact WinError 1920 case from #509. Log once, skip.
            logger.warning(
                f"Skipping unreadable entry '{path}' during scan walk: "
                f"{exc!r}"
            )
            continue
        if is_junction:
            junctions.append(path)
        elif is_dir:
            subdirs.append(path)
    for subdir in subdirs:
        yield from _iter_folder(subdir, True, junctions)


def _scan_dir(
    root: Path,
    label: str,
    limit: int | None = None,
    recursive: bool = True,
    progress_callback: Callable[[], None] | None = None,
    cancel_check: Callable[[], bool] | None = None,
) -> list[FileRecord]:
    """Walk root and return FileRecords with Live Photo pairs resolved.

    Args:
        root: Root directory to scan.
        label: Source label assigned to every returned record.
        limit: Stop after this many files (for debug/dry-run).
        recursive: When ``True`` walk all subdirectories (default); when
            ``False`` scan only the immediate files in ``root``.
        cancel_check: See :func:`scan_sources`. Polled at the top of the
            per-file loop so a cancel lands within one ``rglob`` tick.
    """
    # Collect all media files grouped by directory for efficient pairing.
    # Keys are str(parent), not Path. On Windows pathlib equality is
    # case-INSENSITIVE — two genuinely-distinct sibling directories that
    # differ only by case (rare but possible on case-sensitive NTFS dirs)
    # would collapse and lose one. See photo-manager#170.
    by_dir: dict[str, list[Path]] = {}
    total = 0
    warned_unsafe: set[str] = set()
    for path, is_file in _iter_tree(root, recursive=recursive):
        # #491 — cooperative cancel. Polled here (before any per-path
        # work) so the next ``rglob`` tick after a UI-side
        # ``requestInterruption`` breaks out with the partial result
        # already collected. The check is a single Python-level call
        # (typically an attribute read on the QThread), cheap enough
        # to run on every rglob hit including non-media ones.
        if cancel_check is not None and cancel_check():
            break
        # photo-manager#169: warn ONCE per trailing-dot/whitespace name.
        # rglob enumerates such paths but pathlib operations on them fail —
        # any contents inside are silently invisible to this walk.
        if _has_win32_unsafe_name(path.name):
            key = str(path)
            if key not in warned_unsafe:
                warned_unsafe.add(key)
                logger.warning(
                    f"Path '{path}' has a trailing dot or whitespace in its "
                    f"name. NTFS preserves it but Win32 GUI tools hide it, "
                    f"and pathlib cannot recurse into trailing-dot folders. "
                    f"Any files INSIDE may be silently missed. Rename to fix."
                )
        if not is_file:
            continue
        if has_skip_directory_ancestor(path, root):
            continue
        if path.name.lower() in SKIP_FILENAMES:
            continue
        if path.suffix.lower() not in MEDIA_EXTENSIONS:
            continue
        by_dir.setdefault(str(path.parent), []).append(path)
        total += 1
        # #448 — fire the progress hook for each accepted media file so
        # the worker can emit a live walking-stage counter on long NAS
        # scans where ``rglob`` would otherwise sit silent.
        if progress_callback is not None:
            progress_callback()
        if limit and total >= limit:
            break

    records: list[FileRecord] = []
    for files in by_dir.values():
        records.extend(_process_directory(files, label))
    return records


def _process_directory(files: list[Path], label: str) -> list[FileRecord]:
    """Build FileRecords for one directory, computing Live Photo clusters.

    Every media file gets its own FileRecord. Live Photo grouping is
    expressed as a ``pair_cluster``: the tuple of all OTHER non-edited,
    non-skip files in this directory that share the same exact stem
    (clean_stem AND ``(N)`` dupe-marker number). Downstream
    (``scanner/dedup._collect_pair_edges``) emits a union-find edge per
    peer, so the whole cluster collapses into one group_id.

    Why exact-stem matching (not just clean_stem): production data
    contains pairs that share a clean_stem because Google Takeout adds
    ``(N)`` to disambiguate copies from different albums. A naive
    clean_stem match conflates ``IMG_0103.HEIC`` with both
    ``IMG_0103.MP4`` AND ``IMG_0103(1).MP4`` — non-deterministically
    pairing the wrong files. Requiring ``number`` equality keeps the
    two underlying pairs separate.

    Why a cluster (not a single ``pair_partner``): production data also
    contains multi-companion clusters like
    ``IMG_0104.HEIC + IMG_0104.MOV + IMG_0104.MP4`` (Google transcoded
    the same Live Photo to both video formats) and
    ``IMG_0105.HEIC + IMG_0105.MP4 + IMG_0105.jpg`` (a Live Photo with
    an extra JPG variant). All three should land in one group; a
    single-partner field would orphan one of them.

    Pre-#88 this loop additionally maintained a ``paired`` set and
    silently dropped MOV/MP4 partners before hashing. Both bugs are
    fixed here — see the discussion on PR #178.
    """
    # Build (clean_stem, number) → list[Path] using full stem identity.
    # Edited files are excluded from clusters: they neither pair with
    # their non-edited sibling nor with each other (downstream dedup
    # handles edited-vs-original via SHA / pHash).
    cluster_map: dict[tuple[str, Optional[int]], list[Path]] = {}
    for path in files:
        mf = parse_media_filename(path)
        if mf.is_edited:
            continue
        cluster_map.setdefault((mf.clean_stem, mf.number), []).append(path)

    records: list[FileRecord] = []
    for path in files:
        file_type = type_by_name(path)
        if file_type == "skip":
            continue
        mf = parse_media_filename(path)
        if mf.is_edited:
            cluster: tuple[Path, ...] = ()
        else:
            peers = cluster_map.get((mf.clean_stem, mf.number), [])
            cluster = tuple(p for p in peers if p != path)
        records.append(FileRecord(
            path=path,
            source_label=label,
            file_type=file_type,
            pair_cluster=cluster,
            is_type_sure=not is_type_in_file(path),
        ))
    return records


