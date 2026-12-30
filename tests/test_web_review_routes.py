"""Tests for review API routes: GET /api/manifest, PATCH /api/decision, PATCH /api/lock."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.web.main import create_app
from infrastructure.manifest_repository import ManifestRepository
from scanner.manifest import _DDL as _MANIFEST_DDL


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_manifest(tmp_path: Path, rows: list[dict]) -> Path:
    """Build a full-schema SQLite manifest using the canonical scanner DDL."""
    manifest = tmp_path / "manifest.sqlite"
    # Create table + run migrations BEFORE inserting rows so row dicts
    # can reference migration columns like outcome, is_locked.
    conn = sqlite3.connect(str(manifest))
    try:
        conn.executescript(_MANIFEST_DDL)
        conn.commit()
    finally:
        conn.close()
    ManifestRepository().ensure_schema(str(manifest))

    conn = sqlite3.connect(str(manifest))
    try:
        for r in rows:
            row = {"source_label": "test", **r}
            cols = list(row.keys())
            placeholders = ", ".join(f":{c}" for c in cols)
            col_list = ", ".join(cols)
            conn.execute(
                f"INSERT INTO migration_manifest ({col_list}) VALUES ({placeholders})",
                row,
            )
        conn.commit()
    finally:
        conn.close()
    return manifest


def _make_pair(tmp_path: Path) -> Path:
    """Two-row manifest: Ref + REVIEW_DUPLICATE."""
    return _make_manifest(tmp_path, [
        {
            "source_path": "/photos/ref.jpg",
            "action": "",
            "group_id": "/g/1",
            "outcome": "",
            "file_size_bytes": 2048,
        },
        {
            "source_path": "/photos/dup.jpg",
            "action": "REVIEW_DUPLICATE",
            "group_id": "/g/1",
            "hamming_distance": 4,
            "outcome": "",
            "file_size_bytes": 1024,
        },
    ])


def _make_pair_with_lock(tmp_path: Path) -> Path:
    """Two-row manifest: locked Ref row + unlocked REVIEW_DUPLICATE row."""
    return _make_manifest(tmp_path, [
        {
            "source_path": "/photos/ref.jpg",
            "action": "",
            "group_id": "/g/1",
            "outcome": "",
            "file_size_bytes": 2048,
            "is_locked": 1,
        },
        {
            "source_path": "/photos/dup.jpg",
            "action": "REVIEW_DUPLICATE",
            "group_id": "/g/1",
            "hamming_distance": 4,
            "outcome": "",
            "file_size_bytes": 1024,
            "is_locked": 0,
        },
    ])


def _read_field(manifest: Path, field: str) -> dict[str, object]:
    """Return {source_path: field_value} for all rows."""
    conn = sqlite3.connect(str(manifest))
    try:
        rows = conn.execute(
            f"SELECT source_path, {field} FROM migration_manifest"
        ).fetchall()
    finally:
        conn.close()
    return dict(rows)


def _set_locked(manifest: Path, source_path: str) -> None:
    """Lock one row directly, to model a lock set after the dialog opened."""
    conn = sqlite3.connect(str(manifest))
    try:
        conn.execute(
            "UPDATE migration_manifest SET is_locked = 1 WHERE source_path = ?",
            (source_path,),
        )
        conn.commit()
    finally:
        conn.close()


def _make_real_file_manifest(tmp_path: Path) -> tuple[Path, Path, Path]:
    """Create two real JPEG files in a sub-directory and a manifest pointing to them.

    Files are placed in tmp_path/photos/ so the allowed root registered is
    tmp_path/photos/, NOT tmp_path itself. This lets the negative test place a
    "secret" file directly under tmp_path (outside the manifest root) to verify
    the traversal guard denies it.

    Returns (manifest_path, jpg1_path, jpg2_path).
    Two files in one group so the group survives the singleton-skip.
    """
    from PIL import Image as PILImage
    photos_dir = tmp_path / "photos"
    photos_dir.mkdir()
    jpg1 = photos_dir / "ref.jpg"
    jpg2 = photos_dir / "dup.jpg"
    PILImage.new("RGB", (8, 8)).save(str(jpg1), "JPEG")
    PILImage.new("RGB", (8, 8), color=(128, 0, 0)).save(str(jpg2), "JPEG")

    manifest = _make_manifest(tmp_path, [
        {
            "source_path": str(jpg1),
            "action": "",
            "group_id": "/g/real",
            "outcome": "",
            "file_size_bytes": jpg1.stat().st_size,
        },
        {
            "source_path": str(jpg2),
            "action": "REVIEW_DUPLICATE",
            "group_id": "/g/real",
            "hamming_distance": 4,
            "outcome": "",
            "file_size_bytes": jpg2.stat().st_size,
        },
    ])
    return manifest, jpg1, jpg2


# ---------------------------------------------------------------------------
# Fixture
# ---------------------------------------------------------------------------

@pytest.fixture()
def client():
    """Fresh TestClient per test."""
    app = create_app()
    with TestClient(app, raise_server_exceptions=True) as c:
        yield c


# ---------------------------------------------------------------------------
# GET /api/manifest
# ---------------------------------------------------------------------------

class TestGetManifest:
    def test_happy_path_returns_200(self, client, tmp_path):
        manifest = _make_pair(tmp_path)
        resp = client.get("/api/manifest", params={"path": str(manifest)})
        assert resp.status_code == 200
        body = resp.json()
        assert body["total_groups"] == 1
        assert body["total_files"] == 2
        # The browser compares the open question of a group with the user's threshold.
        assert body["confirm_below"] == "high"
        assert {"question", "other_moments"} <= body["groups"][0].keys()
        assert len(body["groups"]) == 1

    def test_empty_path_returns_400(self, client):
        resp = client.get("/api/manifest", params={"path": ""})
        assert resp.status_code == 400

    def test_missing_path_param_returns_400(self, client):
        # FastAPI default for path="" gives 400 from our check
        resp = client.get("/api/manifest")
        assert resp.status_code == 400

    def test_missing_file_returns_404(self, client, tmp_path):
        resp = client.get("/api/manifest", params={"path": str(tmp_path / "no.sqlite")})
        assert resp.status_code == 404

    def test_response_has_expected_keys(self, client, tmp_path):
        manifest = _make_pair(tmp_path)
        resp = client.get("/api/manifest", params={"path": str(manifest)})
        body = resp.json()
        assert "manifest_path" in body
        assert "groups" in body
        assert "total_groups" in body
        assert "total_files" in body

    def test_allowed_roots_populated_after_load(self, client, tmp_path):
        """After GET /api/manifest, app.state.allowed_roots must be non-empty."""
        manifest = _make_pair(tmp_path)
        resp = client.get("/api/manifest", params={"path": str(manifest)})
        assert resp.status_code == 200
        allowed: list = client.app.state.allowed_roots
        assert len(allowed) > 0, "allowed_roots must be populated after manifest load"

    def test_non_manifest_sqlite_returns_422(self, client, tmp_path):
        """A .sqlite file that is not a valid manifest must return 422 (not 500).

        Catches the case where the file exists on disk but sqlite can't open
        a valid manifest schema — e.g. a plaintext file with a .sqlite extension.
        """
        junk = tmp_path / "junk.sqlite"
        junk.write_text("not a sqlite file at all", encoding="utf-8")
        resp = client.get("/api/manifest", params={"path": str(junk)})
        assert resp.status_code == 422

    def test_all_singleton_manifest_returns_empty_groups(self, client, tmp_path):
        """A manifest whose every group has only one member yields 0 groups after load.

        singleton-skip: groups with < 2 survivors are dropped by MainVM.
        """
        # Three rows, each in its own distinct group_id — all singletons.
        manifest = _make_manifest(tmp_path, [
            {
                "source_path": "/a/file1.jpg",
                "action": "",
                "group_id": "/g/solo1",
                "outcome": "",
                "file_size_bytes": 100,
            },
            {
                "source_path": "/b/file2.jpg",
                "action": "",
                "group_id": "/g/solo2",
                "outcome": "",
                "file_size_bytes": 100,
            },
        ])
        resp = client.get("/api/manifest", params={"path": str(manifest)})
        assert resp.status_code == 200
        body = resp.json()
        assert body["total_groups"] == 0
        assert body["groups"] == []


# ---------------------------------------------------------------------------
# PATCH /api/decision
# ---------------------------------------------------------------------------

class TestPatchDecision:
    def test_happy_path_returns_updated_count(self, client, tmp_path):
        manifest = _make_pair(tmp_path)
        resp = client.patch("/api/decision", json={
            "manifest_path": str(manifest),
            "decisions": [{"file_path": "/photos/dup.jpg", "decision": "delete"}],
        })
        assert resp.status_code == 200
        assert resp.json()["updated"] == 1

    def test_multiple_decisions(self, client, tmp_path):
        manifest = _make_pair(tmp_path)
        resp = client.patch("/api/decision", json={
            "manifest_path": str(manifest),
            "decisions": [
                {"file_path": "/photos/ref.jpg", "decision": ""},
                {"file_path": "/photos/dup.jpg", "decision": "delete"},
            ],
        })
        assert resp.status_code == 200
        assert resp.json()["updated"] == 2

    def test_invalid_decision_returns_400(self, client, tmp_path):
        manifest = _make_pair(tmp_path)
        resp = client.patch("/api/decision", json={
            "manifest_path": str(manifest),
            "decisions": [{"file_path": "/photos/dup.jpg", "decision": "BOGUS"}],
        })
        assert resp.status_code == 400
        assert "BOGUS" in resp.json()["detail"] or "Invalid decision" in resp.json()["detail"]

    def test_bogus_manifest_path_returns_404(self, client, tmp_path):
        """PATCH /api/decision with a non-existent manifest_path must return 404.

        Without _require_manifest, sqlite3.connect() would silently CREATE the
        file and then fail on the missing schema — this test catches that regression.
        """
        bogus = str(tmp_path / "does_not_exist.sqlite")
        resp = client.patch("/api/decision", json={
            "manifest_path": bogus,
            "decisions": [{"file_path": "/photos/dup.jpg", "decision": "delete"}],
        })
        assert resp.status_code == 404
        # Verify the bogus path was NOT silently created on disk.
        assert not Path(bogus).exists(), (
            "sqlite3.connect() must not silently create a manifest file on PATCH"
        )


# ---------------------------------------------------------------------------
# PATCH /api/decision — locked-rows gate (#733, Qt parity)
# ---------------------------------------------------------------------------

class TestPatchDecisionLockedRowGate:
    def test_locked_row_without_flags_returns_409(self, client, tmp_path):
        manifest = _make_pair_with_lock(tmp_path)
        resp = client.patch("/api/decision", json={
            "manifest_path": str(manifest),
            "decisions": [{"file_path": "/photos/ref.jpg", "decision": "delete"}],
        })
        assert resp.status_code == 409, resp.text
        detail = resp.json()["detail"]
        assert detail["code"] == "locked_paths"
        assert detail["locked_paths"] == ["/photos/ref.jpg"]
        assert detail["matched_total"] == 1
        # DB must be UNCHANGED.
        assert _read_field(manifest, "user_decision")["/photos/ref.jpg"] == ""

    def test_confirmed_locked_applies_decision_and_unlocks(self, client, tmp_path):
        manifest = _make_pair_with_lock(tmp_path)
        resp = client.patch("/api/decision", json={
            "manifest_path": str(manifest),
            "decisions": [{"file_path": "/photos/ref.jpg", "decision": "delete"}],
            "confirmed_locked": ["/photos/ref.jpg"],
        })
        assert resp.status_code == 200, resp.text
        assert resp.json()["updated"] == 1
        assert _read_field(manifest, "user_decision")["/photos/ref.jpg"] == "delete"
        assert _read_field(manifest, "is_locked")["/photos/ref.jpg"] == 0

    def test_two_locked_rows_both_named_are_written_and_unlocked(self, client, tmp_path):
        """H1: the reopened dialog names every row confirmed so far. Naming both
        locked rows writes both and clears both locks in one request."""
        manifest = _make_pair_with_lock(tmp_path)
        _set_locked(manifest, "/photos/dup.jpg")
        resp = client.patch("/api/decision", json={
            "manifest_path": str(manifest),
            "decisions": [
                {"file_path": "/photos/ref.jpg", "decision": "delete"},
                {"file_path": "/photos/dup.jpg", "decision": "delete"},
            ],
            "confirmed_locked": ["/photos/ref.jpg", "/photos/dup.jpg"],
        })
        assert resp.status_code == 200, resp.text
        assert resp.json()["updated"] == 2
        assert _read_field(manifest, "user_decision") == {
            "/photos/ref.jpg": "delete", "/photos/dup.jpg": "delete",
        }
        assert _read_field(manifest, "is_locked") == {
            "/photos/ref.jpg": 0, "/photos/dup.jpg": 0,
        }

    def test_force_locked_alone_never_writes_a_locked_row(self, client, tmp_path):
        """DecisionUpdate no longer offers force_locked. Pydantic ignores the
        unknown field, so the request runs unforced: 409, nothing written."""
        manifest = _make_pair_with_lock(tmp_path)
        resp = client.patch("/api/decision", json={
            "manifest_path": str(manifest),
            "decisions": [{"file_path": "/photos/ref.jpg", "decision": "delete"}],
            "force_locked": True,
        })
        assert resp.status_code == 409, resp.text
        assert resp.json()["detail"]["locked_paths"] == ["/photos/ref.jpg"]
        assert _read_field(manifest, "user_decision")["/photos/ref.jpg"] == ""
        assert _read_field(manifest, "is_locked")["/photos/ref.jpg"] == 1

    def test_row_locked_after_the_dialog_gets_a_second_409(self, client, tmp_path):
        """D7 / B-2: the dialog named ref.jpg. dup.jpg was locked after the
        dialog opened, so it is not named and answers a second 409 for itself
        only. Nothing is written, not even the named row."""
        manifest = _make_pair_with_lock(tmp_path)
        _set_locked(manifest, "/photos/dup.jpg")
        resp = client.patch("/api/decision", json={
            "manifest_path": str(manifest),
            "decisions": [
                {"file_path": "/photos/ref.jpg", "decision": "delete"},
                {"file_path": "/photos/dup.jpg", "decision": "delete"},
            ],
            "confirmed_locked": ["/photos/ref.jpg"],
        })
        assert resp.status_code == 409, resp.text
        detail = resp.json()["detail"]
        assert detail["code"] == "locked_paths"
        assert detail["locked_paths"] == ["/photos/dup.jpg"]
        assert _read_field(manifest, "user_decision") == {
            "/photos/ref.jpg": "", "/photos/dup.jpg": "",
        }
        assert _read_field(manifest, "is_locked") == {
            "/photos/ref.jpg": 1, "/photos/dup.jpg": 1,
        }

    def test_confirmed_locked_and_skip_locked_is_422(self, client, tmp_path):
        manifest = _make_pair_with_lock(tmp_path)
        resp = client.patch("/api/decision", json={
            "manifest_path": str(manifest),
            "decisions": [{"file_path": "/photos/ref.jpg", "decision": "delete"}],
            "confirmed_locked": ["/photos/ref.jpg"],
            "skip_locked": True,
        })
        assert resp.status_code == 422, resp.text
        assert _read_field(manifest, "user_decision")["/photos/ref.jpg"] == ""

    def test_confirmed_locked_naming_an_unlocked_row_is_harmless(self, client, tmp_path):
        manifest = _make_pair_with_lock(tmp_path)
        resp = client.patch("/api/decision", json={
            "manifest_path": str(manifest),
            "decisions": [{"file_path": "/photos/dup.jpg", "decision": "delete"}],
            "confirmed_locked": ["/photos/dup.jpg"],
        })
        assert resp.status_code == 200, resp.text
        assert resp.json()["updated"] == 1
        assert _read_field(manifest, "user_decision")["/photos/dup.jpg"] == "delete"
        assert _read_field(manifest, "is_locked")["/photos/ref.jpg"] == 1

    def test_skip_locked_writes_unlocked_only(self, client, tmp_path):
        manifest = _make_pair_with_lock(tmp_path)
        resp = client.patch("/api/decision", json={
            "manifest_path": str(manifest),
            "decisions": [
                {"file_path": "/photos/ref.jpg", "decision": "delete"},
                {"file_path": "/photos/dup.jpg", "decision": "delete"},
            ],
            "skip_locked": True,
        })
        assert resp.status_code == 200, resp.text
        assert resp.json()["updated"] == 1
        decisions = _read_field(manifest, "user_decision")
        locks = _read_field(manifest, "is_locked")
        # Locked ref.jpg is untouched.
        assert decisions["/photos/ref.jpg"] == ""
        assert locks["/photos/ref.jpg"] == 1
        # Unlocked dup.jpg got the decision.
        assert decisions["/photos/dup.jpg"] == "delete"


# ---------------------------------------------------------------------------
# PATCH /api/decision — per-row ``locked`` (A7, design 3.3 step 2-4)
# ---------------------------------------------------------------------------

class TestPatchDecisionPerRowLock:
    """``DecisionItem.locked``: None keeps today's behaviour, True locks the
    row in the same statement as its decision, False unlocks it (confirmed
    when the row is locked; a no-op on an unlocked row)."""

    def test_locked_none_is_todays_behaviour_and_leaves_an_unlocked_row_alone(
        self, client, tmp_path
    ):
        manifest = _make_pair_with_lock(tmp_path)
        resp = client.patch("/api/decision", json={
            "manifest_path": str(manifest),
            "decisions": [{"file_path": "/photos/dup.jpg", "decision": "delete", "locked": None}],
        })
        assert resp.status_code == 200, resp.text
        assert _read_field(manifest, "user_decision")["/photos/dup.jpg"] == "delete"
        assert _read_field(manifest, "is_locked")["/photos/dup.jpg"] == 0

    def test_locked_true_locks_an_unlocked_row_in_the_same_write(self, client, tmp_path):
        """Red before A7: the field was ignored, so the row stayed unlocked.
        Setting a lock never needs confirmation."""
        manifest = _make_pair_with_lock(tmp_path)
        resp = client.patch("/api/decision", json={
            "manifest_path": str(manifest),
            "decisions": [{"file_path": "/photos/dup.jpg", "decision": "delete", "locked": True}],
        })
        assert resp.status_code == 200, resp.text
        assert _read_field(manifest, "user_decision")["/photos/dup.jpg"] == "delete"
        assert _read_field(manifest, "is_locked")["/photos/dup.jpg"] == 1

    def test_locked_false_on_an_unlocked_row_is_a_no_op_not_a_refusal(self, client, tmp_path):
        """The rev-1 trap: an Undo of a toolbar write sends locked:false on rows
        that were never locked. That must write the decision and leave the lock."""
        manifest = _make_pair_with_lock(tmp_path)
        resp = client.patch("/api/decision", json={
            "manifest_path": str(manifest),
            "decisions": [{"file_path": "/photos/dup.jpg", "decision": "", "locked": False}],
        })
        assert resp.status_code == 200, resp.text
        assert _read_field(manifest, "user_decision")["/photos/dup.jpg"] == ""
        assert _read_field(manifest, "is_locked")["/photos/dup.jpg"] == 0

    def test_locked_false_on_a_named_locked_row_unlocks_it(self, client, tmp_path):
        manifest = _make_pair_with_lock(tmp_path)
        resp = client.patch("/api/decision", json={
            "manifest_path": str(manifest),
            "decisions": [{"file_path": "/photos/ref.jpg", "decision": "", "locked": False}],
            "confirmed_locked": ["/photos/ref.jpg"],
        })
        assert resp.status_code == 200, resp.text
        assert _read_field(manifest, "is_locked")["/photos/ref.jpg"] == 0

    def test_locked_false_on_an_unnamed_locked_row_is_409_and_writes_nothing(
        self, client, tmp_path
    ):
        """A row locked after the toast and not named: the Undo gets a 409
        naming it, and neither its decision nor its lock is written."""
        manifest = _make_pair_with_lock(tmp_path)
        resp = client.patch("/api/decision", json={
            "manifest_path": str(manifest),
            "decisions": [{"file_path": "/photos/ref.jpg", "decision": "", "locked": False}],
        })
        assert resp.status_code == 409, resp.text
        assert resp.json()["detail"]["locked_paths"] == ["/photos/ref.jpg"]
        assert _read_field(manifest, "is_locked")["/photos/ref.jpg"] == 1

    def test_locked_true_keeps_a_named_locked_row_locked(self, client, tmp_path):
        """A pre-locked keeper confirmed by name keeps its lock: lock_after True
        wins over the confirmed-unlock branch of the SQL."""
        manifest = _make_pair_with_lock(tmp_path)
        resp = client.patch("/api/decision", json={
            "manifest_path": str(manifest),
            "decisions": [{"file_path": "/photos/ref.jpg", "decision": "", "locked": True}],
            "confirmed_locked": ["/photos/ref.jpg"],
        })
        assert resp.status_code == 200, resp.text
        assert _read_field(manifest, "is_locked")["/photos/ref.jpg"] == 1


# ---------------------------------------------------------------------------
# PATCH /api/lock
# ---------------------------------------------------------------------------

class TestPatchLock:
    def test_lock_returns_updated_count(self, client, tmp_path):
        manifest = _make_pair(tmp_path)
        resp = client.patch("/api/lock", json={
            "manifest_path": str(manifest),
            "locks": [{"file_path": "/photos/ref.jpg", "locked": True}],
        })
        assert resp.status_code == 200
        assert resp.json()["updated"] == 1

    def test_unlock_also_works(self, client, tmp_path):
        manifest = _make_pair(tmp_path)
        resp = client.patch("/api/lock", json={
            "manifest_path": str(manifest),
            "locks": [{"file_path": "/photos/ref.jpg", "locked": False}],
        })
        assert resp.status_code == 200
        assert resp.json()["updated"] == 1

    def test_bogus_manifest_path_returns_404(self, client, tmp_path):
        """PATCH /api/lock with a non-existent manifest_path must return 404.

        Mirrors the decision test: _require_manifest prevents silent file creation.
        """
        bogus = str(tmp_path / "does_not_exist.sqlite")
        resp = client.patch("/api/lock", json={
            "manifest_path": bogus,
            "locks": [{"file_path": "/photos/ref.jpg", "locked": True}],
        })
        assert resp.status_code == 404
        assert not Path(bogus).exists(), (
            "sqlite3.connect() must not silently create a manifest file on PATCH"
        )


# ---------------------------------------------------------------------------
# End-to-end: allowed_roots authorization chain (Fix 7)
# ---------------------------------------------------------------------------

class TestAllowedRootsEndToEnd:
    """Prove the full load→roots→serve authorization chain works correctly.

    The old test only asserted len(allowed_roots) > 0 — it missed the case
    where the image route still denied requests because the path wasn't truly
    under any registered root.
    """

    def test_image_served_after_manifest_load(self, tmp_path):
        """A file from a loaded manifest must be serveable via GET /api/image."""
        manifest, jpg1, jpg2 = _make_real_file_manifest(tmp_path)
        app = create_app()
        with TestClient(app, raise_server_exceptions=True) as client:
            # Load the manifest — this populates allowed_roots.
            resp = client.get("/api/manifest", params={"path": str(manifest)})
            assert resp.status_code == 200, f"manifest load failed: {resp.text}"

            # Now the image route must serve a file that IS in the manifest.
            resp2 = client.get("/api/image", params={"path": str(jpg1), "size": 64})
            assert resp2.status_code == 200, (
                f"Image route returned {resp2.status_code} for a file that should be "
                f"allowed by allowed_roots. Body: {resp2.text}"
            )
            assert resp2.headers["content-type"].startswith("image/"), (
                "Expected image/jpeg content-type"
            )

    def test_image_denied_outside_manifest_root(self, tmp_path):
        """A file NOT in any loaded manifest must return 403 from GET /api/image.

        This is the load-bearing security test — it verifies the traversal guard
        actually denies non-manifest paths, not just that allowed_roots is non-empty.

        _make_real_file_manifest places real images under tmp_path/photos/, so the
        registered allowed root is tmp_path/photos/.  A file directly under tmp_path
        (not under photos/) is therefore OUTSIDE any allowed root and must be denied.
        """
        manifest, jpg1, jpg2 = _make_real_file_manifest(tmp_path)

        # Place a "secret" JPEG directly in tmp_path — NOT under tmp_path/photos/
        # (the registered root), so it is outside the allowed root.
        from PIL import Image as PILImage
        outside_jpg = tmp_path / "secret.jpg"
        PILImage.new("RGB", (8, 8), color=(0, 255, 0)).save(str(outside_jpg), "JPEG")

        app = create_app()
        with TestClient(app, raise_server_exceptions=True) as client:
            # Load the manifest — registers tmp_path/photos/ as an allowed root.
            resp = client.get("/api/manifest", params={"path": str(manifest)})
            assert resp.status_code == 200

            # secret.jpg is in tmp_path, not in tmp_path/photos/ → must be denied.
            resp2 = client.get("/api/image", params={"path": str(outside_jpg), "size": 64})
            assert resp2.status_code == 403, (
                f"Expected 403 for path outside allowed roots but got {resp2.status_code}"
            )
