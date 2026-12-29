"""ManifestRepository — loads all rows from migration_manifest.sqlite
into PhotoRecord/PhotoGroup objects for the Qt review UI.

Load flow:
  Every row is loaded where outcome=''.  The ``outcome`` column is the single
  visibility authority: '' = in-review, 'deleted' = trashed, 'ignored' = dismissed.
  Files with a duplicate_of reference (EXACT / REVIEW_DUPLICATE) are grouped with
  their reference as a pair.
  All records load with is_mark=False; is_locked is read from the
  ``is_locked`` column (0 / 1, defaults to 0 for older manifests via the
  additive migration).

  EXIF date is only read for REVIEW_DUPLICATE rows (performance).

  If the DB pre-dates any column, an ALTER TABLE migration runs
  automatically so older manifests open without error.  Rows left behind
  by a pre-#482 scan of a recycle bin / system folder are dismissed to
  outcome='ignored' at the same point — see
  ``reconcile_skip_directory_rows`` (#821).

Decision flow:
  Decisions are written by ``ManifestTxn.write_decisions`` inside
  ``write_txn``, which refuses locked rows. The one other writer is
  ``scanner.manifest.write_manifest``'s fresh temp DB, where nothing can be
  locked yet. Lock state is written by
  ``batch_update_lock_state`` separately — locking is a UI affordance,
  not a per-decision side-effect.
  Outcome is written by ``ManifestTxn.transition`` / ``record_deleted`` after execute operations run.
"""

from __future__ import annotations

import itertools
import os
import sqlite3
import threading
from collections import Counter, defaultdict
from collections.abc import Collection, Iterable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import NamedTuple

from loguru import logger

from core.app_service.lock_gate import LockedRowsError
from core.models import PhotoGroup, PhotoRecord
from infrastructure.decision_log import (
    ROWS_OF_PATH,
    DecisionLogEntry,
    LogContext,
    append_changes,
    ensure_decision_log,
    make_context,
    snapshot_ids,
    snapshot_paths,
)
from infrastructure.decision_log import read as read_decision_log
from infrastructure.list_settings import (
    GROUPING_WAYS,
    LOOK_ALIKES,
    ensure_list_settings,
    group_key,
    read_grouping,
    similarity_column,
    write_grouping,
)
from infrastructure.two_shots_facts import read_two_shots
from infrastructure.utils import get_exif_datetime_original, get_filesystem_creation_datetime
from scanner.look_alikes import ALONE, Member, look_alike_groups
from scanner.media import SKIP_DIRECTORIES, is_video


def _connect(path: str) -> sqlite3.Connection:
    """Open a SQLite connection with performance pragmas.

    WAL mode is persisted in the DB file after the first write connection.
    synchronous=NORMAL is session-level (safe for local desktop use —
    survives OS crashes but not power loss mid-write, which is acceptable here).
    """
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA synchronous = NORMAL")
    conn.execute("PRAGMA cache_size = -32000")   # 32 MB page cache
    conn.execute("PRAGMA temp_store = MEMORY")
    return conn

_REVIEW_STATE_SQL = """
SELECT source_path, group_id, {key}, user_decision, is_locked, group_handled
FROM   migration_manifest
WHERE  outcome = '' AND group_id <> ''
"""

# Which groups are there, in every way of grouping, without what is in them.
_GROUP_KEYS_SQL = """
SELECT source_path, group_id, {key}, user_decision, {parts},
       look_alike_similarity IS NOT NULL
FROM   migration_manifest
WHERE  outcome = '' AND group_id <> ''
"""

# The files of Live Photos that the user has skipped: they stay on the disk.
_SKIPPED_LIVE_SQL = """
SELECT group_id, source_path, content_identifier
FROM   migration_manifest
WHERE  outcome = 'ignored' AND group_id <> '' AND content_identifier <> ''
"""

# One group's rows in the review, for a decision on the whole group.
_GROUP_ROWS_SQL = """
SELECT source_path, user_decision, is_locked, group_handled
FROM   migration_manifest
WHERE  {key} = ? AND outcome = ''
"""

_SET_GROUP_HANDLED_SQL = """
UPDATE migration_manifest SET group_handled = 1 WHERE {key} = ?
"""

# The marks that Execute runs.
_EXECUTED = ("delete", "ignore")

# Paths per query: SQLite before 3.32 takes at most 999 variables.
_PATH_CHUNK = 900

# The order of the review.
_REVIEW_ORDER_SQL = """ORDER  BY
    group_id,
    -- "Ref tier" first (KEEP / UNDATED / unset all render as "Ref"
    -- per core/app_service/review_view.compute_similarity), then
    -- duplicates in descending similarity: EXACT (100%) before
    -- REVIEW_DUPLICATE (near-match). Top-down a group reads as "winner"
    -- → strongest match → weaker matches (#55, #76). The legacy MOVE
    -- action (and dest_path column) were dropped in #433 — old MOVE rows
    -- are migrated to '' (undecided) by the drop-move migration below,
    -- which also falls into tier 1 via the '' branch.
    CASE action
        WHEN 'KEEP'             THEN 1
        WHEN 'UNDATED'          THEN 1
        WHEN ''                 THEN 1
        WHEN 'EXACT'            THEN 2
        WHEN 'REVIEW_DUPLICATE' THEN 3
        ELSE 4
    END,
    id
"""

_LOAD_ALL_SQL = """
SELECT id, source_path, source_label, group_id, hamming_distance, reason,
       action, executed, user_decision, is_locked,
       file_size_bytes, shot_date, creation_date, mtime,
       pixel_width, pixel_height,
       phash,
       score,
       -- #680 — the raw per-dimension inputs behind ``score``. Selected
       -- (not derived) so GET /api/manifest can serialise them; a column
       -- missing here silently becomes the PhotoRecord default, which is
       -- indistinguishable from a genuine "no GPS" reading.
       exif_tag_count, gps_present, xmp_derived,
       -- #517 — persisted scan-time confidence ('high' / 'low' / NULL).
       -- "Keep best" reads it to honour the aggressive-delete gate.
       match_confidence,
       -- How alike the row and its group's Ref look (0-100), measured at the
       -- end of the scan; NULL in older manifests and for unmeasured rows.
       {similarity},
       -- GROUPING 20: which rows of a burst-joined group are one picture's copies.
       content_group_id,
       -- SHA-256 of the file: which rows are the same file as the group's Ref.
       source_hash,
       -- Which files are the still and the video of one Live Photo.
       content_identifier,
       -- The part of shot_date below a second: tells two shots of one second apart.
       subsec_time_original,
       -- 1 = the user decided this row's whole group.
       group_handled,
       -- The row's group in the way in use; taken off before the row is read.
       {key}
FROM   migration_manifest
WHERE  outcome = '' AND group_id IS NOT NULL {only}
{order}"""

# The fields of ListedFile, in its order. In one pass over the table: with 40,000 files each
# pass takes a tenth of the time that the page has.
_LISTED_SQL = """
SELECT id, source_path, group_id, file_size_bytes, content_identifier,
       -- Not "NOT is_locked": a "yes" that another program wrote is a lock as well.
       COALESCE(user_decision = 'delete' AND (is_locked IS NULL OR is_locked IN (0, '')), 0),
       COALESCE(action = 'EXACT' AND match_confidence = 'low', 0),
       outcome
FROM   migration_manifest
WHERE  outcome <> '' OR group_id <> '' OR content_identifier <> ''
"""

# Migration list: (column_name, DDL_snippet)
# Applied in order — safe to re-run (ALTER TABLE silently fails if column exists).
_MIGRATIONS = [
    ("user_decision",   "TEXT    NOT NULL DEFAULT ''"),
    ("file_size_bytes", "INTEGER"),
    ("shot_date",       "TEXT"),
    ("creation_date",   "TEXT"),
    ("mtime",           "TEXT"),
    ("group_id",        "TEXT"),
    ("pixel_width",     "INTEGER"),
    ("pixel_height",    "INTEGER"),
    ("is_locked",       "INTEGER NOT NULL DEFAULT 0"),
    # Scoring system (#187) — raw signals + composite score. Populated by
    # the extended exiftool pass (PR 2) and scorer (PR 3/4). NULL on old
    # manifests; scorer treats NULL as 0.0 so old manifests degrade gracefully.
    ("exif_tag_count",  "INTEGER"),
    ("gps_present",     "INTEGER NOT NULL DEFAULT 0"),
    ("xmp_derived",     "INTEGER NOT NULL DEFAULT 0"),
    ("score",           "REAL"),
    # Outcome column (#584): write-once post-execute state.
    # '' = in-review (default), 'deleted' = trashed, 'ignored' = dismissed.
    # This is the single visibility predicate in _LOAD_ALL_SQL (WHERE outcome='').
    ("outcome",         "TEXT    NOT NULL DEFAULT ''"),
    # Sub-second + timezone companions of shot_date (#820). Nullable with NO
    # DEFAULT, so every existing row reads NULL and no stored value changes.
    # TEXT because the digits are positional — "05" is 50 ms, "5" is 500 ms —
    # and because OffsetTimeOriginal is "+09:00", not a number. shot_date
    # itself keeps its 19-char second-resolution format; a consumer that needs
    # ordering inside a burst combines the columns.
    ("subsec_time_original", "TEXT"),
    ("offset_time_original", "TEXT"),
    # Scan-time match confidence (#517), persisted so the review-time
    # "Keep best" applies the same "low is never auto-deleted" gate
    # as scan time. Nullable with NO DEFAULT: pre-existing rows read NULL,
    # which the gate treats as not-low (the legacy behaviour).
    ("match_confidence", "TEXT"),
    # Recipe "5" pHash-quality scalar (32×32 grey std-dev) read by the
    # grouping gate. Nullable, no DEFAULT: pre-"5" rows read NULL, which the
    # gate treats as "unknown → passes", so legacy manifests group as before.
    ("phash_quality", "REAL"),
    # GROUPING 10 (G3) — Apple ContentIdentifier, the Live Photo pairing key.
    # Nullable, no DEFAULT: pre-G10 rows read NULL, which means "no identity
    # recorded", the same as a non-Apple file.
    ("content_identifier", "TEXT"),
    # How alike a row and its group's Ref look, 0-100, measured at the end
    # of the scan (scanner/similarity.py). Nullable, no DEFAULT: rows of an
    # older manifest read NULL, which the review view takes as "not measured"
    # and shows the pHash-derived number for, as before.
    ("similarity", "INTEGER"),
    # GROUPING 20: set only on rows of a group that a burst joined. Nullable, no
    # DEFAULT: NULL means the group was formed by content alone, which is true of
    # every older manifest. Keep best reads it to protect each picture's best copy.
    ("content_group_id", "TEXT"),
    # 1 = the user decided the whole group. Set on every row of the group, hidden
    # ones too. An older manifest and a new scan start with no group decided.
    ("group_handled", "INTEGER NOT NULL DEFAULT 0"),
    # ``similarity`` for the look-alike group of the row, where that has another Ref.
    # Nullable, no DEFAULT: an older manifest has the number of the whole group only.
    ("look_alike_similarity", "INTEGER"),
]

# #433 — drop the legacy ``dest_path`` column and migrate ``action='MOVE'``
# rows to the canonical undecided action ('').  ``dest_path`` + the MOVE
# action were the handshake to the now-defunct external photo-transfer tool.
#
# This is a STRUCTURAL migration (column removal), not an additive ALTER —
# it cannot live in ``_MIGRATIONS`` (which is ADD-COLUMN-only and runs the
# same DDL idempotently).  SQLite < 3.35 has no ``DROP COLUMN``, so we use
# the portable copy-table dance (create new table without the column, copy
# every row, drop old, rename) inside a single transaction.  Idempotent:
# guarded by a ``PRAGMA table_info`` check so re-running on an
# already-migrated manifest is a no-op.  The MOVE→'' UPDATE is folded into
# the copy SELECT so old manifests open with the legacy rows already
# normalised to the empty action the review UI renders as a Ref-tier row.
_DROP_MOVE_COLUMN = "dest_path"

# New-schema column list (matches scanner.manifest._DDL after #433), in the
# order the rebuilt table declares them.  Used by the drop-move copy dance
# to SELECT the surviving columns from the old table.
_POST_DROP_COLUMNS = (
    "id", "source_path", "source_label", "action", "source_hash",
    "phash", "hamming_distance", "group_id", "reason",
    "executed", "user_decision",
    "file_size_bytes", "shot_date", "creation_date", "mtime",
    "pixel_width", "pixel_height",
    "exif_tag_count", "gps_present", "xmp_derived", "score",
    # #820 — a column added to _MIGRATIONS but omitted here would be created
    # by the ALTER and then silently DROPPED again by the copy-table dance
    # below (which rebuilds the table from a hardcoded DDL and copies only
    # the columns named here). The additive migrations run first, so these
    # always exist on the source table by the time the dance reads it.
    "subsec_time_original", "offset_time_original",
    # #517 — same trap as #820: an ALTER-added column missing here is
    # silently dropped by the copy-table rebuild.
    "match_confidence",
    # Recipe "5" — same trap as #820: omitted here, the copy-table rebuild
    # would drop the ALTER-added column. Keep in step with _MIGRATIONS.
    "phash_quality",
    # GROUPING 10 (G3) — same trap as #820: an ALTER-added column missing here
    # is silently dropped by the copy-table rebuild. Keep in step with _MIGRATIONS.
    "content_identifier",
    # Same trap as #820: an ALTER-added column missing here is silently
    # dropped by the copy-table rebuild. Keep in step with _MIGRATIONS.
    "similarity",
    # Same trap as #820. Keep in step with _MIGRATIONS.
    "content_group_id",
    # Same trap as #820. Keep in step with _MIGRATIONS.
    "group_handled",
    # Same trap as #820. Added by _add_look_alike_groups.
    "look_alike_group_id",
    # Same trap as #820. Keep in step with _MIGRATIONS.
    "look_alike_similarity",
)

_UPDATE_LOCK_SQL = f"""
UPDATE migration_manifest SET is_locked = :locked WHERE {ROWS_OF_PATH}
"""

# A3 — a decision write. Value, lock and lock condition live in ONE statement,
# so a lock set after the plan's read is still refused (B-1). The condition
# stops a caller with a wrong ``confirmed`` from clearing a lock it did not name.
_WRITE_DECISION_SQL = f"""
UPDATE migration_manifest
   SET user_decision = :decision,
       is_locked = CASE WHEN :lock_after IS NOT NULL THEN :lock_after
                        WHEN :confirmed = 1          THEN 0
                        ELSE is_locked END
 WHERE {ROWS_OF_PATH}
   AND (is_locked = 0 OR :confirmed = 1)
"""

# A4 — an outcome transition (Skip now, restore, prune, Execute's skip batch).
# The outcome condition and the lock condition sit in the statement itself: a
# row that moved on, or that got locked after the plan and is not confirmed,
# is left exactly as it is (design 2.3).
_TRANSITION_SQL = f"""
UPDATE migration_manifest
   SET outcome = :to_outcome,
       executed = :executed,
       is_locked = :lock_after,
       user_decision = CASE WHEN :unmark = 1 AND user_decision = 'delete' THEN ''
                            WHEN :mark = 1 AND COALESCE(user_decision, '') = '' THEN 'delete'
                            ELSE user_decision END
 WHERE {ROWS_OF_PATH}
   AND outcome = :from_outcome
   AND (is_locked = 0 OR :confirmed = 1)
"""

# A4 — the per-file Execute write after a successful delete. It records a fact
# (the file is already gone), so it carries no guard (design 2.3).
_RECORD_DELETED_SQL = f"""
UPDATE migration_manifest SET outcome = 'deleted', executed = 1, is_locked = 0
 WHERE {ROWS_OF_PATH}
"""

# A9 — Execute's pre-call re-check: a plain read of the lock and the outcome.
_ROW_STATE_SQL = """
SELECT is_locked, outcome, user_decision FROM migration_manifest WHERE source_path = ?
"""

# #821 — the in-review rows with the name of a skip directory anywhere in their path,
# for the open-time reconcile. Reading all rows took twice as long.
# LIKE ignores the case of ASCII letters only, and all these names are ASCII.
_SKIP_CANDIDATES_SQL = f"""
SELECT id, source_path, is_locked, group_id FROM migration_manifest
 WHERE outcome = '' AND ({" OR ".join(["source_path LIKE ?"] * len(SKIP_DIRECTORIES))})
"""

# #982 — the reconcile leaves every group that holds a locked row untouched.
_LOCKED_GROUPS_SQL = """
SELECT DISTINCT group_id FROM migration_manifest
 WHERE outcome = '' AND is_locked = 1 AND group_id IS NOT NULL
"""

# #821 — the reconcile's own dismissal write. Two deliberate differences
# from the unguarded outcome writes it was modelled on (deleted in A5):
#
#   * ``AND outcome = ''`` — the candidate rows are read on an earlier,
#     already-closed connection, so between the SELECT and this UPDATE an
#     execute batch may have finalised one of them as 'deleted'. The guard
#     re-checks the SELECT's own predicate inside the writing statement, so
#     this housekeeping write LOSES that race instead of winning it.
#   * keyed on ``id`` (INTEGER PRIMARY KEY, i.e. rowid) rather than
#     ``source_path``, which carries no index — measured on the author's
#     40,774-row manifest, the same 3,952-row batch takes 36.0 s keyed by
#     path and 0.013 s keyed by id. It is also more precise: source_path
#     has no uniqueness constraint, so a path-keyed write would touch every
#     row sharing that path, not the row the SELECT actually saw.
#   * ``AND is_locked = 0`` and the ``NOT EXISTS`` (#982) — the same re-check
#     for locks, at group level. A lock set after the candidate read, on this
#     row OR on any partner in its group, is a user's "don't touch this group",
#     and this write has no user action behind it, so it must lose the race
#     too. ``group_id`` is indexed (idx_group_id), so the subquery is a lookup.
_RECONCILE_DISMISS_SQL = """
UPDATE migration_manifest
   SET outcome = 'ignored', executed = 0
 WHERE id = ? AND outcome = '' AND is_locked = 0
   AND NOT EXISTS (
       SELECT 1 FROM migration_manifest AS locked_peer
        WHERE locked_peer.group_id = migration_manifest.group_id
          AND locked_peer.is_locked = 1
          AND locked_peer.outcome = ''
   )
"""


def _drop_move_dest_path(conn: sqlite3.Connection) -> None:
    """#433 — drop the legacy ``dest_path`` column and migrate
    ``action='MOVE'`` rows to '' (undecided).

    Idempotent: the ``PRAGMA table_info`` guard makes this a no-op
    on manifests that never had ``dest_path`` (written by the
    post-#433 scanner) or that have already been migrated.

    Portable: uses the copy-table dance (new table → copy rows →
    drop old → rename) rather than ``ALTER TABLE DROP COLUMN`` so
    it works on SQLite < 3.35. The whole rebuild runs in one
    transaction; the MOVE→'' normalisation is folded into the copy
    ``SELECT`` via ``CASE``. Row count is preserved exactly — no
    row is dropped, only ``dest_path`` and the MOVE label go away.

    #584 — ``outcome`` is added as a hardcoded tail (crash-avoidance
    for ancient dest_path manifests opened after the #584 migration).
    It is NOT in ``_POST_DROP_COLUMNS`` to avoid a duplicate-column
    error; it is always written as '' (the default in-review state).
    """
    cols = {row[1] for row in conn.execute(
        "PRAGMA table_info(migration_manifest)"
    )}
    if _DROP_MOVE_COLUMN not in cols:
        return  # already migrated / new-schema manifest — no-op

    select_cols = ", ".join(
        "CASE WHEN action = 'MOVE' THEN '' ELSE action END AS action"
        if c == "action" else c
        for c in _POST_DROP_COLUMNS
    )
    insert_cols = ", ".join(_POST_DROP_COLUMNS)

    # Single transaction: build the new table from the canonical DDL,
    # copy every surviving column (MOVE→'' inline), swap names.
    conn.executescript(
        f"""
        BEGIN;
        CREATE TABLE migration_manifest_new (
            id               INTEGER PRIMARY KEY,
            source_path      TEXT    NOT NULL,
            source_label     TEXT    NOT NULL,
            action           TEXT    NOT NULL,
            source_hash      TEXT,
            phash            TEXT,
            hamming_distance INTEGER,
            group_id         TEXT,
            reason           TEXT,
            executed         INTEGER NOT NULL DEFAULT 0,
            user_decision    TEXT    NOT NULL DEFAULT '',
            file_size_bytes  INTEGER,
            shot_date        TEXT,
            creation_date    TEXT,
            mtime            TEXT,
            pixel_width      INTEGER,
            pixel_height     INTEGER,
            exif_tag_count   INTEGER,
            gps_present      INTEGER NOT NULL DEFAULT 0,
            xmp_derived      INTEGER NOT NULL DEFAULT 0,
            score            REAL,
            subsec_time_original TEXT,
            offset_time_original TEXT,
            match_confidence TEXT,
            phash_quality   REAL,
            content_identifier TEXT,
            similarity       INTEGER,
            content_group_id TEXT,
            group_handled    INTEGER NOT NULL DEFAULT 0,
            look_alike_group_id TEXT,
            look_alike_similarity INTEGER,
            is_locked        INTEGER NOT NULL DEFAULT 0,
            outcome          TEXT    NOT NULL DEFAULT ''
        );
        INSERT INTO migration_manifest_new ({insert_cols}, is_locked, outcome)
            SELECT {select_cols}, is_locked, '' FROM migration_manifest;
        DROP TABLE migration_manifest;
        ALTER TABLE migration_manifest_new RENAME TO migration_manifest;
        CREATE INDEX IF NOT EXISTS idx_source_hash ON migration_manifest(source_hash);
        CREATE INDEX IF NOT EXISTS idx_phash       ON migration_manifest(phash);
        CREATE INDEX IF NOT EXISTS idx_action      ON migration_manifest(action);
        CREATE INDEX IF NOT EXISTS idx_group_id    ON migration_manifest(group_id);
        COMMIT;
        """
    )


def _add_look_alike_groups(conn: sqlite3.Connection) -> None:
    """Give a list of an older version its stricter groups.

    Not in _MIGRATIONS, because the column and what is in it belong in one transaction:
    a column that stayed empty would take the clips of Live Photos away from them.
    """
    names = {row[1] for row in conn.execute("PRAGMA table_info(migration_manifest)")}
    if "look_alike_group_id" in names:
        return
    is_ours = not conn.in_transaction
    if is_ours:
        conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute("ALTER TABLE migration_manifest ADD COLUMN look_alike_group_id TEXT")
        rows = conn.execute(
            "SELECT id, source_path, group_id, content_group_id, content_identifier "
            "FROM migration_manifest WHERE content_group_id <> ''"
        ).fetchall()
        # By id: source_path has no index, and each row would read the whole table.
        conn.executemany(
            "UPDATE migration_manifest SET look_alike_group_id = ? WHERE id = ?",
            [(group, row) for row, group in look_alike_groups(map(Member._make, rows)).items()],
        )
    except BaseException as exc:
        if is_ours:
            conn.rollback()
        # Another reader of the same list was first, and has filled it too.
        if "duplicate column name" not in str(exc).lower():
            raise
        return
    if is_ours:
        conn.commit()


def migrate_manifest_schema(conn: sqlite3.Connection) -> None:
    """Run the lazy ALTER TABLE migrations on an ALREADY-OPEN connection.

    #651 — extracted from ``ManifestRepository.ensure_schema`` so the
    same migration core can run on a connection the CALLER already
    owns. Two callers:

      * ``ManifestRepository.ensure_schema`` — opens its own
        connection against a manifest path, delegates here, closes.
      * ``scanner.manifest.write_manifest`` — reuses the tmp-file
        connection it already has open mid-write, so the post-scan
        auto-select writes (keeper locks / non-keeper decisions) land
        in the SAME transaction as the row inserts and the same
        ``os.replace`` atomic swap. Closes the incoherence window
        where a crash between the manifest write and a separate
        auto-select write left keepers unlocked.

    Idempotent — each ALTER's ``duplicate column name`` error (the column
    already exists) is skipped; any OTHER OperationalError propagates so a
    real migration failure is not masked. Order matters: the additive
    ADD-COLUMN migrations run FIRST so every modern column exists,
    THEN the #433 drop-move structural migration rebuilds the table
    without ``dest_path``.

    Does not commit a final transaction or close the connection —
    that is the caller's responsibility. (Each ADD COLUMN is committed
    individually below; ``_drop_move_dest_path`` commits its own
    BEGIN/COMMIT block.)
    """
    for col, ddl in _MIGRATIONS:
        try:
            conn.execute(
                f"ALTER TABLE migration_manifest "
                f"ADD COLUMN {col} {ddl}"
            )
            conn.commit()
        except sqlite3.OperationalError as exc:
            # Only the idempotency case — the column already exists — is
            # benign. Any other OperationalError (missing table, locked DB,
            # disk/IO failure, malformed DDL) means the schema did NOT
            # migrate; swallowing it would leave a silently-missing column
            # that fails far from the cause. Re-raise everything else.
            if "duplicate column name" not in str(exc).lower():
                raise
    _add_look_alike_groups(conn)
    _drop_move_dest_path(conn)
    ensure_decision_log(conn)
    ensure_list_settings(conn)


_FOLDER_STRINGS: dict[str, str] = {}


def _folder_of(source_path: str) -> str:
    """Return ``str(Path(source_path).parent) + os.sep``, computed once per folder.

    The parent string is a pure function of the directory part of the path, so
    every row in the same folder shares one memoised value. Path-normalisation
    cache only; it never holds decisions.
    """
    key = source_path[: max(source_path.rfind("/"), source_path.rfind("\\")) + 1] or source_path
    folder = _FOLDER_STRINGS.get(key)
    if folder is None:
        folder = str(Path(source_path).parent) + os.sep
        _FOLDER_STRINGS[key] = folder
    return folder


def _live_photos(rows: Iterable[tuple[str, str, str]]) -> set[tuple[str, str, str]]:
    """``(group, folder, ContentIdentifier)`` of the photos among these files."""
    return {
        (group_id, _folder_of(path), capture)
        for group_id, path, capture in rows
        if not is_video(path)
    }


class _Row(NamedTuple):
    """What decides in which group of the review a row is."""

    wide: str  # its group in the widest way
    key: str  # its group in the way in use
    decision: str
    row: tuple


def _shown_groups(rows: Iterable[_Row]) -> Iterator[tuple[bool, list[tuple]]]:
    """``(is_listed, rows)`` of every group of the review.

    Listed are the groups of two files and more. The rows of one shot group follow each
    other, whatever the way in use.

    A stricter way can leave a file alone that a wider one shows in a group. If that file
    is marked, Execute runs its mark, for Execute reads the marks and not the way. Such a
    file comes alone with ``is_listed`` False: it is counted and named like every other
    one that goes, and is in no group of the list. A Live Photo that is left alone comes
    whole, so that its clip still follows it.
    """
    by_shot: dict[str, dict[str, list[_Row]]] = defaultdict(lambda: defaultdict(list))
    for row in rows:
        by_shot[row.wide][row.key].append(row)
    for wide in sorted(by_shot):
        parts = by_shot[wide]
        for key in sorted(parts):
            part = [one.row for one in parts[key]]
            is_alone = len(parts) > 1 and (len(part) == 1 or key.startswith(ALONE))
            if is_alone:
                if any(one.decision in _EXECUTED for one in parts[key]):
                    yield False, part
            elif len(part) > 1:
                yield True, part


class Regrouped(NamedTuple):
    """What another way of grouping changes in the list."""

    records: list[PhotoRecord]  # the groups that are new, numbered as in the whole list
    replaced: list[str]  # the files of every group that is not the same in all ways
    total_groups: int
    total_files: int


def _records(
    all_rows: Iterable[tuple],
    skipped_photos: set[tuple[str, str, str]],
    two_shots: Mapping[str, frozenset[str]],
    numbers: Iterator[int] | None = None,
) -> Iterator[PhotoRecord]:
    """The records of the rows of _LOAD_ALL_SQL, with the number of their group.

    ``numbers`` gives the number of each listed group when these are not all rows.
    """
    in_groups = (_Row(row[3], row[-1], row[8], row[:-1]) for row in all_rows if row[3])
    numbers = numbers or itertools.count(1)
    for is_listed, db_rows in _shown_groups(in_groups):
        number = next(numbers) if is_listed else 0
        for row in db_rows:
            try:
                # A row's own id: it stays the same when another group goes.
                record = _photo_record(row, number if is_listed else -db_rows[0][0])
                if two_shots:
                    record.other_shots = two_shots.get(record.source_hash, frozenset())
                if skipped_photos and is_video(record.file_path):
                    # In the widest way, whatever the one in use: a clip must not
                    # lose the photo that keeps it.
                    photo = (row[3], record.folder_path, record.content_identifier)
                    record.photo_skipped = photo in skipped_photos
                yield record
            except Exception as exc:  # pylint: disable=broad-exception-caught
                logger.warning("Skipping {}: {}", row[1], exc)


def _load_sql(way: str, only: str = "") -> str:
    """_LOAD_ALL_SQL for one way of grouping."""
    return _LOAD_ALL_SQL.format(
        key=group_key(way), similarity=similarity_column(way), only=only, order=_REVIEW_ORDER_SQL
    )


class ListedFile(NamedTuple):
    """A file of the list, with what the simple cleanup needs to find its pairs. Whole
    records of 25,000 files take half a second; ``details_of`` has the rest, for a few."""

    row: int
    file_path: str
    group_id: str | None
    file_size_bytes: int
    content_identifier: str | None
    is_leaving: int  # it has a delete mark that no lock holds back
    is_unsure: int  # an exact duplicate by its content, but with low confidence
    outcome: str

    @property
    def folder_path(self) -> str:
        return _folder_of(self.file_path)


class Details(NamedTuple):
    """What the scan read of a file."""

    shot_date: str | None  # both as ISO text
    modified_date: str | None
    pixel_width: int | None
    pixel_height: int | None
    source_hash: str | None


def listed_files(conn: sqlite3.Connection) -> tuple[list[ListedFile], list[ListedFile]]:
    """The files that :meth:`ManifestRepository.load` gives in the widest way of grouping, and
    the others: those with an outcome, and those of a Live Photo that are in no group.

    Changes nothing: the caller sees to the schema and to the skip directories."""
    rows = conn.execute(_LISTED_SQL).fetchall()
    if len({row[1] for row in rows}) < len(rows):  # a damaged list: the last one counts, as there
        rows = conn.execute(_LISTED_SQL + _REVIEW_ORDER_SQL).fetchall()
    files = list(map(ListedFile._make, rows))
    files_of_group = Counter([file.group_id for file in files if not file.outcome])
    shown, others = [], []
    for file in files:
        is_shown = not file.outcome and file.group_id and files_of_group[file.group_id] > 1
        if is_shown and file.file_size_bytes is None:  # an old list
            file = file._replace(file_size_bytes=_size_on_disk(file.file_path))
        (shown if is_shown else others).append(file)
    return shown, others


def may_hold_skip_directory(paths: Iterable[str]) -> bool:
    """Whether ``reconcile_skip_directory_rows`` has something to look at in these paths. As
    LIKE there, it ignores the case of ASCII letters only."""
    text = "\n".join(paths).encode(errors="surrogatepass").lower()
    return any(name.lower().encode() in text for name in SKIP_DIRECTORIES)


def details_of(conn: sqlite3.Connection, files: Collection[ListedFile]) -> dict[str, Details] | None:
    """By path. None when the list is another one than that of ``files``."""
    sql = "SELECT id, source_path, shot_date, mtime, pixel_width, pixel_height, source_hash FROM migration_manifest"
    rows = {file.row: file.file_path for file in files}
    if len(rows) > _PATH_CHUNK:
        found = conn.execute(sql)
    else:
        found = conn.execute(f"{sql} WHERE id IN ({', '.join('?' * len(rows))})", tuple(rows))
    details = {path: Details._make(facts) for row, path, *facts in found if rows.get(row) == path}
    return details if len(details) == len(set(rows.values())) else None


def _size_on_disk(path: str) -> int:
    try:
        return int(os.path.getsize(path))
    except OSError:
        return 0


def _photo_record(row: tuple, group_number: int) -> PhotoRecord:
    """Build a PhotoRecord from one row of _LOAD_ALL_SQL, preferring its metadata
    over filesystem reads.

    When size and dates are in the row (new manifests), no filesystem
    stat calls are made — load time drops from minutes to milliseconds on NAS.
    When they are None (old manifests), falls back to the original filesystem
    reads so older manifests still work without re-scanning.

    The file-existence check has been removed; missing files are handled at
    execute time instead (ExecuteActionDialog._delete_file).
    """
    # Taken apart by place, in the order of _LOAD_ALL_SQL: looking up 28
    # names in each of 25,000 rows took a fifth of the whole load.
    (
        _id, source_path, _label, _gid, hamming_distance, reason,
        action, _executed, user_decision, is_locked,
        file_size_bytes, shot_date, creation_date, mtime,
        pixel_width, pixel_height, phash, score,
        exif_tag_count, gps_present, xmp_derived,
        match_confidence, similarity, content_group_id, source_hash,
        content_identifier, shot_subsec, group_handled,
    ) = row
    # A row that carries any scan metadata was already scanned;
    # NULL shot_date then means "no EXIF date found". Only old
    # pre-metadata rows (all three NULL) still need the EXIF read.
    has_scan_meta = (
        file_size_bytes is not None
        or creation_date is not None
        or mtime is not None
    )
    read_exif = action == "REVIEW_DUPLICATE" and not has_scan_meta

    # file_size_bytes — DB first, filesystem fallback
    size: int = file_size_bytes if file_size_bytes is not None else _size_on_disk(source_path)

    # shot_date — DB first, Pillow EXIF fallback (only for REVIEW_DUPLICATE)
    if shot_date is not None:
        shot = datetime.fromisoformat(shot_date)
    elif read_exif:
        shot = get_exif_datetime_original(source_path)
    else:
        shot = None

    # creation_date — DB first, getctime fallback
    if creation_date is not None:
        creation = datetime.fromisoformat(creation_date)
    else:
        creation = get_filesystem_creation_datetime(source_path)

    # mtime — DB first, getmtime fallback
    if mtime is not None:
        modified = datetime.fromisoformat(mtime)
    else:
        try:
            modified = datetime.fromtimestamp(os.path.getmtime(source_path))
        except OSError:
            modified = None

    return PhotoRecord(
        group_number=group_number,
        is_mark=False,
        is_locked=bool(is_locked),
        folder_path=_folder_of(source_path),
        file_path=source_path,
        capture_date=None,
        modified_date=modified,
        file_size_bytes=size,
        creation_date=creation,
        shot_date=shot,
        shot_subsec=shot_subsec,
        action=action,
        user_decision=user_decision or "",
        hamming_distance=hamming_distance,
        pixel_width=pixel_width,
        pixel_height=pixel_height,
        phash=phash,
        score=score,
        # #680 — SQLite hands back INTEGER 0/1 for the two NOT NULL columns;
        # coerce to bool so the API serialises JSON true/false rather than
        # 0/1 (the Qt s42 driver applies the same bool() at its own read).
        exif_tag_count=exif_tag_count,
        gps_present=bool(gps_present),
        xmp_derived=bool(xmp_derived),
        match_confidence=match_confidence,
        reason=reason or "",
        similarity=similarity,
        content_group_id=content_group_id,
        source_hash=source_hash,
        content_identifier=content_identifier,
        group_handled=bool(group_handled),
    )


# ------------------------------------------------------ A3 guarded write primitives
# Design: docs/audits/2026-10-17-write-chokepoint/design.md sections 2.3-2.4.

_TXN_STATE = threading.local()


def _txn_key(manifest_path: str) -> str:
    return os.path.normcase(os.path.abspath(manifest_path))


def _open_txn_paths() -> set[str]:
    """Manifests with a write_txn open on THIS thread (ordering rule, 2.4)."""
    paths: set[str] | None = getattr(_TXN_STATE, "paths", None)
    if paths is None:
        paths = set()
        _TXN_STATE.paths = paths
    return paths


def _guard_no_open_txn(manifest_path: str) -> None:
    """Refuse a manifest write that would wait on this thread's own open txn.

    A write on another connection while this thread holds RESERVED would sit
    out the 5 s busy timeout and then fail, so it is refused at once instead.
    """
    if _txn_key(manifest_path) in _open_txn_paths():
        raise RuntimeError("manifest write inside an open write_txn")


@dataclass(frozen=True)
class DecisionWrite:
    """One row's decision write, applied by ``ManifestTxn.write_decisions``.

    ``lock_after``: None = unlock if the row is confirmed, otherwise leave the
    lock as it is; True = lock it (Keep best's keeper); False = unlock it,
    which on a locked row needs that row confirmed. The dataclass cannot see
    the row's state: ``refuse_unconfirmed`` and the SQL guard enforce the rule.
    """

    path: str
    decision: str
    lock_after: bool | None = None


class ManifestTxn:
    """The open IMMEDIATE transaction handed out by ``write_txn``."""

    def __init__(self, conn: sqlite3.Connection, ctx: LogContext) -> None:
        self._conn = conn
        self._ctx = ctx
        self._way: str | None = None

    @property
    def grouping(self) -> str:
        """The way of grouping in use. No other window can change it meanwhile."""
        if self._way is None:
            self._way = read_grouping(self._conn)
        return self._way

    def _query_locked(self, outcome: str | None) -> set[str]:
        sql = "SELECT source_path FROM migration_manifest WHERE is_locked = 1"
        args: tuple[str, ...] = ()
        if outcome is not None:
            sql += " AND outcome = ?"
            args = (outcome,)
        return {row[0] for row in self._conn.execute(sql, args)}

    def locked_paths(self, *, outcome: str | None = None) -> set[str]:
        """Locked source paths, visible or not (B-5). Input to the plan only."""
        return self._query_locked(outcome)

    def refuse_unconfirmed(
        self,
        paths: Iterable[str],
        confirmed: Collection[str],
        *,
        outcome: str | None = None,
        matched_total: int | None = None,
    ) -> None:
        """Raise LockedRowsError for each locked path not named in ``confirmed``.

        Reads its own lock set rather than ``locked_paths()``, so a stale plan
        cannot switch the refusal off. Set-based, because source_path is not
        unique (BE-19).
        """
        blocked = (self._query_locked(outcome) & set(paths)) - set(confirmed)
        if blocked:
            raise LockedRowsError(sorted(blocked), matched_total)

    def write_decisions(
        self,
        writes: Iterable[DecisionWrite],
        *,
        confirmed: Collection[str],
        matched_total: int | None = None,
    ) -> int:
        """Refuse unconfirmed locked rows, then write. Returns rows changed."""
        batch = list(writes)
        confirmed_set = frozenset(confirmed)
        self.refuse_unconfirmed(
            [w.path for w in batch], confirmed_set, matched_total=matched_total
        )
        if not batch:
            return 0
        params = [
            {
                "decision": w.decision,
                "lock_after": None if w.lock_after is None else int(w.lock_after),
                "confirmed": int(w.path in confirmed_set),
                "path": w.path,
            }
            for w in batch
        ]
        snapshot_paths(self._conn, [w.path for w in batch], confirmed_set)
        changed = self._conn.executemany(_WRITE_DECISION_SQL, params).rowcount
        append_changes(self._conn, self._ctx)
        return changed

    def set_locks(self, lock_states: Mapping[str, bool]) -> None:
        """Set ``is_locked`` for each path, logging only the rows that changed."""
        if not lock_states:
            return
        snapshot_paths(self._conn, lock_states, ())
        self._conn.executemany(
            _UPDATE_LOCK_SQL,
            [{"locked": int(v), "path": k} for k, v in lock_states.items()],
        )
        append_changes(self._conn, self._ctx)

    def groups_of(self, paths: Iterable[str], *, in_review: bool = False) -> set[str]:
        """The groups of the rows with these paths, in the way in use; ``in_review``:
        only the rows the review shows. source_path has no index, so each query reads the
        whole table: many paths go into one.
        """
        wanted = list(dict.fromkeys(paths))
        found: set[str] = set()
        for start in range(0, len(wanted), _PATH_CHUNK):
            chunk = wanted[start:start + _PATH_CHUNK]
            sql = (
                f"SELECT DISTINCT {group_key(self.grouping)} FROM migration_manifest "
                f"WHERE group_id <> '' AND source_path IN ({', '.join('?' * len(chunk))})"
            )
            if in_review:
                sql += " AND outcome = ''"
            found.update(row[0] for row in self._conn.execute(sql, chunk))
        return found

    def in_review(self, paths: Iterable[str], decision: str) -> list[str]:
        """Those of ``paths`` that are still in the review and hold this decision."""
        wanted = list(dict.fromkeys(paths))
        found: set[str] = set()
        for start in range(0, len(wanted), _PATH_CHUNK):
            chunk = wanted[start:start + _PATH_CHUNK]
            sql = (
                "SELECT source_path FROM migration_manifest "
                "WHERE outcome = '' AND COALESCE(user_decision, '') = ? "
                f"AND source_path IN ({', '.join('?' * len(chunk))})"
            )
            found.update(row[0] for row in self._conn.execute(sql, (decision, *chunk)))
        return [path for path in wanted if path in found]

    def group_rows(self, group_id: str) -> list[tuple[str, str, bool, bool]]:
        """``(path, decision, locked, handled)`` of the group's rows in the review."""
        sql = _GROUP_ROWS_SQL.format(key=group_key(self.grouping))
        return [
            (path, decision or "", bool(locked), bool(handled))
            for path, decision, locked, handled in self._conn.execute(sql, (group_id,))
        ]

    def set_group_handled(self, group_id: str) -> None:
        """Remember that the user decided this group.

        On every row, whatever its outcome: a file restored to the review later
        must not find its group half decided. The decision log does not record it,
        because no file's decision, lock or outcome changes.
        """
        self._conn.execute(
            _SET_GROUP_HANDLED_SQL.format(key=group_key(self.grouping)), (group_id,)
        )

    def files_not_handled(self, group_id: str) -> list[str]:
        """The files of this group that are not marked handled, whatever their outcome."""
        sql = (
            "SELECT source_path FROM migration_manifest "
            f"WHERE {group_key(self.grouping)} = ? AND group_handled = 0"
        )
        return [path for (path,) in self._conn.execute(sql, (group_id,))]

    def set_files_handled(self, paths: Iterable[str], value: bool) -> None:
        """Remember (or forget) that the user decided the groups of these files.

        By file and not by group: a decision can have been made in another way of
        grouping, and its Undo must not open what another one has answered.
        """
        wanted = list(dict.fromkeys(paths))
        for start in range(0, len(wanted), _PATH_CHUNK):
            chunk = wanted[start:start + _PATH_CHUNK]
            self._conn.execute(
                "UPDATE migration_manifest SET group_handled = ? "
                f"WHERE source_path IN ({', '.join('?' * len(chunk))})",
                (int(value), *chunk),
            )

    def transition(
        self,
        paths: Iterable[str],
        *,
        from_outcome: str,
        to_outcome: str,
        confirmed: Collection[str],
        relock: Collection[str] = (),
        unmark: Collection[str] = (),
        mark: Collection[str] = (),
    ) -> int:
        """Move rows from ``from_outcome`` to ``to_outcome``. Returns rows changed.

        Refuses first: a locked row in ``from_outcome`` that is not confirmed
        raises ``LockedRowsError``, and the transaction rolls back (BE-7: only
        locks in ``from_outcome`` count). Then the guarded UPDATE runs, one
        statement per row, with ``executed`` derived from the target outcome.
        A moved row ends unlocked unless ``relock`` names it (#1007). It keeps
        its mark, but not a delete mark when ``unmark`` names it; a row without a
        mark that ``mark`` names gets a delete mark.
        """
        batch = list(paths)
        confirmed_set = frozenset(confirmed)
        self.refuse_unconfirmed(batch, confirmed_set, outcome=from_outcome)
        if not batch:
            return 0
        executed = int(to_outcome == "deleted")
        relock_set = frozenset(relock)
        unmark_set = frozenset(unmark)
        mark_set = frozenset(mark)
        params = [
            {
                "to_outcome": to_outcome,
                "executed": executed,
                "lock_after": int(path in relock_set),
                "unmark": int(path in unmark_set),
                "mark": int(path in mark_set),
                "from_outcome": from_outcome,
                "confirmed": int(path in confirmed_set),
                "path": path,
            }
            for path in batch
        ]
        snapshot_paths(self._conn, batch, confirmed_set)
        changed = self._conn.executemany(_TRANSITION_SQL, params).rowcount
        append_changes(self._conn, self._ctx)
        return changed

    def record_deleted(self, path: str) -> None:
        """Record that Execute deleted ``path``: outcome 'deleted', lock cleared.

        Called after the file is gone, so it is a fact, not a guarded write.
        """
        snapshot_paths(self._conn, [path], ())
        self._conn.execute(_RECORD_DELETED_SQL, {"path": path})
        append_changes(self._conn, self._ctx)


class DeleteSession:
    """Execute's per-file connection (A9, design D6).

    ``row_states`` is a plain read in autocommit, so it never holds the write
    lock. ``record_deleted`` takes its own short IMMEDIATE transaction on the
    same connection. Both run around one file call.
    """

    def __init__(self, conn: sqlite3.Connection, verb: str) -> None:
        self._conn = conn
        self._verb = verb

    def row_states(self, path: str) -> list[tuple[int, str, str]]:
        """``(is_locked, outcome, user_decision)`` for every row with this
        source path."""
        return self._conn.execute(_ROW_STATE_SQL, (path,)).fetchall()

    def record_deleted(self, path: str) -> None:
        """Record a successful delete in one IMMEDIATE txn on this connection."""
        ctx = make_context(verb=self._verb)
        self._conn.execute("BEGIN IMMEDIATE")
        try:
            ensure_decision_log(self._conn)
            ManifestTxn(self._conn, ctx).record_deleted(path)
            self._conn.commit()
        except BaseException:
            # Also when the commit fails: left open, it would hold up every other write
            # to the list, such as a lock, until Execute is done.
            self._conn.rollback()
            raise


def _dismiss_in_txn(conn: sqlite3.Connection, row_ids: list[int]) -> int:
    """#821 / WP-D — the reconcile's dismissal in one IMMEDIATE transaction.

    Snapshot, the unchanged guarded UPDATE, then log only the rows it moved.
    Any failure rolls the whole txn back, so the rows stay live.
    """
    ctx = make_context(verb="reconcile_skip_directory", source="system")
    conn.execute("BEGIN IMMEDIATE")
    try:
        ensure_decision_log(conn)
        snapshot_ids(conn, row_ids)
        dismissed = conn.executemany(
            _RECONCILE_DISMISS_SQL, [(rid,) for rid in row_ids]
        ).rowcount
        append_changes(conn, ctx)
    except BaseException:
        conn.rollback()
        raise
    conn.commit()
    return dismissed


class ManifestRepository:
    """Read all manifest rows; write user decisions back."""

    # ------------------------------------------------------------------ schema

    def ensure_schema(self, manifest_path: str) -> None:
        """Run the lazy ALTER TABLE migrations on the manifest at
        ``manifest_path``. Idempotent — every ALTER is wrapped in a
        try/except that silently skips columns that already exist.

        Callers that write to columns added by the migration list
        (e.g. ``is_locked``, ``score``, ``user_decision``) MUST call
        this first when the manifest may have been produced by a
        scanner that doesn't know about those columns. ``load()`` calls
        it automatically; a writer that does not go through ``load()``
        must call it explicitly, because ``scanner.manifest.write_manifest``
        writes only the original DDL and the migrated columns are added on
        first read.

        Order matters: the additive ADD-COLUMN migrations run FIRST so
        every modern column exists, THEN the #433 drop-move structural
        migration rebuilds the table without ``dest_path`` and converts
        legacy ``action='MOVE'`` rows to '' (undecided). Running the
        drop AFTER the adds guarantees the copy SELECT finds every
        surviving column on the old table.
        """
        _guard_no_open_txn(manifest_path)
        path = Path(manifest_path)
        if not path.exists():
            raise FileNotFoundError(f"Manifest not found: {manifest_path}")
        conn = _connect(manifest_path)
        try:
            migrate_manifest_schema(conn)
        finally:
            conn.close()

    @contextmanager
    def write_txn(
        self, manifest_path: str, *, verb: str, source: str = "user"
    ) -> Iterator[ManifestTxn]:
        """Open one IMMEDIATE transaction on the manifest (A3, design 2.3).

        ``ensure_schema`` runs first (auto-migrate, BE-18); then one connection
        takes the write lock with BEGIN IMMEDIATE. Commit on normal exit,
        rollback on any exception. Until exit, this thread may not load or
        migrate the same manifest: such a call raises at once (2.4).

        ``verb`` names the write in the decision log (WP-D) and is required, so
        a new caller cannot write unlogged by omission. It is checked before
        anything touches the file.
        """
        ctx = make_context(verb=verb, source=source)
        self.ensure_schema(manifest_path)
        key = _txn_key(manifest_path)
        conn = _connect(manifest_path)
        conn.isolation_level = None  # BEGIN is issued explicitly below
        _open_txn_paths().add(key)
        try:
            conn.execute("BEGIN IMMEDIATE")
            try:
                ensure_decision_log(conn)
                yield ManifestTxn(conn, ctx)
            except BaseException:
                conn.rollback()
                raise
            conn.commit()
        finally:
            _open_txn_paths().discard(key)
            conn.close()

    @contextmanager
    def delete_session(
        self, manifest_path: str, *, verb: str
    ) -> Iterator[DeleteSession]:
        """Open one autocommit connection for Execute's per-file loop (A9).

        Each row is re-checked with a plain read before its file call, and the
        outcome is written on this same connection afterwards. No transaction
        is open between those steps, so a PATCH is never held up by the read.
        ``verb`` is the decision-log verb for each recorded delete.
        """
        make_context(verb=verb)  # validate before the file is touched
        self.ensure_schema(manifest_path)
        conn = _connect(manifest_path)
        conn.isolation_level = None  # autocommit reads; BEGIN is explicit
        try:
            yield DeleteSession(conn, verb)
        finally:
            conn.close()

    def decision_log(
        self,
        manifest_path: str,
        *,
        source_path: str | None = None,
        limit: int = 500,
    ) -> list[DecisionLogEntry]:
        """Newest-first decision-log entries, optionally for one source_path (WP-D).

        Reads only: the table is created on first use, so an older manifest
        answers with an empty list.
        """
        if not 1 <= limit <= 10000:
            raise ValueError(f"limit must be between 1 and 10000, got {limit}")
        _guard_no_open_txn(manifest_path)
        self.ensure_schema(manifest_path)
        conn = _connect(manifest_path)
        try:
            return read_decision_log(conn, source_path=source_path, limit=limit)
        finally:
            conn.close()

    # --------------------------------------------------------- reconcile

    def reconcile_skip_directory_rows(self, manifest_path: str) -> int:
        """#821 — dismiss rows sitting under a walker skip directory.

        The walker has refused to index anything under ``$RECYCLE.BIN`` /
        ``System Volume Information`` / ``.Trashes`` / ``#recycle`` since
        #482, but that only stops NEW rows. A manifest built before the
        skip landed keeps its recycle-bin rows live: scored, groupable,
        selectable as a group's keeper, and offered as delete targets that
        ``send2trash`` then refuses (WinError -2147024809). Nothing
        reconciles them, because a rescan does not merge — it replaces the
        whole manifest file (``scanner.manifest.write_manifest`` writes a
        temp DB and ``os.replace``s it), so the only way to reach an
        existing row is here, when the manifest is opened.

        Idempotent: only rows with ``outcome=''`` are considered, and they
        leave with ``outcome='ignored'``, so a second open finds nothing to
        do. Re-derived from the walker's own rule
        (``scanner.media.SKIP_DIRECTORIES``) on every open rather
        than frozen into a one-off migration, so a prefix added later is
        applied to manifests that were opened before it existed.

        **Fail-soft.** This is housekeeping the
        user did not ask for, running inside someone else's ``load()``; a
        read-only manifest (or any other write failure) must not turn an
        openable manifest into an unopenable one. The write is delegated to
        :meth:`_dismiss_skipped_paths`, which logs a WARNING and returns 0
        rather than raising — the stale rows simply stay live for that open,
        which is exactly the pre-#821 behaviour.

        **A group holding a locked row is left whole (#982).** A lock means
        "don't touch this row"; this write has no user action behind it. Every
        group that contains a locked row is skipped entirely, so no row of it
        is dismissed, and the group stays visible in review. The open's log
        line counts the skip-directory rows left in place.

        Returns:
            The number of rows actually dismissed by this call — 0 on a
            clean manifest, on an already-reconciled one, and when the
            write could not be performed. Locked rows left in place are
            not in this count; they are logged.
        """
        from scanner.walker import has_skip_directory_ancestor

        _guard_no_open_txn(manifest_path)
        self.ensure_schema(manifest_path)
        conn = _connect(manifest_path)
        try:
            # The SQL only narrows: it also finds a file NAMED "#recycle.jpg".
            skipped = [
                (row_id, is_locked, group_id)
                for row_id, source_path, is_locked, group_id in conn.execute(
                    _SKIP_CANDIDATES_SQL, [f"%{name}%" for name in SKIP_DIRECTORIES]
                )
                if has_skip_directory_ancestor(source_path)
            ]
            # #982 — the group is the unit. A group holding a locked row is left
            # whole: dismissing a partner would leave one member, and the load's
            # orphan-skip would then hide the locked row from review.
            locked_groups = (
                {row[0] for row in conn.execute(_LOCKED_GROUPS_SQL)} if skipped else set()
            )
        finally:
            conn.close()

        row_ids = [
            row_id for row_id, is_locked, group_id in skipped
            if not is_locked and group_id not in locked_groups
        ]
        left = len(skipped) - len(row_ids)
        if left:
            logger.info(
                "Left {} skip-directory row(s) in review (locked, or in a "
                "group with a locked row; not dismissed) in {}",
                left,
                manifest_path,
            )
        return self._dismiss_skipped_rows(manifest_path, row_ids)

    def _dismiss_skipped_rows(
        self, manifest_path: str, row_ids: list[int]
    ) -> int:
        """Write ``outcome='ignored'`` for ``row_ids``, guarded + fail-soft.

        Split out of :meth:`reconcile_skip_directory_rows` for two reasons
        that are both testable in isolation:

          * the guard — ``row_ids`` was read on a connection that is
            already closed, so each row is re-checked for ``outcome = ''``
            inside the UPDATE itself (``_RECONCILE_DISMISS_SQL``). A row
            that an execute batch finalised as ``deleted`` in that window
            keeps its outcome and its ``executed=1``; only still-in-review
            rows move.
          * the fail-soft — every ``sqlite3.Error`` is logged as a WARNING
            naming the manifest and how many rows could not be dismissed,
            and 0 is returned. A read-only manifest still opens.

        ``executed`` is written as 0 alongside, matching
        the ``ignored`` mapping that ``ManifestTxn.transition`` uses, so the
        redundant cross-check stays coherent. (Measured on the author's live
        manifest: 0 rows carry ``executed=1`` with ``outcome=''``, so no
        legacy pre-#584 state is lost by writing it.)

        Returns:
            Rows actually modified (``cursor.rowcount`` over the batch).
        """
        if not row_ids:
            return 0
        try:
            conn = _connect(manifest_path)
            try:
                conn.isolation_level = None  # BEGIN is issued explicitly
                dismissed = _dismiss_in_txn(conn, row_ids)
            finally:
                conn.close()
        except sqlite3.Error as exc:
            # Housekeeping must never break the open that triggered it.
            logger.warning(
                "Could not dismiss {} skip-directory row(s) in {}: {!r} — "
                "they stay in review for this session",
                len(row_ids),
                manifest_path,
                exc,
            )
            return 0
        if dismissed:
            logger.info(
                "Dismissed {} row(s) under a skip directory "
                "(recycle bin / system folder) in {}",
                dismissed,
                manifest_path,
            )
        return dismissed

    # ------------------------------------------------------------------ load

    def review_state(self, manifest_path: str) -> list[tuple[str, str, str, bool, bool]]:
        """``(path, group, decision, locked, handled)`` of every row :meth:`load` gives.

        What a decision write can change, for a caller that has just loaded the
        rest and does not want to build every record again.
        """
        conn = _connect(manifest_path)
        try:
            sql = _REVIEW_STATE_SQL.format(key=group_key(read_grouping(conn)))
            rows = conn.execute(sql).fetchall()
        finally:
            conn.close()
        shown = _shown_groups(_Row(row[1], row[2], row[3], row) for row in rows)
        return [
            (path, key, decision or "", bool(locked), bool(handled))
            for _, part in shown
            for path, _, key, decision, locked, handled in part
        ]

    def grouping(self, manifest_path: str) -> str:
        """The way of grouping in use."""
        conn = _connect(manifest_path)
        try:
            return read_grouping(conn)
        finally:
            conn.close()

    def set_grouping(self, manifest_path: str, way: str) -> None:
        """Group the list in another way from now on. No row changes: no mark, no lock,
        no handled group. So it is no decision, and the decision log does not have it."""
        _guard_no_open_txn(manifest_path)
        conn = _connect(manifest_path)
        try:
            with conn:
                write_grouping(conn, way)
        finally:
            conn.close()

    def load(self, manifest_path: str, grouping: str | None = None) -> Iterator[PhotoRecord]:
        """Yield PhotoRecords for every row in a similarity group (group_id IS NOT NULL).

        Rows are grouped in the way ``grouping`` says, or else in the one the list
        uses (infrastructure/list_settings.py); each group is assigned a sequential
        group_number. A marked file that this way leaves alone comes too, with a
        number below zero of its own: see _shown_groups.
        Only rows with outcome='' (in-review) are considered —
        the WHERE clause in _LOAD_ALL_SQL is the single visibility predicate.
        Rows under a walker skip directory are dismissed to
        outcome='ignored' first, so they never reach the grouping below
        (#821 — see reconcile_skip_directory_rows).
        Groups that end up with only one surviving member are skipped.
        Singleton rows (group_id IS NULL) are not yielded — the UI focuses
        on files that need review.

        The orphan-skip (len(db_rows) < 2) must stay in Python: it is a
        post-grouping survivor count — no per-row SQL WHERE can express it.

        Ordering within a group: any action that renders as "Ref" in the
        tree (KEEP / MOVE / UNDATED / unset) → EXACT → REVIEW_DUPLICATE.
        Reference / primary file sits at the top so users scanning a group
        top-down see the "winner" first, then strongest match (#55, #76).
        """
        path = Path(manifest_path)
        if not path.exists():
            raise FileNotFoundError(f"Manifest not found: {manifest_path}")

        # Auto-migrate: add any missing columns. Idempotent — see
        # ensure_schema() docstring for the contract.
        self.ensure_schema(manifest_path)
        # #821 — dismiss recycle-bin / system-folder rows left behind by a
        # pre-#482 scan before they are grouped. Runs on EVERY load(), not
        # once per manifest open: that is affordable because the pass is one
        # SELECT with no filesystem access (0.04 s for 40,000 rows), and it
        # writes nothing on an already-reconciled manifest, which is the
        # steady state after the first open. Do NOT add caching: a cache
        # would have to be invalidated by every writer of `outcome`,
        # including the execute routes in another thread. It stays out of
        # ensure_schema(), which the execute write path calls per batch (and
        # per deleted FILE in execute_service.py), where a full-table pass
        # would be per-row I/O.
        # Fail-soft: a write failure logs a WARNING and leaves the rows.
        self.reconcile_skip_directory_rows(manifest_path)
        conn = _connect(manifest_path)
        try:
            all_rows = conn.execute(_load_sql(grouping or read_grouping(conn))).fetchall()
            skipped_photos = _live_photos(conn.execute(_SKIPPED_LIVE_SQL))
            two_shots = read_two_shots(conn)
        finally:
            conn.close()

        # WHERE outcome='' already excludes ignored/deleted rows. The orphan-skip
        # must remain in Python (post-grouping survivor count).
        yield from _records(all_rows, skipped_photos, two_shots)

    def regrouped(self, manifest_path: str, way: str) -> Regrouped:
        """What of :meth:`load` is different in another way of grouping.

        Few groups are (739 of 7,440 in one real library), so a window that shows the
        list needs only these, and has them in a fraction of the time.

        Raises ValueError when no way has this name.
        """
        if way not in GROUPING_WAYS:
            raise ValueError(f"Unknown way of grouping {way!r}. Known: {GROUPING_WAYS}")
        conn = _connect(manifest_path)
        try:
            sql = _GROUP_KEYS_SQL.format(key=group_key(way), parts=group_key(LOOK_ALIKES))
            rows = conn.execute(sql).fetchall()
            parts: dict[str, set[str]] = defaultdict(set)
            # One part can be all that is left of a group, and still have its own numbers.
            split: set[str] = set()
            for _, wide, _, _, part, has_own_number in rows:
                parts[wide].add(part)
                if has_own_number or len(parts[wide]) > 1:
                    split.add(wide)
            numbers: list[int] = []
            total_groups = total_files = 0
            keys = (_Row(row[1], row[2], row[3], row) for row in rows)
            for is_listed, group in _shown_groups(keys):
                if not is_listed:
                    continue
                total_groups += 1
                total_files += len(group)
                if group[0][1] in split:
                    numbers.append(total_groups)
            full: list[tuple] = []
            names = sorted(split)
            for start in range(0, len(names), _PATH_CHUNK):
                some = names[start : start + _PATH_CHUNK]
                only = f"AND group_id IN ({', '.join('?' * len(some))})"
                full += conn.execute(_load_sql(way, only), some).fetchall()
            skipped_photos = _live_photos(conn.execute(_SKIPPED_LIVE_SQL))
            two_shots = read_two_shots(conn)
        finally:
            conn.close()
        records = list(_records(full, skipped_photos, two_shots, iter(numbers)))
        replaced = [row[0] for row in rows if row[1] in split]
        return Regrouped(records, replaced, total_groups, total_files)

    def batch_update_lock_state(
        self, manifest_path: str, lock_states: dict[str, bool], *, verb: str
    ) -> None:
        """Update is_locked for multiple rows in a single transaction.

        Lock state lives on its own column so it persists independently of
        ``user_decision`` (locking pins the current decision; the two are
        orthogonal at the schema level — see photo-manager#164). Runs through
        ``write_txn`` so the change is logged under ``verb`` (WP-D).
        """
        if not lock_states:
            return
        with self.write_txn(manifest_path, verb=verb) as tx:
            tx.set_locks(lock_states)

    def rescore(
        self,
        manifest_path: str,
        weights: "dict[str, float] | None" = None,
    ) -> int:
        """Recompute composite scores from cached raw signals (#187).

        Reads every grouped row's scoring-relevant columns
        (``pixel_width/height``, ``file_size_bytes``, ``shot_date``,
        ``mtime``, ``exif_tag_count``, ``gps_present``, ``xmp_derived``,
        ``content_identifier``, ``content_group_id``, plus ``source_path`` and
        ``group_id``), runs
        the scorer in
        memory, and writes the new ``score`` values back with a single
        batched UPDATE.

        **No file I/O.** No exiftool subprocess, no Pillow open. Use
        when the user changes ``scoring.weights`` in settings.json —
        avoids a full re-scan, which on a NAS library can take 10+ min.

        Returns the count of rows whose score was written. Isolated rows
        (``group_id IS NULL``) are skipped — they have no peers to score
        against. Live Photo MOV passengers receive score=NULL by the
        scorer's own rule and that NULL is written back.

        The scan ranks a file that holds more of what people wrote first among equal
        pictures (``core.services.auto_select.prefer_what_people_wrote``). That needs the
        fingerprints, which the list does not have, so this forgets it.
        """
        from collections import defaultdict
        from scanner.dedup import ManifestRow
        from scanner.scoring import DEFAULT_WEIGHTS, score_group, validate_weights

        if weights is None:
            weights = DEFAULT_WEIGHTS
        validate_weights(weights)

        # Load only the columns the scorer reads — keeps the in-memory
        # rebuild cheap. ``ManifestRow`` requires source_label, action,
        # source_hash, phash, hamming_distance, duplicate_of, reason —
        # those don't affect scoring but the dataclass demands them, so
        # we fill placeholders.
        conn = _connect(manifest_path)
        try:
            rows_data = conn.execute(
                """
                SELECT source_path, action, group_id,
                       pixel_width, pixel_height, file_size_bytes,
                       shot_date, mtime,
                       exif_tag_count, gps_present, xmp_derived,
                       content_identifier, content_group_id
                FROM   migration_manifest
                WHERE  group_id IS NOT NULL
                """
            ).fetchall()
        finally:
            conn.close()

        rows = [
            ManifestRow(
                source_path=r[0],
                source_label="",           # placeholder — not used by scorer
                action=r[1],
                source_hash="",            # placeholder
                phash=None,
                hamming_distance=None,
                duplicate_of=None,
                reason="",
                pixel_width=r[3],
                pixel_height=r[4],
                file_size_bytes=r[5],
                shot_date=r[6],
                mtime=r[7],
                group_id=r[2],
                exif_tag_count=r[8],
                gps_present=bool(r[9]),
                xmp_derived=bool(r[10]),
                content_identifier=r[11],  # the Live passenger rule reads it
                content_group_id=r[12],  # sizes are compared per picture
            )
            for r in rows_data
        ]

        # Group by group_id, score each group, collect (score, path) tuples
        # for the batch UPDATE.
        groups: dict[str, list[ManifestRow]] = defaultdict(list)
        for row in rows:
            groups[row.group_id].append(row)

        updates: list[tuple] = []
        for group_rows in groups.values():
            scores = score_group(group_rows, weights)
            for row in group_rows:
                updates.append((scores[row.source_path], row.source_path))

        if not updates:
            return 0

        conn = _connect(manifest_path)
        try:
            conn.executemany(
                "UPDATE migration_manifest SET score = ? WHERE source_path = ?",
                updates,
            )
            conn.commit()
        finally:
            conn.close()
        logger.info("Rescored {} rows in {}", len(updates), manifest_path)
        return len(updates)
