"""Tests for infrastructure/manifest_repository.py."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from infrastructure.manifest_repository import ManifestRepository
from core.models import PhotoGroup, PhotoRecord


_DDL = """
CREATE TABLE migration_manifest (
    id               INTEGER PRIMARY KEY,
    source_path      TEXT NOT NULL,
    source_label     TEXT NOT NULL,
    action           TEXT NOT NULL,
    source_hash      TEXT,
    phash            TEXT,
    hamming_distance INTEGER,
    group_id         TEXT,
    reason           TEXT,
    executed         INTEGER NOT NULL DEFAULT 0,
    user_decision    TEXT    NOT NULL DEFAULT ''
);
"""

_DDL_WITH_METADATA = """
CREATE TABLE migration_manifest (
    id               INTEGER PRIMARY KEY,
    source_path      TEXT NOT NULL,
    source_label     TEXT NOT NULL,
    action           TEXT NOT NULL,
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
    mtime            TEXT
);
"""

_DDL_NO_USER_DECISION = """
CREATE TABLE migration_manifest (
    id               INTEGER PRIMARY KEY,
    source_path      TEXT NOT NULL,
    source_label     TEXT NOT NULL,
    action           TEXT NOT NULL,
    source_hash      TEXT,
    phash            TEXT,
    hamming_distance INTEGER,
    group_id         TEXT,
    reason           TEXT,
    executed         INTEGER NOT NULL DEFAULT 0
);
"""


def _make_manifest(tmp_path: Path, rows: list[dict], ddl: str = _DDL) -> Path:
    db = tmp_path / "manifest.sqlite"
    with sqlite3.connect(db) as conn:
        conn.executescript(ddl)
        for r in rows:
            cols = list(r.keys())
            placeholders = ", ".join(f":{c}" for c in cols)
            col_list = ", ".join(cols)
            conn.execute(
                f"INSERT INTO migration_manifest ({col_list}) VALUES ({placeholders})",
                r,
            )
        conn.commit()
    return db


def _row(overrides: dict) -> dict:
    """Create a REVIEW_DUPLICATE row defaulting to group_id='/group/a'."""
    base = {
        "source_path": "/source/a.jpg",
        "source_label": "jdrive",
        "action": "REVIEW_DUPLICATE",
        "hamming_distance": 5,
        "group_id": "/group/a",
        "reason": "near-duplicate (hamming=5)",
        "executed": 0,
        "user_decision": "",
    }
    return {**base, **overrides}


def _ref_row(overrides: dict = {}) -> dict:
    """Create a companion undecided ("") row that shares the same default
    group_id (#433 — was a MOVE row)."""
    base = {
        "source_path": "/reference/a.jpg",
        "source_label": "takeout",
        "action": "",
        "hamming_distance": None,
        "group_id": "/group/a",
        "reason": "unique",
        "executed": 0,
        "user_decision": "",
    }
    return {**base, **overrides}


def _make_jpeg(path: Path) -> None:
    from PIL import Image
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (16, 16), (128, 64, 32)).save(path, "JPEG")


class TestManifestRepositoryLoad:
    def test_raises_on_missing_manifest(self, tmp_path):
        with pytest.raises(FileNotFoundError):
            list(ManifestRepository().load(str(tmp_path / "missing.sqlite")))

    def test_returns_two_records_per_pair(self, tmp_path):
        cand = tmp_path / "jdrive" / "a.jpg"
        ref = tmp_path / "takeout" / "a.jpg"
        _make_jpeg(cand)
        _make_jpeg(ref)

        gid = "/group/a"
        db = _make_manifest(tmp_path, [
            _row({"source_path": str(cand), "group_id": gid}),
            _ref_row({"source_path": str(ref), "group_id": gid}),
        ])
        records = list(ManifestRepository().load(str(db)))
        assert len(records) == 2

    def test_candidate_not_pre_marked(self, tmp_path):
        cand = tmp_path / "jdrive" / "a.jpg"
        ref = tmp_path / "takeout" / "a.jpg"
        _make_jpeg(cand)
        _make_jpeg(ref)

        gid = "/group/a"
        db = _make_manifest(tmp_path, [
            _row({"source_path": str(cand), "group_id": gid}),
            _ref_row({"source_path": str(ref), "group_id": gid}),
        ])
        records = {r.file_path: r for r in ManifestRepository().load(str(db))}
        assert records[str(cand)].is_mark is False
        assert records[str(cand)].is_locked is False

    def test_reference_not_locked(self, tmp_path):
        cand = tmp_path / "jdrive" / "a.jpg"
        ref = tmp_path / "takeout" / "a.jpg"
        _make_jpeg(cand)
        _make_jpeg(ref)

        gid = "/group/a"
        db = _make_manifest(tmp_path, [
            _row({"source_path": str(cand), "group_id": gid}),
            _ref_row({"source_path": str(ref), "group_id": gid}),
        ])
        records = {r.file_path: r for r in ManifestRepository().load(str(db))}
        assert records[str(ref)].is_locked is False
        assert records[str(ref)].is_mark is False

    def test_same_group_number_for_pair(self, tmp_path):
        cand = tmp_path / "jdrive" / "a.jpg"
        ref = tmp_path / "takeout" / "a.jpg"
        _make_jpeg(cand)
        _make_jpeg(ref)

        gid = "/group/a"
        db = _make_manifest(tmp_path, [
            _row({"source_path": str(cand), "group_id": gid}),
            _ref_row({"source_path": str(ref), "group_id": gid}),
        ])
        records = list(ManifestRepository().load(str(db)))
        group_numbers = {r.group_number for r in records}
        assert len(group_numbers) == 1  # both in same group

    def test_yields_row_for_missing_source_file(self, tmp_path):
        """load() yields rows even when the source file does not exist on disk.

        The existence check was moved to execute time (ExecuteActionDialog._delete_file)
        so that opening a manifest on a NAS doesn't require 40 K stat() round-trips.
        Missing files are reported to the user only when they click Execute.
        """
        ref = tmp_path / "takeout" / "a.jpg"
        _make_jpeg(ref)

        gid = "/group/a"
        db = _make_manifest(tmp_path, [
            _row({"source_path": str(tmp_path / "missing.jpg"), "group_id": gid}),
            _ref_row({"source_path": str(ref), "group_id": gid}),
        ])
        # Missing candidate is now yielded — no existence check at load time
        records = list(ManifestRepository().load(str(db)))
        paths = {r.file_path for r in records}
        assert str(tmp_path / "missing.jpg") in paths

    def test_singleton_move_not_yielded(self, tmp_path):
        """Undecided ("") rows with no group_id are singletons — not shown in
        the review UI (#433 — these were MOVE rows)."""
        f = tmp_path / "photo.jpg"
        _make_jpeg(f)
        db = _make_manifest(tmp_path, [
            _row({"source_path": str(f), "action": "", "group_id": None, "hamming_distance": None}),
        ])
        records = list(ManifestRepository().load(str(db)))
        assert len(records) == 0

    def test_singleton_keep_not_yielded(self, tmp_path):
        """KEEP rows with no group_id are not shown in the review UI."""
        f = tmp_path / "keep.jpg"
        _make_jpeg(f)
        db = _make_manifest(tmp_path, [
            _row({"source_path": str(f), "action": "KEEP", "group_id": None, "hamming_distance": None}),
        ])
        records = list(ManifestRepository().load(str(db)))
        assert len(records) == 0

    def test_singleton_undated_not_yielded(self, tmp_path):
        """UNDATED rows with no group_id are not shown in the review UI."""
        f = tmp_path / "undated.jpg"
        _make_jpeg(f)
        db = _make_manifest(tmp_path, [
            _row({"source_path": str(f), "action": "UNDATED", "group_id": None, "hamming_distance": None}),
        ])
        records = list(ManifestRepository().load(str(db)))
        assert len(records) == 0

    def test_exact_row_yields_pair(self, tmp_path):
        cand = tmp_path / "jdrive" / "a.jpg"
        ref = tmp_path / "takeout" / "a.jpg"
        _make_jpeg(cand)
        _make_jpeg(ref)
        gid = "/group/a"
        db = _make_manifest(tmp_path, [
            _row({"source_path": str(cand), "action": "EXACT", "group_id": gid}),
            _ref_row({"source_path": str(ref), "group_id": gid}),
        ])
        records = list(ManifestRepository().load(str(db)))
        assert len(records) == 2
        by_path = {r.file_path: r for r in records}
        assert by_path[str(cand)].is_mark is False
        assert by_path[str(ref)].is_locked is False

    def test_each_group_member_appears_exactly_once(self, tmp_path):
        """Each file in a group must be yielded exactly once — no duplicates."""
        cand = tmp_path / "jdrive" / "a.jpg"
        ref = tmp_path / "takeout" / "a.jpg"
        _make_jpeg(cand)
        _make_jpeg(ref)
        gid = "/group/a"
        db = _make_manifest(tmp_path, [
            _row({"source_path": str(cand), "group_id": gid}),
            _ref_row({"source_path": str(ref), "group_id": gid}),
        ])
        records = list(ManifestRepository().load(str(db)))
        paths = [r.file_path for r in records]
        assert len(paths) == len(set(paths))  # no duplicates

    def test_action_field_set_on_record(self, tmp_path):
        cand = tmp_path / "jdrive" / "a.jpg"
        ref = tmp_path / "takeout" / "a.jpg"
        _make_jpeg(cand)
        _make_jpeg(ref)
        gid = "/group/a"
        db = _make_manifest(tmp_path, [
            _row({"source_path": str(cand), "group_id": gid}),
            _ref_row({"source_path": str(ref), "group_id": gid}),
        ])
        records = {r.file_path: r for r in ManifestRepository().load(str(db))}
        assert records[str(cand)].action == "REVIEW_DUPLICATE"
        assert records[str(ref)].action == ""   # each member keeps its own action

    def test_user_decision_defaults_to_empty_string(self, tmp_path):
        cand = tmp_path / "jdrive" / "a.jpg"
        ref = tmp_path / "takeout" / "a.jpg"
        _make_jpeg(cand)
        _make_jpeg(ref)
        gid = "/group/a"
        db = _make_manifest(tmp_path, [
            _row({"source_path": str(cand), "group_id": gid}),
            _ref_row({"source_path": str(ref), "group_id": gid}),
        ])
        records = {r.file_path: r for r in ManifestRepository().load(str(db))}
        assert records[str(cand)].user_decision == ""
        assert records[str(ref)].user_decision == ""

    def test_user_decision_preserved_on_load(self, tmp_path):
        cand = tmp_path / "jdrive" / "a.jpg"
        ref = tmp_path / "takeout" / "a.jpg"
        _make_jpeg(cand)
        _make_jpeg(ref)
        gid = "/group/a"
        db = _make_manifest(tmp_path, [
            _row({
                "source_path": str(cand),
                "action": "REVIEW_DUPLICATE",
                "group_id": gid,
                "hamming_distance": 3,
                "user_decision": "delete",
            }),
            _ref_row({"source_path": str(ref), "group_id": gid}),
        ])
        records = {r.file_path: r for r in ManifestRepository().load(str(db))}
        assert records[str(cand)].user_decision == "delete"

    def test_user_decision_missing_column_migrated(self, tmp_path):
        """Older DBs without user_decision column are migrated automatically."""
        cand = tmp_path / "jdrive" / "a.jpg"
        ref = tmp_path / "takeout" / "a.jpg"
        _make_jpeg(cand)
        _make_jpeg(ref)
        gid = "/group/a"
        db = _make_manifest(tmp_path, [
            {
                "source_path": str(cand),
                "source_label": "jdrive",
                "action": "REVIEW_DUPLICATE",
                "hamming_distance": 3,
                "group_id": gid,
                "reason": "near-dup",
                "executed": 0,
            },
            {
                "source_path": str(ref),
                "source_label": "takeout",
                "action": "",
                "hamming_distance": None,
                "group_id": gid,
                "reason": "unique",
                "executed": 0,
            },
        ], ddl=_DDL_NO_USER_DECISION)
        records = list(ManifestRepository().load(str(db)))
        assert len(records) == 2
        assert all(r.user_decision == "" for r in records)


class TestMigrateSchemaErrorHandling:
    """migrate_manifest_schema swallows ONLY the duplicate-column idempotency
    case; any other OperationalError (missing table, locked DB, IO failure)
    propagates so a real migration failure is not silently masked (#797)."""

    def test_idempotent_when_columns_already_exist(self, tmp_path):
        """Re-running migration on an already-migrated DB is a no-op — every
        ADD COLUMN raises 'duplicate column name', which must be swallowed."""
        from infrastructure.manifest_repository import migrate_manifest_schema

        db = _make_manifest(tmp_path, [])  # fully-migrated schema
        conn = sqlite3.connect(str(db))
        try:
            # Runs against a table that already has every column — exercises
            # the duplicate-column skip path for all of _MIGRATIONS.
            migrate_manifest_schema(conn)  # must NOT raise
            migrate_manifest_schema(conn)  # still a no-op on a second pass
        finally:
            conn.close()

    def test_non_duplicate_error_propagates(self, tmp_path):
        """An ALTER failure that is NOT 'column already exists' (here: the
        migration_manifest table does not exist) must propagate, not be
        swallowed as if the column merely pre-existed."""
        from infrastructure.manifest_repository import migrate_manifest_schema

        conn = sqlite3.connect(str(tmp_path / "no_table.db"))  # empty DB
        try:
            with pytest.raises(sqlite3.OperationalError, match="no such table"):
                migrate_manifest_schema(conn)
        finally:
            conn.close()


# The complete canonical schema as it stood immediately BEFORE #820 — the
# post-#584 `scanner.manifest._DDL` plus the `is_locked` / `outcome` columns
# the additive migrations had already added. This is what is on every user's
# disk today, so it is what the new migration has to open.
_DDL_PRE_820 = """
CREATE TABLE migration_manifest (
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
    is_locked        INTEGER NOT NULL DEFAULT 0,
    outcome          TEXT    NOT NULL DEFAULT ''
);
"""


class TestSubsecTimeOriginalMigration:
    """#820 — the two new columns land on a manifest that predates them.

    A user's existing `migration_manifest.sqlite` must keep opening, keep
    every stored value, and report NULL for the new columns until a re-scan
    fills them. A failure here is not a test failure, it is "the app can no
    longer open the library you already scanned".
    """

    def _pre_820_db(self, tmp_path: Path) -> Path:
        return _make_manifest(
            tmp_path,
            [
                {
                    "source_path": "/legacy/a.jpg",
                    "source_label": "jdrive",
                    "action": "REVIEW_DUPLICATE",
                    "hamming_distance": 3,
                    "group_id": "/group/a",
                    "reason": "near-dup",
                    "executed": 0,
                    "user_decision": "delete",
                    "shot_date": "2024-06-27T21:34:03",
                    "score": 0.42,
                }
            ],
            ddl=_DDL_PRE_820,
        )

    def test_subsec_columns_added_to_pre_820_manifest(self, tmp_path):
        db = self._pre_820_db(tmp_path)
        ManifestRepository().ensure_schema(str(db))
        with sqlite3.connect(str(db)) as conn:
            cols = {r[1] for r in conn.execute("PRAGMA table_info(migration_manifest)")}
        assert "subsec_time_original" in cols
        assert "offset_time_original" in cols

    def test_subsec_pre_820_rows_read_back_null(self, tmp_path):
        """No DEFAULT on the ADD COLUMN, so the stored rows genuinely say
        "unknown" rather than pretending to a sub-second of ''/0 that would
        sort ahead of every real value."""
        db = self._pre_820_db(tmp_path)
        ManifestRepository().ensure_schema(str(db))
        with sqlite3.connect(str(db)) as conn:
            row = conn.execute(
                "SELECT subsec_time_original, offset_time_original, "
                "       shot_date, user_decision, score "
                "FROM migration_manifest WHERE source_path = '/legacy/a.jpg'"
            ).fetchone()
        assert row[0] is None
        assert row[1] is None
        # And the migration disturbed nothing that was already there.
        assert row[2] == "2024-06-27T21:34:03"
        assert row[3] == "delete"
        assert row[4] == pytest.approx(0.42)

    def test_subsec_value_round_trips_after_migration(self, tmp_path):
        """Leading zero survives storage: "087" must not come back as 87."""
        db = self._pre_820_db(tmp_path)
        ManifestRepository().ensure_schema(str(db))
        with sqlite3.connect(str(db)) as conn:
            conn.execute(
                "INSERT INTO migration_manifest "
                "(source_path, source_label, action, subsec_time_original,"
                " offset_time_original) VALUES (?, ?, ?, ?, ?)",
                ("/new/b.jpg", "jdrive", "", "087", "+09:00"),
            )
            conn.commit()
            row = conn.execute(
                "SELECT subsec_time_original, offset_time_original "
                "FROM migration_manifest WHERE source_path = '/new/b.jpg'"
            ).fetchone()
        assert row == ("087", "+09:00")

    def test_subsec_columns_survive_the_drop_move_rebuild(self, tmp_path):
        """The #433 copy-table dance rebuilds the whole table from a
        hardcoded DDL and copies only the columns named in
        ``_POST_DROP_COLUMNS``. A column added to ``_MIGRATIONS`` but
        forgotten there is created by the ALTER and then dropped again on
        the very next open — silently, on exactly the oldest manifests.

        The fixture row carries REAL sub-second values, not NULLs, because
        the two halves of the bug are separable and only one of them is a
        missing column: forgetting the name in the rebuild's ``CREATE TABLE``
        drops the column, while forgetting it in ``_POST_DROP_COLUMNS``
        keeps the column and silently drops every VALUE in it. A NULL
        fixture passes that second case, so it would certify half a guard.
        """
        ddl_with_dest_path = _DDL_PRE_820.replace(
            "outcome          TEXT    NOT NULL DEFAULT ''",
            "outcome          TEXT    NOT NULL DEFAULT '',\n    dest_path        TEXT",
        )
        db = _make_manifest(
            tmp_path,
            [
                {
                    "source_path": "/legacy/c.jpg",
                    "source_label": "jdrive",
                    "action": "MOVE",
                    "hamming_distance": None,
                    "group_id": "/group/c",
                    "reason": "legacy",
                    "executed": 0,
                    "user_decision": "",
                }
            ],
            ddl=ddl_with_dest_path,
        )
        # Populate the new columns BEFORE the rebuild: they don't exist on
        # the dest_path-era schema, so the ALTER has to run first. This is
        # the state a user reaches by opening an ancient manifest once
        # (columns added, values written by a re-scan) and then opening it
        # again — the second open is what runs the dance.
        conn = sqlite3.connect(str(db))
        try:
            for col in ("subsec_time_original", "offset_time_original"):
                conn.execute(
                    f"ALTER TABLE migration_manifest ADD COLUMN {col} TEXT"
                )
            conn.execute(
                "UPDATE migration_manifest "
                "SET subsec_time_original = ?, offset_time_original = ? "
                "WHERE source_path = ?",
                ("087", "+09:00", "/legacy/c.jpg"),
            )
            conn.commit()
        finally:
            conn.close()

        ManifestRepository().ensure_schema(str(db))

        with sqlite3.connect(str(db)) as conn:
            cols = {r[1] for r in conn.execute("PRAGMA table_info(migration_manifest)")}
            row = conn.execute(
                "SELECT action, subsec_time_original, offset_time_original "
                "FROM migration_manifest WHERE source_path = '/legacy/c.jpg'"
            ).fetchone()
        assert "dest_path" not in cols          # the dance really ran
        assert row[0] == ""                     # …and did its MOVE→'' work
        assert "subsec_time_original" in cols   # …without eating the columns
        assert "offset_time_original" in cols
        # …and without eating their CONTENTS — this is the half a NULL
        # fixture cannot see, and the half _POST_DROP_COLUMNS protects.
        assert row[1] == "087"
        assert row[2] == "+09:00"


class TestMatchConfidenceMigration:
    """#517 — ``match_confidence`` is persisted so the review-time
    apply_best_copy path can honour the same "low is never auto-deleted"
    gate as scan time. A pre-existing manifest must gain the column with NULL
    on every old row (NULL is treated as not-low, the legacy behaviour), keep
    its stored values, and carry a written value through the #433 rebuild."""

    def _pre_confidence_db(self, tmp_path: Path) -> Path:
        # Two rows in the group: load() drops single-row (orphan) groups.
        cand = tmp_path / "a.jpg"
        ref = tmp_path / "b.jpg"
        cand.write_bytes(b"")
        ref.write_bytes(b"")
        return _make_manifest(
            tmp_path,
            [
                {
                    "source_path": str(cand),
                    "source_label": "jdrive",
                    "action": "REVIEW_DUPLICATE",
                    "hamming_distance": 3,
                    "group_id": "/group/a",
                    "reason": "near-dup",
                    "executed": 0,
                    "user_decision": "",
                    "score": 0.42,
                },
                {
                    "source_path": str(ref),
                    "source_label": "jdrive",
                    "action": "",
                    "group_id": "/group/a",
                    "executed": 0,
                    "user_decision": "",
                },
            ],
            ddl=_DDL_PRE_820,
        )

    def test_match_confidence_column_added_to_pre_confidence_manifest(self, tmp_path):
        db = self._pre_confidence_db(tmp_path)
        ManifestRepository().ensure_schema(str(db))
        with sqlite3.connect(str(db)) as conn:
            cols = {r[1] for r in conn.execute("PRAGMA table_info(migration_manifest)")}
        assert "match_confidence" in cols

    def test_pre_existing_rows_load_with_null_confidence(self, tmp_path):
        """Old rows read None on PhotoRecord, and the other stored values
        survive the ALTER untouched."""
        db = self._pre_confidence_db(tmp_path)
        records = {
            r.file_path: r for r in ManifestRepository().load(str(db))
        }
        legacy = records[str(tmp_path / "a.jpg")]
        assert legacy.match_confidence is None
        assert legacy.score == pytest.approx(0.42)

    def test_match_confidence_survives_the_drop_move_rebuild(self, tmp_path):
        """The #433 copy-table rebuild copies only ``_POST_DROP_COLUMNS``.
        A column omitted there is created by the ALTER and then dropped on
        the next open, with its values. The fixture row carries a real
        'low' value so a dropped value cannot pass as NULL."""
        ddl_with_dest_path = _DDL_PRE_820.replace(
            "outcome          TEXT    NOT NULL DEFAULT ''",
            "outcome          TEXT    NOT NULL DEFAULT '',\n    dest_path        TEXT",
        )
        db = _make_manifest(
            tmp_path,
            [
                {
                    "source_path": "/legacy/d.jpg",
                    "source_label": "jdrive",
                    "action": "REVIEW_DUPLICATE",
                    "group_id": "/group/d",
                    "reason": "legacy",
                    "executed": 0,
                    "user_decision": "",
                }
            ],
            ddl=ddl_with_dest_path,
        )
        conn = sqlite3.connect(str(db))
        try:
            conn.execute("ALTER TABLE migration_manifest ADD COLUMN match_confidence TEXT")
            conn.execute(
                "UPDATE migration_manifest SET match_confidence = 'low' "
                "WHERE source_path = '/legacy/d.jpg'"
            )
            conn.commit()
        finally:
            conn.close()

        ManifestRepository().ensure_schema(str(db))

        with sqlite3.connect(str(db)) as conn:
            cols = {r[1] for r in conn.execute("PRAGMA table_info(migration_manifest)")}
            value = conn.execute(
                "SELECT match_confidence FROM migration_manifest "
                "WHERE source_path = '/legacy/d.jpg'"
            ).fetchone()[0]
        assert "dest_path" not in cols          # the dance really ran
        assert "match_confidence" in cols       # column survived the rebuild
        assert value == "low"                   # and so did its contents

    def test_load_puts_persisted_confidence_on_photo_record(self, tmp_path):
        """A stored 'low' reaches PhotoRecord.match_confidence; NULL becomes None."""
        low = tmp_path / "low.jpg"
        none = tmp_path / "none.jpg"
        low.write_bytes(b"")
        none.write_bytes(b"")
        db = _make_manifest(tmp_path, [
            _row({"source_path": str(low), "action": "REVIEW_DUPLICATE",
                  "group_id": "/group/e"}),
            _row({"source_path": str(none), "action": "REVIEW_DUPLICATE",
                  "group_id": "/group/e"}),
        ])
        # The base DDL predates the column: migrate first, then write it.
        ManifestRepository().ensure_schema(str(db))
        with sqlite3.connect(str(db)) as conn:
            conn.execute(
                "UPDATE migration_manifest SET match_confidence = 'low' "
                "WHERE source_path = ?",
                (str(low),),
            )
            conn.commit()
        by_path = {
            r.file_path: r.match_confidence
            for r in ManifestRepository().load(str(db))
        }
        assert by_path[str(low)] == "low"
        assert by_path[str(none)] is None


_DDL_WITH_OUTCOME = """
CREATE TABLE migration_manifest (
    id               INTEGER PRIMARY KEY,
    source_path      TEXT NOT NULL,
    source_label     TEXT NOT NULL,
    action           TEXT NOT NULL,
    source_hash      TEXT,
    phash            TEXT,
    hamming_distance INTEGER,
    group_id         TEXT,
    reason           TEXT,
    executed         INTEGER NOT NULL DEFAULT 0,
    user_decision    TEXT    NOT NULL DEFAULT '',
    outcome          TEXT    NOT NULL DEFAULT ''
);
"""


class TestLoadOutcomeVisibility:
    """The load() visibility filter (WHERE outcome='')."""

    def test_load_skips_ignored_candidates(self, tmp_path):
        """outcome='ignored' rows are excluded by the WHERE outcome='' predicate."""
        f = tmp_path / "photo.jpg"
        _make_jpeg(f)
        db = _make_manifest(tmp_path, [
            _row({"source_path": str(f), "action": "",
                  "group_id": None, "hamming_distance": None}),
        ], ddl=_DDL_WITH_OUTCOME)
        # Simulate a pre-existing ignored row (outcome='ignored').
        with sqlite3.connect(db) as conn:
            conn.execute(
                "UPDATE migration_manifest SET outcome = 'ignored' WHERE source_path = ?",
                (str(f),),
            )
            conn.commit()
        records = list(ManifestRepository().load(str(db)))
        assert all(r.file_path != str(f) for r in records)

    def test_load_skips_deleted_candidates(self, tmp_path):
        """outcome='deleted' rows are also excluded by the WHERE outcome='' predicate."""
        f = tmp_path / "photo.jpg"
        _make_jpeg(f)
        db = _make_manifest(tmp_path, [
            _row({"source_path": str(f), "action": "",
                  "group_id": None, "hamming_distance": None}),
        ], ddl=_DDL_WITH_OUTCOME)
        with sqlite3.connect(db) as conn:
            conn.execute(
                "UPDATE migration_manifest SET outcome = 'deleted', executed = 1"
                " WHERE source_path = ?",
                (str(f),),
            )
            conn.commit()
        records = list(ManifestRepository().load(str(db)))
        assert all(r.file_path != str(f) for r in records)

    def test_load_skips_ignored_group_member(self, tmp_path):
        """When one group member is ignored (outcome='ignored'), it is excluded."""
        cand = tmp_path / "cand.jpg"
        ref = tmp_path / "ref.jpg"
        _make_jpeg(cand)
        _make_jpeg(ref)
        gid = "/group/a"
        db = _make_manifest(tmp_path, [
            _row({"source_path": str(cand), "group_id": gid}),
            _ref_row({"source_path": str(ref), "group_id": gid}),
        ], ddl=_DDL_WITH_OUTCOME)
        with sqlite3.connect(db) as conn:
            conn.execute(
                "UPDATE migration_manifest SET outcome = 'ignored' WHERE source_path = ?",
                (str(ref),),
            )
            conn.commit()
        records = list(ManifestRepository().load(str(db)))
        # Only 1 member remains → group has <2 members → orphan-skip kicks in
        paths = {r.file_path for r in records}
        assert str(ref) not in paths
        assert str(cand) not in paths  # orphaned single is also skipped

    def test_load_in_review_rows_unaffected(self, tmp_path):
        """Rows with outcome='' (in-review) still load; ignored/deleted ones do not."""
        f_keep = tmp_path / "keep.jpg"
        f_del = tmp_path / "del.jpg"
        f_other = tmp_path / "other.jpg"
        _make_jpeg(f_keep)
        _make_jpeg(f_del)
        _make_jpeg(f_other)
        gid = "/group/a"
        db = _make_manifest(tmp_path, [
            _row({"source_path": str(f_keep), "action": "REVIEW_DUPLICATE",
                  "group_id": gid, "hamming_distance": 3, "user_decision": ""}),
            _row({"source_path": str(f_other), "action": "",
                  "group_id": gid, "hamming_distance": None, "user_decision": ""}),
            _row({"source_path": str(f_del), "action": "",
                  "group_id": None, "hamming_distance": None, "user_decision": ""}),
        ], ddl=_DDL_WITH_OUTCOME)
        with sqlite3.connect(db) as conn:
            conn.execute(
                "UPDATE migration_manifest SET outcome = 'ignored' WHERE source_path = ?",
                (str(f_del),),
            )
            conn.commit()
        records = list(ManifestRepository().load(str(db)))
        paths = {r.file_path for r in records}
        assert str(f_keep) in paths
        assert str(f_other) in paths
        assert str(f_del) not in paths

    def test_ignored_candidate_leaves_orphaned_group(self, tmp_path):
        """If one group member is ignored, the remaining single member is not yielded
        (a group needs ≥2 active members to be shown in the review UI)."""
        cand = tmp_path / "cand.jpg"
        ref = tmp_path / "ref.jpg"
        _make_jpeg(cand)
        _make_jpeg(ref)
        gid = "/group/a"
        db = _make_manifest(tmp_path, [
            _row({"source_path": str(cand), "group_id": gid}),
            _ref_row({"source_path": str(ref), "group_id": gid}),
        ], ddl=_DDL_WITH_OUTCOME)
        with sqlite3.connect(db) as conn:
            conn.execute(
                "UPDATE migration_manifest SET outcome = 'ignored' WHERE source_path = ?",
                (str(cand),),
            )
            conn.commit()
        records = list(ManifestRepository().load(str(db)))
        paths = {r.file_path for r in records}
        assert str(cand) not in paths  # was ignored
        assert str(ref) not in paths   # orphaned single — group < 2 members


class TestLoadFromDB:
    """load() reads cached metadata from DB columns instead of filesystem."""

    def _row_with_metadata(self, path: str, **kwargs) -> dict:
        base = {
            "source_path": path,
            "source_label": "jdrive",
            "action": "",
            "hamming_distance": None,
            "group_id": None,
            "reason": "unique",
            "executed": 0,
            "user_decision": "",
            "file_size_bytes": None,
            "shot_date": None,
            "creation_date": None,
            "mtime": None,
        }
        return {**base, **kwargs}

    def test_load_uses_db_file_size_not_filesystem(self, tmp_path):
        """When file_size_bytes is stored in DB, getsize() must NOT be called."""
        from unittest.mock import patch
        f = tmp_path / "photo.jpg"
        f2 = tmp_path / "photo2.jpg"
        _make_jpeg(f)
        _make_jpeg(f2)
        gid = "/group/a"
        db = _make_manifest(tmp_path, [
            self._row_with_metadata(str(f), file_size_bytes=12345, group_id=gid),
            self._row_with_metadata(str(f2), file_size_bytes=999, group_id=gid),
        ], ddl=_DDL_WITH_METADATA)

        with patch("os.path.getsize", side_effect=OSError("blocked")):
            records = list(ManifestRepository().load(str(db)))

        rec = next(r for r in records if r.file_path == str(f))
        assert rec.file_size_bytes == 12345

    def test_load_uses_db_shot_date_not_pillow(self, tmp_path):
        """When shot_date is in DB, Pillow EXIF must NOT be called."""
        from datetime import datetime
        from unittest.mock import patch
        f = tmp_path / "photo.jpg"
        f2 = tmp_path / "photo2.jpg"
        _make_jpeg(f)
        _make_jpeg(f2)
        gid = "/group/a"
        db = _make_manifest(tmp_path, [
            self._row_with_metadata(str(f),
                action="REVIEW_DUPLICATE",
                group_id=gid,
                hamming_distance=3,
                shot_date="2022-06-15T10:30:00",
                file_size_bytes=100,
                creation_date="2022-01-01T00:00:00",
                mtime="2022-01-01T00:00:00"),
            self._row_with_metadata(str(f2),
                group_id=gid,
                file_size_bytes=100,
                creation_date="2022-01-01T00:00:00",
                mtime="2022-01-01T00:00:00"),
        ], ddl=_DDL_WITH_METADATA)

        with patch("infrastructure.manifest_repository.get_exif_datetime_original",
                   return_value=datetime(2000, 1, 1)):
            records = list(ManifestRepository().load(str(db)))

        paths = {r.file_path for r in records}
        assert str(f) in paths
        rec = next(r for r in records if r.file_path == str(f))
        assert rec.shot_date == datetime(2022, 6, 15, 10, 30, 0)

    def test_load_uses_db_creation_date(self, tmp_path):
        """When creation_date is in DB, getctime() must NOT be called."""
        from datetime import datetime
        from unittest.mock import patch
        f = tmp_path / "photo.jpg"
        f2 = tmp_path / "photo2.jpg"
        _make_jpeg(f)
        _make_jpeg(f2)
        gid = "/group/a"
        db = _make_manifest(tmp_path, [
            self._row_with_metadata(str(f),
                group_id=gid,
                creation_date="2023-03-01T08:00:00",
                file_size_bytes=100,
                mtime="2023-03-01T08:00:00"),
            self._row_with_metadata(str(f2),
                group_id=gid,
                file_size_bytes=100,
                creation_date="2023-03-01T08:00:00",
                mtime="2023-03-01T08:00:00"),
        ], ddl=_DDL_WITH_METADATA)

        with patch("infrastructure.manifest_repository.get_filesystem_creation_datetime",
                   return_value=datetime(2000, 1, 1)):
            records = list(ManifestRepository().load(str(db)))

        rec = next(r for r in records if r.file_path == str(f))
        assert rec.creation_date == datetime(2023, 3, 1, 8, 0, 0)

    def test_load_uses_db_mtime(self, tmp_path):
        """When mtime is in DB, os.path.getmtime() must NOT be called."""
        from datetime import datetime
        from unittest.mock import patch
        f = tmp_path / "photo.jpg"
        f2 = tmp_path / "photo2.jpg"
        _make_jpeg(f)
        _make_jpeg(f2)
        gid = "/group/a"
        db = _make_manifest(tmp_path, [
            self._row_with_metadata(str(f),
                group_id=gid,
                mtime="2023-06-01T12:00:00",
                file_size_bytes=100,
                creation_date="2023-01-01T00:00:00"),
            self._row_with_metadata(str(f2),
                group_id=gid,
                file_size_bytes=100,
                creation_date="2023-01-01T00:00:00",
                mtime="2023-01-01T00:00:00"),
        ], ddl=_DDL_WITH_METADATA)

        with patch("os.path.getmtime", return_value=0.0):
            records = list(ManifestRepository().load(str(db)))

        rec = next(r for r in records if r.file_path == str(f))
        assert rec.modified_date == datetime(2023, 6, 1, 12, 0, 0)

    def test_load_falls_back_to_filesystem_when_db_columns_null(self, tmp_path):
        """Old manifests (NULL metadata) still use filesystem reads (regression guard)."""
        f = tmp_path / "photo.jpg"
        f2 = tmp_path / "photo2.jpg"
        _make_jpeg(f)
        _make_jpeg(f2)
        gid = "/group/a"
        db = _make_manifest(tmp_path, [
            self._row_with_metadata(str(f), group_id=gid),   # all 4 metadata = NULL
            self._row_with_metadata(str(f2), group_id=gid),
        ], ddl=_DDL_WITH_METADATA)

        records = list(ManifestRepository().load(str(db)))
        import os
        rec = next(r for r in records if r.file_path == str(f))
        assert rec.file_size_bytes == os.path.getsize(str(f))

    def test_load_new_row_null_shot_date_opens_no_file(self, tmp_path):
        """A scanned row (metadata present) with NULL shot_date must not open EXIF."""
        from unittest.mock import patch
        f = tmp_path / "photo.jpg"
        f2 = tmp_path / "photo2.jpg"
        _make_jpeg(f)
        _make_jpeg(f2)
        gid = "/group/a"
        db = _make_manifest(tmp_path, [
            self._row_with_metadata(str(f),
                action="REVIEW_DUPLICATE",
                group_id=gid,
                hamming_distance=3,
                file_size_bytes=100,
                creation_date="2022-01-01T00:00:00",
                mtime="2022-01-01T00:00:00"),
            self._row_with_metadata(str(f2),
                group_id=gid,
                file_size_bytes=100,
                creation_date="2022-01-01T00:00:00",
                mtime="2022-01-01T00:00:00"),
        ], ddl=_DDL_WITH_METADATA)

        with patch("infrastructure.manifest_repository.get_exif_datetime_original") as exif:
            records = list(ManifestRepository().load(str(db)))

        exif.assert_not_called()
        rec = next(r for r in records if r.file_path == str(f))
        assert rec.shot_date is None

    def test_load_old_row_review_duplicate_still_reads_exif(self, tmp_path):
        """Old manifest (all scan metadata NULL) keeps the EXIF date fallback."""
        from datetime import datetime
        from unittest.mock import patch
        f = tmp_path / "photo.jpg"
        f2 = tmp_path / "photo2.jpg"
        _make_jpeg(f)
        _make_jpeg(f2)
        gid = "/group/a"
        db = _make_manifest(tmp_path, [
            self._row_with_metadata(str(f),
                action="REVIEW_DUPLICATE",
                group_id=gid,
                hamming_distance=3),
            self._row_with_metadata(str(f2), group_id=gid),
        ], ddl=_DDL_WITH_METADATA)

        with patch("infrastructure.manifest_repository.get_exif_datetime_original",
                   return_value=datetime(2000, 1, 1)) as exif:
            records = list(ManifestRepository().load(str(db)))

        exif.assert_any_call(str(f))
        rec = next(r for r in records if r.file_path == str(f))
        assert rec.shot_date == datetime(2000, 1, 1)

    def test_load_skips_no_existence_check(self, tmp_path):
        """Nonexistent files must be yielded — existence check moved to execute time."""
        f2 = tmp_path / "real.jpg"
        _make_jpeg(f2)
        gid = "/group/a"
        db = _make_manifest(tmp_path, [
            self._row_with_metadata(
                "/nonexistent/photo.jpg",
                group_id=gid,
                file_size_bytes=100,
                creation_date="2023-01-01T00:00:00",
                mtime="2023-01-01T00:00:00",
            ),
            self._row_with_metadata(
                str(f2),
                group_id=gid,
                file_size_bytes=200,
                creation_date="2023-01-01T00:00:00",
                mtime="2023-01-01T00:00:00",
            ),
        ], ddl=_DDL_WITH_METADATA)

        records = list(ManifestRepository().load(str(db)))
        paths = {r.file_path for r in records}
        assert "/nonexistent/photo.jpg" in paths


class TestConnectionPragmas:
    """All repository write operations must open connections with WAL + NORMAL."""

    def _journal_mode(self, db) -> str:
        with sqlite3.connect(db) as conn:
            return conn.execute("PRAGMA journal_mode").fetchone()[0]

    def test_wal_enabled_after_write_txn(self, tmp_path):
        db = _make_manifest(tmp_path, [
            _row({"source_path": "/a.jpg", "action": "",
                  "group_id": None, "hamming_distance": None}),
        ])
        with ManifestRepository().write_txn(str(db), verb="set_decision") as txn:
            txn.record_deleted("/a.jpg")
        assert self._journal_mode(db) == "wal"


class TestWritePathNoVacuum:
    """The guarded write path must NOT call VACUUM (rows are marked, not deleted)."""

    def test_vacuum_absent_from_write_path(self):
        """Rows are marked (UPDATE), not deleted, so VACUUM reclaims nothing and
        would only cost a full DB rewrite. Checks the write_txn / ManifestTxn
        source and the guarded SQL constants.
        """
        import ast
        import inspect
        import textwrap

        from infrastructure import manifest_repository as repo_mod
        from infrastructure.manifest_repository import ManifestTxn

        sources = [
            inspect.getsource(func)
            for func in (
                ManifestRepository.write_txn,
                ManifestTxn.write_decisions,
                ManifestTxn.transition,
                ManifestTxn.record_deleted,
            )
        ]
        sql_texts = [
            repo_mod._WRITE_DECISION_SQL,
            repo_mod._TRANSITION_SQL,
            repo_mod._RECORD_DELETED_SQL,
        ]
        for src in sources:
            for node in ast.walk(ast.parse(textwrap.dedent(src))):
                if isinstance(node, ast.Constant) and isinstance(node.value, str):
                    sql_texts.append(node.value)
        for text in sql_texts:
            assert "VACUUM" not in text.upper(), (
                f"the guarded write path still executes VACUUM via: {text!r}"
            )


class TestInGroupRowOrdering:
    """#55 + #76 — the file rendered as "Ref" sits at the top of its group.

    `compute_similarity` (in `core/app_service/review_view.py`) renders any
    action other than EXACT and REVIEW_DUPLICATE as "Ref". So the SQL
    ordering puts every "Ref tier" action (KEEP / UNDATED / unset "")
    at position 1, then EXACT (2 — strongest match), then REVIEW_DUPLICATE
    (3 — weaker), so a group reads top-down as Ref → 100% → near-matches.
    The legacy MOVE action was dropped in #433 — real-world primaries now
    carry the empty action "".
    """

    def test_undecided_primary_appears_before_review_duplicate_and_exact(self, tmp_path):
        """The s07/s10 case: dedup classifier labels the primary as "" undecided.

        Regression for #76. The original #55 fix moved only KEEP to position 1,
        but `dedup.classify` assigns the empty "" action to most real-world
        primaries (#433 — was MOVE) — so KEEP-only didn't move the displayed
        Ref to the top in practice.
        """
        ref = tmp_path / "ref" / "primary.jpg"
        review = tmp_path / "review" / "near.jpg"
        exact = tmp_path / "exact" / "dup.jpg"
        for p in (ref, review, exact):
            _make_jpeg(p)
        gid = "/group/undecided-primary"
        db = _make_manifest(tmp_path, [
            # Insert in non-priority order; SQL ordering must still put the
            # undecided "" primary first.
            _row({"source_path": str(review), "action": "REVIEW_DUPLICATE", "group_id": gid}),
            _row({"source_path": str(exact), "action": "EXACT", "group_id": gid,
                  "hamming_distance": None}),
            _row({"source_path": str(ref), "action": "", "group_id": gid,
                  "hamming_distance": None}),
        ])
        records = list(ManifestRepository().load(str(db)))
        actions = [r.action for r in records]
        assert actions[0] == "", \
            f"undecided primary (rendered as Ref) should be at top of group; got order {actions}"
        assert actions == ["", "EXACT", "REVIEW_DUPLICATE"]

    def test_keep_primary_appears_before_review_duplicate_and_exact(self, tmp_path):
        """KEEP primary case (rarer in practice) — also a Ref tier action."""
        ref = tmp_path / "ref" / "ref.jpg"
        review = tmp_path / "review" / "near.jpg"
        exact = tmp_path / "exact" / "dup.jpg"
        for p in (ref, review, exact):
            _make_jpeg(p)
        gid = "/group/keep-primary"
        db = _make_manifest(tmp_path, [
            _row({"source_path": str(review), "action": "REVIEW_DUPLICATE", "group_id": gid}),
            _row({"source_path": str(exact), "action": "EXACT", "group_id": gid,
                  "hamming_distance": None}),
            _row({"source_path": str(ref), "action": "KEEP", "group_id": gid,
                  "hamming_distance": None}),
        ])
        records = list(ManifestRepository().load(str(db)))
        actions = [r.action for r in records]
        assert actions[0] == "KEEP", \
            f"KEEP primary (rendered as Ref) should be at top of group; got order {actions}"
        assert actions == ["KEEP", "EXACT", "REVIEW_DUPLICATE"]


# ---------------------------------------------------------------------------
# is_locked persistence (photo-manager#164)
# ---------------------------------------------------------------------------

_DDL_WITH_IS_LOCKED = """
CREATE TABLE migration_manifest (
    id               INTEGER PRIMARY KEY,
    source_path      TEXT NOT NULL,
    source_label     TEXT NOT NULL,
    action           TEXT NOT NULL,
    source_hash      TEXT,
    phash            TEXT,
    hamming_distance INTEGER,
    group_id         TEXT,
    reason           TEXT,
    executed         INTEGER NOT NULL DEFAULT 0,
    user_decision    TEXT    NOT NULL DEFAULT '',
    is_locked        INTEGER NOT NULL DEFAULT 0
);
"""


class TestIsLockedPersistence:
    """Round-trip the is_locked column: write via batch_update_lock_state,
    read back via load(). Pre-existing DBs (no is_locked column) auto-migrate
    via the additive ALTER TABLE list and load with is_locked=False.
    """

    def test_is_locked_default_false_for_new_rows(self, tmp_path):
        """A row inserted without is_locked loads with is_locked=False."""
        cand = tmp_path / "a.jpg"
        ref = tmp_path / "b.jpg"
        cand.write_bytes(b""); ref.write_bytes(b"")
        gid = "/group/a"
        db = _make_manifest(tmp_path, [
            _row({"source_path": str(cand), "action": "REVIEW_DUPLICATE",
                  "group_id": gid}),
            _row({"source_path": str(ref), "action": "", "group_id": gid,
                  "hamming_distance": None}),
        ])
        records = {str(r.file_path): r for r in ManifestRepository().load(str(db))}
        assert records[str(cand)].is_locked is False
        assert records[str(ref)].is_locked is False

    def test_old_db_without_is_locked_column_auto_migrates(self, tmp_path):
        """Pre-#164 DBs lack the is_locked column. The additive migration
        list adds it on load with default 0, so old manifests open
        without error and every row reads back as is_locked=False."""
        cand = tmp_path / "a.jpg"
        ref = tmp_path / "b.jpg"
        cand.write_bytes(b""); ref.write_bytes(b"")
        gid = "/group/a"
        db = _make_manifest(tmp_path, [
            _row({"source_path": str(cand), "action": "REVIEW_DUPLICATE",
                  "group_id": gid}),
            _row({"source_path": str(ref), "action": "", "group_id": gid,
                  "hamming_distance": None}),
        ], ddl=_DDL_WITH_METADATA)  # _DDL_WITH_METADATA has no is_locked
        # First load triggers the migration (ALTER TABLE ADD COLUMN).
        records = list(ManifestRepository().load(str(db)))
        assert all(r.is_locked is False for r in records)
        # Re-open and confirm the column now exists.
        conn = sqlite3.connect(db)
        cols = {row[1] for row in conn.execute("PRAGMA table_info(migration_manifest)")}
        conn.close()
        assert "is_locked" in cols

    def test_batch_update_lock_state_writes_and_loads(self, tmp_path):
        """batch_update_lock_state flips the column; subsequent load()
        returns is_locked=True for the touched row."""
        cand = tmp_path / "a.jpg"
        ref = tmp_path / "b.jpg"
        cand.write_bytes(b""); ref.write_bytes(b"")
        gid = "/group/a"
        db = _make_manifest(tmp_path, [
            _row({"source_path": str(cand), "action": "REVIEW_DUPLICATE",
                  "group_id": gid}),
            _row({"source_path": str(ref), "action": "", "group_id": gid,
                  "hamming_distance": None}),
        ], ddl=_DDL_WITH_IS_LOCKED)

        ManifestRepository().batch_update_lock_state(
            str(db), {str(cand): True}, verb="lock_toggle"
        )

        records = {str(r.file_path): r for r in ManifestRepository().load(str(db))}
        assert records[str(cand)].is_locked is True
        assert records[str(ref)].is_locked is False

    def test_batch_update_lock_state_handles_unlock(self, tmp_path):
        """Re-running batch_update_lock_state with locked=False clears it."""
        cand = tmp_path / "a.jpg"
        ref = tmp_path / "b.jpg"
        cand.write_bytes(b""); ref.write_bytes(b"")
        gid = "/group/a"
        db = _make_manifest(tmp_path, [
            _row({"source_path": str(cand), "action": "REVIEW_DUPLICATE",
                  "group_id": gid, "is_locked": 1}),
            _row({"source_path": str(ref), "action": "", "group_id": gid,
                  "hamming_distance": None}),
        ], ddl=_DDL_WITH_IS_LOCKED)

        # Sanity: lock loaded back as True
        records = {str(r.file_path): r for r in ManifestRepository().load(str(db))}
        assert records[str(cand)].is_locked is True

        # Unlock
        ManifestRepository().batch_update_lock_state(
            str(db), {str(cand): False}, verb="lock_toggle"
        )

        records = {str(r.file_path): r for r in ManifestRepository().load(str(db))}
        assert records[str(cand)].is_locked is False

    def test_batch_update_lock_state_empty_dict_is_noop(self, tmp_path):
        """Empty input must not error or open a connection."""
        db = tmp_path / "noop.sqlite"
        # File doesn't even exist; empty dict should be a guard-clause early return
        ManifestRepository().batch_update_lock_state(str(db), {}, verb="lock_toggle")
        assert not db.exists()


# ---------------------------------------------------------------------------
# Scoring system schema migration (photo-manager#187 — PR 1)
# ---------------------------------------------------------------------------


class TestScoringSchemaMigration:
    """Old DBs lacking exif_tag_count / gps_present / xmp_derived / score must
    auto-migrate on load. New manifests get the columns from the base DDL;
    older manifests get them via the additive ALTER TABLE list.

    These four columns are added together in PR 1 (#187) so the scoring
    system has somewhere to write its raw signals and composite score.
    Old manifests load with gps_present=0, xmp_derived=0, exif_tag_count=NULL,
    score=NULL — all of which the scorer interprets as 'no signal' (0.0).
    """

    def test_old_db_without_scoring_columns_auto_migrates(self, tmp_path):
        """An old DB without any of the four scoring columns gains them on
        first load. The load itself must not raise; subsequent inspection
        confirms all four columns are present with the expected types."""
        cand = tmp_path / "a.jpg"
        ref = tmp_path / "b.jpg"
        cand.write_bytes(b""); ref.write_bytes(b"")
        gid = "/group/a"
        # _DDL_WITH_IS_LOCKED predates the scoring columns — same shape as a
        # manifest written before #187.
        db = _make_manifest(tmp_path, [
            _row({"source_path": str(cand), "action": "REVIEW_DUPLICATE",
                  "group_id": gid}),
            _row({"source_path": str(ref), "action": "", "group_id": gid,
                  "hamming_distance": None}),
        ], ddl=_DDL_WITH_IS_LOCKED)

        # First load triggers the migration (ALTER TABLE ADD COLUMN x4).
        list(ManifestRepository().load(str(db)))

        # All four columns now exist.
        conn = sqlite3.connect(db)
        try:
            cols = {row[1] for row in conn.execute("PRAGMA table_info(migration_manifest)")}
        finally:
            conn.close()
        for expected in ("exif_tag_count", "gps_present", "xmp_derived", "score"):
            assert expected in cols, f"Migration did not add column: {expected}"

    def test_old_db_scoring_columns_have_safe_defaults(self, tmp_path):
        """After migration, pre-existing rows get the documented defaults:
        gps_present=0, xmp_derived=0, exif_tag_count=NULL, score=NULL.
        These are the 'no signal' values for an unscored manifest."""
        cand = tmp_path / "a.jpg"
        ref = tmp_path / "b.jpg"
        cand.write_bytes(b""); ref.write_bytes(b"")
        gid = "/group/a"
        db = _make_manifest(tmp_path, [
            _row({"source_path": str(cand), "action": "REVIEW_DUPLICATE",
                  "group_id": gid}),
            _row({"source_path": str(ref), "action": "", "group_id": gid,
                  "hamming_distance": None}),
        ], ddl=_DDL_WITH_IS_LOCKED)

        list(ManifestRepository().load(str(db)))  # trigger migration

        conn = sqlite3.connect(db)
        try:
            r = conn.execute(
                "SELECT exif_tag_count, gps_present, xmp_derived, score "
                "FROM migration_manifest"
            ).fetchone()
        finally:
            conn.close()
        # exif_tag_count and score nullable; gps_present and xmp_derived
        # NOT NULL DEFAULT 0 per migration spec.
        assert r == (None, 0, 0, None)

    def test_migration_is_idempotent(self, tmp_path):
        """Loading an already-migrated DB must not error — ALTER TABLE ADD
        COLUMN raises on duplicate columns, which the repository swallows.
        Re-running load() twice exercises that swallow path."""
        cand = tmp_path / "a.jpg"
        ref = tmp_path / "b.jpg"
        cand.write_bytes(b""); ref.write_bytes(b"")
        gid = "/group/a"
        db = _make_manifest(tmp_path, [
            _row({"source_path": str(cand), "action": "REVIEW_DUPLICATE",
                  "group_id": gid}),
            _row({"source_path": str(ref), "action": "", "group_id": gid,
                  "hamming_distance": None}),
        ], ddl=_DDL_WITH_IS_LOCKED)

        # First load adds the columns; second load must not raise.
        list(ManifestRepository().load(str(db)))
        list(ManifestRepository().load(str(db)))  # should not raise

    def test_score_loads_from_db_into_photo_record(self, tmp_path):
        """The score column is read from the manifest and threaded onto
        PhotoRecord.score so the UI can display / sort it. PR 5 contract."""
        cand = tmp_path / "a.jpg"
        ref = tmp_path / "b.jpg"
        cand.write_bytes(b""); ref.write_bytes(b"")
        gid = "/group/a"
        # Use the production write path so the score column is in the DDL.
        from scanner.dedup import ManifestRow
        from scanner.manifest import write_manifest

        rows = [
            ManifestRow(
                source_path=str(cand), source_label="src",
                action="REVIEW_DUPLICATE",
                source_hash="aaa", phash=None, hamming_distance=5,
                duplicate_of=None, reason="",
                group_id=gid, score=0.87,
            ),
            ManifestRow(
                source_path=str(ref), source_label="src",
                action="",
                source_hash="bbb", phash=None, hamming_distance=None,
                duplicate_of=None, reason="",
                group_id=gid, score=0.42,
            ),
        ]
        db = tmp_path / "m.sqlite"
        write_manifest(rows, db)

        records = {r.file_path: r for r in ManifestRepository().load(str(db))}
        assert records[str(cand)].score == pytest.approx(0.87)
        assert records[str(ref)].score == pytest.approx(0.42)

    def test_score_loads_as_none_when_null(self, tmp_path):
        """Live Photo MOV passengers and isolated rows get score=NULL in
        the DB. The load path must preserve None on PhotoRecord, not
        coerce to 0.0 (which would silently re-introduce 'unscored ties
        with worst score' bug)."""
        cand = tmp_path / "a.heic"
        ref = tmp_path / "a.mov"
        cand.write_bytes(b""); ref.write_bytes(b"")
        gid = "/group/a"
        from scanner.dedup import ManifestRow
        from scanner.manifest import write_manifest

        rows = [
            ManifestRow(
                source_path=str(cand), source_label="src",
                action="",
                source_hash="aaa", phash=None, hamming_distance=None,
                duplicate_of=None, reason="",
                group_id=gid, score=0.75,
            ),
            ManifestRow(
                source_path=str(ref), source_label="src",
                action="",
                source_hash="bbb", phash=None, hamming_distance=None,
                duplicate_of=None, reason="",
                group_id=gid, score=None,  # Live Photo MOV passenger
            ),
        ]
        db = tmp_path / "m.sqlite"
        write_manifest(rows, db)

        records = {r.file_path: r for r in ManifestRepository().load(str(db))}
        assert records[str(ref)].score is None
        assert records[str(cand)].score == pytest.approx(0.75)

    def test_reason_and_match_confidence_load_from_db_into_photo_record(self, tmp_path):
        """#1047 — ``reason`` and ``match_confidence`` must be SELECTed and
        threaded onto PhotoRecord. A dropped kwarg in load() leaves the
        dataclass defaults ("" / None), so the web tree would show every row
        as ungrouped with no confidence, and nothing raises."""
        dup = tmp_path / "dup.jpg"
        ref = tmp_path / "ref.jpg"
        dup.write_bytes(b""); ref.write_bytes(b"")
        gid = "/group/reason"
        from scanner.dedup import ManifestRow
        from scanner.manifest import write_manifest

        rows = [
            ManifestRow(
                source_path=str(dup), source_label="src",
                action="REVIEW_DUPLICATE",
                source_hash="aaa", phash=None, hamming_distance=0,
                duplicate_of=None, reason="near-duplicate (hamming=0)",
                group_id=gid, score=0.5, match_confidence="low",
            ),
            ManifestRow(
                source_path=str(ref), source_label="src", action="KEEP",
                source_hash="bbb", phash=None, hamming_distance=None,
                duplicate_of=None, reason="", group_id=gid, score=0.9,
                match_confidence="high",
            ),
        ]
        db = tmp_path / "m.sqlite"
        write_manifest(rows, db)

        records = {r.file_path: r for r in ManifestRepository().load(str(db))}
        assert records[str(dup)].reason == "near-duplicate (hamming=0)"
        assert records[str(dup)].match_confidence == "low"
        assert records[str(ref)].reason == ""
        assert records[str(ref)].match_confidence == "high"

    def test_scoring_signals_load_from_db_into_photo_record(self, tmp_path):
        """#680 — the three per-dimension signals must be SELECTed and threaded
        onto PhotoRecord, not left at their dataclass defaults.

        This is the load-bearing test for the whole ticket: PhotoRecord defaults
        ``gps_present``/``xmp_derived`` to False and ``exif_tag_count`` to None,
        which are also legitimate real values. So if the columns fall out of
        ``_LOAD_ALL_SQL`` (or the yield stops passing them), every row in the
        web UI reports "no GPS, no XMP, no census" and nothing raises — the
        serialisation test in tests/test_review_view.py would still pass.
        """
        gps_file = tmp_path / "with_gps.jpg"
        plain = tmp_path / "no_gps.jpg"
        gps_file.write_bytes(b""); plain.write_bytes(b"")
        gid = "/group/a"
        from scanner.dedup import ManifestRow
        from scanner.manifest import write_manifest

        rows = [
            ManifestRow(
                source_path=str(gps_file), source_label="src", action="",
                source_hash="aaa", phash=None, hamming_distance=None,
                duplicate_of=None, reason="", group_id=gid, score=0.9,
                exif_tag_count=12, gps_present=True, xmp_derived=True,
            ),
            ManifestRow(
                source_path=str(plain), source_label="src",
                action="REVIEW_DUPLICATE",
                source_hash="bbb", phash=None, hamming_distance=4,
                duplicate_of=None, reason="", group_id=gid, score=0.5,
                exif_tag_count=0, gps_present=False, xmp_derived=False,
            ),
        ]
        db = tmp_path / "m.sqlite"
        write_manifest(rows, db)

        records = {r.file_path: r for r in ManifestRepository().load(str(db))}
        assert records[str(gps_file)].exif_tag_count == 12
        assert records[str(gps_file)].gps_present is True
        assert records[str(gps_file)].xmp_derived is True
        # The other row must NOT inherit the first row's values, and its 0 /
        # False must survive as real readings rather than as "unset".
        assert records[str(plain)].exif_tag_count == 0
        assert records[str(plain)].gps_present is False
        assert records[str(plain)].xmp_derived is False

    def test_exif_tag_count_null_survives_load(self, tmp_path):
        """A NULL exif_tag_count means the extended exiftool census pass did
        not run for that file (#556's starvation symptom). It must stay None
        through the load, not become 0 — 0 is "ran, counted nothing"."""
        cand = tmp_path / "a.jpg"
        ref = tmp_path / "b.jpg"
        cand.write_bytes(b""); ref.write_bytes(b"")
        gid = "/group/a"
        from scanner.dedup import ManifestRow
        from scanner.manifest import write_manifest

        rows = [
            ManifestRow(
                source_path=str(cand), source_label="src", action="",
                source_hash="aaa", phash=None, hamming_distance=None,
                duplicate_of=None, reason="", group_id=gid,
                exif_tag_count=None,
            ),
            ManifestRow(
                source_path=str(ref), source_label="src",
                action="REVIEW_DUPLICATE",
                source_hash="bbb", phash=None, hamming_distance=2,
                duplicate_of=None, reason="", group_id=gid,
                exif_tag_count=None,
            ),
        ]
        db = tmp_path / "m.sqlite"
        write_manifest(rows, db)

        records = {r.file_path: r for r in ManifestRepository().load(str(db))}
        assert records[str(cand)].exif_tag_count is None
        assert records[str(ref)].exif_tag_count is None


# ---------------------------------------------------------------------------
# #433 — drop-move / dest_path migration
# ---------------------------------------------------------------------------

# Full pre-#433 production schema: the original write-time DDL PLUS every
# additive column that landed via _MIGRATIONS up to and including #187's
# scoring columns + #164's is_locked. This is what a real manifest produced
# by a pre-#433 scanner + opened once by a pre-#433 app looks like on disk:
# it carries the legacy ``dest_path`` column and ``action='MOVE'`` rows.
_DDL_PRE_433 = """
CREATE TABLE migration_manifest (
    id               INTEGER PRIMARY KEY,
    source_path      TEXT    NOT NULL,
    source_label     TEXT    NOT NULL,
    dest_path        TEXT,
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
    is_locked        INTEGER NOT NULL DEFAULT 0,
    exif_tag_count   INTEGER,
    gps_present      INTEGER NOT NULL DEFAULT 0,
    xmp_derived      INTEGER NOT NULL DEFAULT 0,
    score            REAL
);
"""


class TestDropMoveDestPathMigration:
    """#433 — opening a legacy manifest must drop the dest_path column and
    rewrite action='MOVE' rows to '' (undecided), preserving every row.

    This is a REAL migration exercise: it builds an on-disk pre-#433 DB with
    the legacy column + MOVE rows, runs the production open path, then reads
    the post-migration schema and data back. No mocks, no forced branches.
    """

    def _old_db(self, tmp_path: Path) -> Path:
        db = tmp_path / "legacy.sqlite"
        with sqlite3.connect(db) as conn:
            conn.executescript(_DDL_PRE_433)
            conn.executemany(
                "INSERT INTO migration_manifest "
                "(source_path, source_label, dest_path, action, source_hash, "
                " group_id, reason, executed, user_decision) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    # Two MOVE rows (unique survivors) with a real dest_path,
                    ("/jdrive/a.jpg", "jdrive", "2024/20240601_jdrive/a.jpg",
                     "MOVE", "h1", None, "unique", 0, ""),
                    ("/jdrive/b.jpg", "jdrive", "2024/20240601_jdrive/b.jpg",
                     "MOVE", "h2", "/group/g", "unique", 0, ""),
                    # plus a duplicate row whose action must survive untouched,
                    ("/takeout/a.jpg", "takeout", None,
                     "EXACT", "h1", "/group/g", "exact dup", 0, "delete"),
                ],
            )
            conn.commit()
        return db

    def _cols(self, db: Path) -> set[str]:
        with sqlite3.connect(db) as conn:
            return {r[1] for r in conn.execute(
                "PRAGMA table_info(migration_manifest)"
            )}

    def test_dest_path_column_dropped(self, tmp_path):
        db = self._old_db(tmp_path)
        assert "dest_path" in self._cols(db)   # precondition: legacy column present
        ManifestRepository().ensure_schema(str(db))
        assert "dest_path" not in self._cols(db)

    def test_move_rows_rewritten_to_empty_action(self, tmp_path):
        db = self._old_db(tmp_path)
        ManifestRepository().ensure_schema(str(db))
        with sqlite3.connect(db) as conn:
            actions = {
                r[0]: r[1] for r in conn.execute(
                    "SELECT source_path, action FROM migration_manifest"
                )
            }
        # Both MOVE rows became '' (undecided); the EXACT row is untouched.
        assert actions["/jdrive/a.jpg"] == ""
        assert actions["/jdrive/b.jpg"] == ""
        assert actions["/takeout/a.jpg"] == "EXACT"
        # No 'MOVE' label survives anywhere.
        assert "MOVE" not in set(actions.values())

    def test_row_count_and_data_preserved(self, tmp_path):
        db = self._old_db(tmp_path)
        ManifestRepository().ensure_schema(str(db))
        with sqlite3.connect(db) as conn:
            rows = conn.execute(
                "SELECT source_path, source_label, source_hash, group_id, "
                "       reason, user_decision "
                "FROM migration_manifest ORDER BY source_path"
            ).fetchall()
        # Exactly the three rows survive — nothing dropped, nothing duplicated.
        assert len(rows) == 3
        # Spot-check that non-dropped columns kept their values through the
        # copy-table rebuild (the EXACT row's decision + group + reason).
        takeout = next(r for r in rows if r[0] == "/takeout/a.jpg")
        assert takeout == (
            "/takeout/a.jpg", "takeout", "h1", "/group/g", "exact dup", "delete"
        )

    def test_migration_is_idempotent(self, tmp_path):
        """Re-running ensure_schema on an already-migrated DB is a no-op —
        the guard short-circuits when dest_path is already gone, so neither
        the schema nor the data changes on the second pass."""
        db = self._old_db(tmp_path)
        repo = ManifestRepository()
        repo.ensure_schema(str(db))
        cols_after_first = self._cols(db)
        # Second pass must not raise and must leave the schema/data identical.
        repo.ensure_schema(str(db))
        assert self._cols(db) == cols_after_first
        with sqlite3.connect(db) as conn:
            count = conn.execute(
                "SELECT COUNT(*) FROM migration_manifest"
            ).fetchone()[0]
        assert count == 3

    def test_load_after_migration_yields_grouped_rows(self, tmp_path):
        """End-to-end: load() (which calls ensure_schema) on a legacy DB
        surfaces the migrated group with the survivor row's action now ''."""
        db = self._old_db(tmp_path)
        records = {r.file_path: r for r in ManifestRepository().load(str(db))}
        # /group/g has the migrated survivor (/jdrive/b.jpg, now '') and the
        # EXACT duplicate (/takeout/a.jpg) — both yielded as a 2-member group.
        assert records["/jdrive/b.jpg"].action == ""
        assert records["/takeout/a.jpg"].action == "EXACT"

    def test_drop_move_adds_outcome_column_with_default(self, tmp_path):
        """#584 crash-guard — opening a pre-#433 manifest (with dest_path)
        via ensure_schema must add the outcome column with DEFAULT ''.
        _drop_move_dest_path hardcodes outcome in the new DDL so ancient
        manifests opened after the #584 migration always have the column."""
        db = self._old_db(tmp_path)
        ManifestRepository().ensure_schema(str(db))
        cols = self._cols(db)
        assert "outcome" in cols
        # All rows must have the default empty-string outcome (in-review).
        with sqlite3.connect(db) as conn:
            non_empty = conn.execute(
                "SELECT COUNT(*) FROM migration_manifest WHERE outcome != ''"
            ).fetchone()[0]
        assert non_empty == 0


class TestPhashQualityMigration:
    """Recipe "5" — the ``phash_quality REAL`` column lands on a manifest that
    predates it. Pre-"5" rows must read NULL (unknown → the gate passes them,
    so a legacy library groups exactly as before), and the value must survive
    the #433 copy-table rebuild (the trap #820 documented at _POST_DROP_COLUMNS).
    """

    def _pre_5_db(self, tmp_path: Path, ddl: str = _DDL_PRE_820) -> Path:
        return _make_manifest(
            tmp_path,
            [
                {
                    "source_path": "/legacy/q.jpg",
                    "source_label": "jdrive",
                    "action": "REVIEW_DUPLICATE",
                    "hamming_distance": 3,
                    "group_id": "/group/q",
                    "reason": "near-dup",
                    "executed": 0,
                    "user_decision": "delete",
                    "score": 0.42,
                }
            ],
            ddl=ddl,
        )

    def test_phash_quality_column_added_to_pre_5_manifest(self, tmp_path):
        db = self._pre_5_db(tmp_path)
        ManifestRepository().ensure_schema(str(db))
        with sqlite3.connect(str(db)) as conn:
            cols = {r[1] for r in conn.execute("PRAGMA table_info(migration_manifest)")}
        assert "phash_quality" in cols

    def test_pre_5_rows_read_back_null(self, tmp_path):
        """No DEFAULT on the ADD COLUMN: stored rows say "unknown", not 0.0 —
        a 0.0 would read as a flat frame and be excluded from grouping."""
        db = self._pre_5_db(tmp_path)
        ManifestRepository().ensure_schema(str(db))
        with sqlite3.connect(str(db)) as conn:
            row = conn.execute(
                "SELECT phash_quality, score, user_decision "
                "FROM migration_manifest WHERE source_path = '/legacy/q.jpg'"
            ).fetchone()
        assert row[0] is None
        assert row[1] == pytest.approx(0.42)
        assert row[2] == "delete"

    def test_phash_quality_value_round_trips_after_migration(self, tmp_path):
        db = self._pre_5_db(tmp_path)
        ManifestRepository().ensure_schema(str(db))
        with sqlite3.connect(str(db)) as conn:
            conn.execute(
                "INSERT INTO migration_manifest "
                "(source_path, source_label, action, phash_quality) "
                "VALUES (?, ?, ?, ?)",
                ("/new/q.jpg", "jdrive", "", 16.4),
            )
            conn.commit()
            row = conn.execute(
                "SELECT phash_quality FROM migration_manifest "
                "WHERE source_path = '/new/q.jpg'"
            ).fetchone()
        assert row[0] == pytest.approx(16.4)

    def test_phash_quality_survives_the_drop_move_rebuild(self, tmp_path):
        """The #433 copy-table dance rebuilds from a hardcoded DDL and copies
        only the columns named in ``_POST_DROP_COLUMNS``. Forgetting the name
        there keeps the column but silently empties every value, so the
        fixture carries a REAL value (16.4), not NULL."""
        ddl_with_dest_path = _DDL_PRE_820.replace(
            "outcome          TEXT    NOT NULL DEFAULT ''",
            "outcome          TEXT    NOT NULL DEFAULT '',\n    dest_path        TEXT",
        )
        db = self._pre_5_db(tmp_path, ddl=ddl_with_dest_path)
        conn = sqlite3.connect(str(db))
        try:
            conn.execute("ALTER TABLE migration_manifest ADD COLUMN phash_quality REAL")
            conn.execute(
                "UPDATE migration_manifest SET phash_quality = ? WHERE source_path = ?",
                (16.4, "/legacy/q.jpg"),
            )
            conn.commit()
        finally:
            conn.close()

        ManifestRepository().ensure_schema(str(db))

        with sqlite3.connect(str(db)) as conn:
            cols = {r[1] for r in conn.execute("PRAGMA table_info(migration_manifest)")}
            row = conn.execute(
                "SELECT phash_quality FROM migration_manifest "
                "WHERE source_path = '/legacy/q.jpg'"
            ).fetchone()
        assert "dest_path" not in cols  # the dance really ran
        assert "phash_quality" in cols
        assert row[0] == pytest.approx(16.4)


class TestContentIdentifierMigration:
    """GROUPING 10 (G3) — ``content_identifier TEXT`` lands on a manifest that
    predates it. Pre-G10 rows read NULL (no identity recorded), and the value
    must survive the #433 copy-table rebuild (see _POST_DROP_COLUMNS).
    """

    def _pre_g10_db(self, tmp_path: Path, ddl: str = _DDL_PRE_820) -> Path:
        return _make_manifest(
            tmp_path,
            [
                {
                    "source_path": "/legacy/live.heic",
                    "source_label": "jdrive",
                    "action": "",
                    "group_id": None,
                    "reason": "",
                    "executed": 0,
                    "user_decision": "",
                    "score": 0.5,
                }
            ],
            ddl=ddl,
        )

    def test_content_identifier_column_added_to_old_manifest(self, tmp_path):
        db = self._pre_g10_db(tmp_path)
        ManifestRepository().ensure_schema(str(db))
        with sqlite3.connect(str(db)) as conn:
            cols = {r[1] for r in conn.execute("PRAGMA table_info(migration_manifest)")}
            row = conn.execute(
                "SELECT content_identifier, score FROM migration_manifest "
                "WHERE source_path = '/legacy/live.heic'"
            ).fetchone()
        assert "content_identifier" in cols
        assert row[0] is None  # no DEFAULT: legacy rows say "no identity recorded"
        assert row[1] == pytest.approx(0.5)

    def test_content_identifier_value_round_trips_after_migration(self, tmp_path):
        db = self._pre_g10_db(tmp_path)
        ManifestRepository().ensure_schema(str(db))
        with sqlite3.connect(str(db)) as conn:
            conn.execute(
                "INSERT INTO migration_manifest "
                "(source_path, source_label, action, content_identifier) "
                "VALUES (?, ?, ?, ?)",
                ("/new/live.mov", "jdrive", "", "A1B2C3D4-0000-4000-8000-000000000001"),
            )
            conn.commit()
            row = conn.execute(
                "SELECT content_identifier FROM migration_manifest "
                "WHERE source_path = '/new/live.mov'"
            ).fetchone()
        assert row[0] == "A1B2C3D4-0000-4000-8000-000000000001"

    def test_content_identifier_survives_the_drop_move_rebuild(self, tmp_path):
        """Same trap as phash_quality: a name missing from _POST_DROP_COLUMNS
        keeps the column but silently empties every value. The fixture carries
        a REAL value, not NULL, so an emptied value would fail the assert."""
        ddl_with_dest_path = _DDL_PRE_820.replace(
            "outcome          TEXT    NOT NULL DEFAULT ''",
            "outcome          TEXT    NOT NULL DEFAULT '',\n    dest_path        TEXT",
        )
        db = self._pre_g10_db(tmp_path, ddl=ddl_with_dest_path)
        conn = sqlite3.connect(str(db))
        try:
            conn.execute("ALTER TABLE migration_manifest ADD COLUMN content_identifier TEXT")
            conn.execute(
                "UPDATE migration_manifest SET content_identifier = ? WHERE source_path = ?",
                ("A1B2C3D4-0000-4000-8000-000000000001", "/legacy/live.heic"),
            )
            conn.commit()
        finally:
            conn.close()

        ManifestRepository().ensure_schema(str(db))

        with sqlite3.connect(str(db)) as conn:
            cols = {r[1] for r in conn.execute("PRAGMA table_info(migration_manifest)")}
            row = conn.execute(
                "SELECT content_identifier FROM migration_manifest "
                "WHERE source_path = '/legacy/live.heic'"
            ).fetchone()
        assert "dest_path" not in cols  # the dance really ran
        assert "content_identifier" in cols
        assert row[0] == "A1B2C3D4-0000-4000-8000-000000000001"


class TestSimilarityMigration:
    """The scan's measured ``similarity`` (0-100) lands on a manifest that
    predates it. Legacy rows read NULL (no number was measured), a stored value
    reaches the review screen through ``load``, and the value survives the
    #433 copy-table rebuild (see _POST_DROP_COLUMNS).
    """

    def _pre_similarity_db(self, tmp_path: Path, ddl: str = _DDL_PRE_820) -> Path:
        return _make_manifest(
            tmp_path,
            [
                {
                    "source_path": "/legacy/dup.jpg",
                    "source_label": "jdrive",
                    "action": "REVIEW_DUPLICATE",
                    "group_id": "/group/a",
                    "reason": "",
                    "executed": 0,
                    "user_decision": "",
                    "score": 0.5,
                }
            ],
            ddl=ddl,
        )

    def test_similarity_column_added_to_old_manifest(self, tmp_path):
        db = self._pre_similarity_db(tmp_path)
        ManifestRepository().ensure_schema(str(db))
        with sqlite3.connect(str(db)) as conn:
            cols = {r[1] for r in conn.execute("PRAGMA table_info(migration_manifest)")}
            row = conn.execute(
                "SELECT similarity, score FROM migration_manifest "
                "WHERE source_path = '/legacy/dup.jpg'"
            ).fetchone()
        assert "similarity" in cols
        assert row[0] is None  # no DEFAULT: an unmeasured row is NULL, never 0
        assert row[1] == pytest.approx(0.5)

    def test_stored_similarity_reaches_the_loaded_record(self, tmp_path):
        cand = tmp_path / "jdrive" / "a.jpg"
        ref = tmp_path / "takeout" / "a.jpg"
        _make_jpeg(cand)
        _make_jpeg(ref)
        gid = "/group/a"
        db = _make_manifest(tmp_path, [
            _row({"source_path": str(cand), "group_id": gid}),
            _ref_row({"source_path": str(ref), "group_id": gid}),
        ])
        ManifestRepository().ensure_schema(str(db))
        with sqlite3.connect(str(db)) as conn:
            conn.execute(
                "UPDATE migration_manifest SET similarity = ? WHERE source_path = ?",
                (87, str(cand)),
            )
            conn.commit()

        records = {r.file_path: r for r in ManifestRepository().load(str(db))}

        assert records[str(cand)].similarity == 87
        assert records[str(ref)].similarity is None  # the Ref is never measured

    def test_similarity_survives_the_drop_move_rebuild(self, tmp_path):
        """Same trap as content_identifier: a name missing from
        _POST_DROP_COLUMNS keeps the column but silently empties every value.
        The fixture carries a REAL number, so an emptied value fails the assert."""
        ddl_with_dest_path = _DDL_PRE_820.replace(
            "outcome          TEXT    NOT NULL DEFAULT ''",
            "outcome          TEXT    NOT NULL DEFAULT '',\n    dest_path        TEXT",
        )
        db = self._pre_similarity_db(tmp_path, ddl=ddl_with_dest_path)
        conn = sqlite3.connect(str(db))
        try:
            conn.execute("ALTER TABLE migration_manifest ADD COLUMN similarity INTEGER")
            conn.execute(
                "UPDATE migration_manifest SET similarity = ? WHERE source_path = ?",
                (87, "/legacy/dup.jpg"),
            )
            conn.commit()
        finally:
            conn.close()

        ManifestRepository().ensure_schema(str(db))

        with sqlite3.connect(str(db)) as conn:
            cols = {r[1] for r in conn.execute("PRAGMA table_info(migration_manifest)")}
            row = conn.execute(
                "SELECT similarity FROM migration_manifest WHERE source_path = '/legacy/dup.jpg'"
            ).fetchone()
        assert "dest_path" not in cols  # the dance really ran
        assert "similarity" in cols
        assert row[0] == 87


class TestContentGroupMigration:
    """``content_group_id`` (GROUPING 20) says which rows of a burst are one
    picture's copies. A manifest that predates it reads NULL (no burst was joined),
    and a stored value survives the #433 copy-table rebuild and reaches ``load``."""

    def test_old_manifest_reads_null_and_a_stored_value_survives(self, tmp_path):
        ddl = _DDL_PRE_820.replace(
            "outcome          TEXT    NOT NULL DEFAULT ''",
            "outcome          TEXT    NOT NULL DEFAULT '',\n    dest_path        TEXT,"
            "\n    content_group_id TEXT",
        )
        assert "content_group_id" in ddl
        rows = [_row({"source_path": "/a.jpg"}), _ref_row({"source_path": "/b.jpg"})]
        rows[0]["content_group_id"] = "/b.jpg"
        db = _make_manifest(tmp_path, rows, ddl=ddl)
        ManifestRepository().ensure_schema(str(db))
        records = {r.file_path: r for r in ManifestRepository().load(str(db))}
        assert records["/a.jpg"].content_group_id == "/b.jpg"
        assert records["/b.jpg"].content_group_id is None
        with sqlite3.connect(str(db)) as conn:
            cols = {r[1] for r in conn.execute("PRAGMA table_info(migration_manifest)")}
        assert "dest_path" not in cols  # the rebuild really ran

    def test_column_is_added_to_an_old_manifest(self, tmp_path):
        db = _make_manifest(tmp_path, [_row({"source_path": "/a.jpg"})], ddl=_DDL_PRE_820)
        ManifestRepository().ensure_schema(str(db))
        with sqlite3.connect(str(db)) as conn:
            got = conn.execute("SELECT content_group_id FROM migration_manifest").fetchall()
        assert got == [(None,)]


class TestGroupHandledMigration:
    """``group_handled`` remembers that the user decided a whole group. A manifest that
    predates it and a new scan have no group decided, and a stored mark survives the
    #433 copy-table rebuild."""

    def test_an_old_manifest_opens_with_no_group_decided(self, tmp_path):
        rows = [_row({"source_path": "/a.jpg"}), _ref_row({"source_path": "/b.jpg"})]
        db = _make_manifest(tmp_path, rows, ddl=_DDL_PRE_820)
        assert [r.group_handled for r in ManifestRepository().load(str(db))] == [False, False]
        with sqlite3.connect(str(db)) as conn:
            got = conn.execute("SELECT group_handled FROM migration_manifest").fetchall()
        assert got == [(0,), (0,)]

    def test_a_stored_mark_survives_the_rebuild(self, tmp_path):
        ddl = _DDL_PRE_820.replace(
            "outcome          TEXT    NOT NULL DEFAULT ''",
            "outcome          TEXT    NOT NULL DEFAULT '',\n    dest_path        TEXT,"
            "\n    group_handled    INTEGER NOT NULL DEFAULT 0",
        )
        rows = [_row({"source_path": "/a.jpg"}), _ref_row({"source_path": "/b.jpg"})]
        rows[0]["group_handled"] = 1
        rows[1]["group_handled"] = 0
        db = _make_manifest(tmp_path, rows, ddl=ddl)
        records = {r.file_path: r for r in ManifestRepository().load(str(db))}
        assert (records["/a.jpg"].group_handled, records["/b.jpg"].group_handled) == (True, False)
        with sqlite3.connect(str(db)) as conn:
            info = conn.execute("PRAGMA table_info(migration_manifest)").fetchall()
        assert "dest_path" not in {column[1] for column in info}  # the rebuild really ran

    def test_a_scan_writes_the_column(self, tmp_path):
        from scanner.manifest import write_manifest

        write_manifest([], tmp_path / "scan.sqlite")
        with sqlite3.connect(str(tmp_path / "scan.sqlite")) as conn:
            cols = {r[1] for r in conn.execute("PRAGMA table_info(migration_manifest)")}
        assert "group_handled" in cols


_DDL_WITH_OUTCOME = """
CREATE TABLE migration_manifest (
    id               INTEGER PRIMARY KEY,
    source_path      TEXT NOT NULL,
    source_label     TEXT NOT NULL,
    action           TEXT NOT NULL,
    source_hash      TEXT,
    phash            TEXT,
    hamming_distance INTEGER,
    group_id         TEXT,
    reason           TEXT,
    executed         INTEGER NOT NULL DEFAULT 0,
    user_decision    TEXT    NOT NULL DEFAULT '',
    outcome          TEXT    NOT NULL DEFAULT ''
);
"""
