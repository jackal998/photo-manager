"""Tests for GET /api/settings and PATCH /api/settings."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.web.main import create_app
from app.web.routes.settings import _WEB_SETTINGS_KEYS


@pytest.fixture()
def tmp_settings(tmp_path: Path) -> Path:
    """Write a temporary settings.json and point PHOTO_MANAGER_HOME at it."""
    settings_file = tmp_path / "settings.json"
    settings_file.write_text(json.dumps({"ui": {"theme": "light"}}), encoding="utf-8")
    return settings_file


@pytest.fixture()
def client(tmp_settings: Path, monkeypatch):
    """TestClient with PHOTO_MANAGER_HOME pointing at tmp settings dir.

    The settings route resolves:
      PHOTO_MANAGER_HOME (relative to repo root) → settings.json

    We set PHOTO_MANAGER_HOME to an absolute path that results in
    tmp_settings.parent being used as config_home.
    """
    # The route builds: repo_root / home_env / "settings.json"
    # We want config_home = tmp_settings.parent so we need home_env
    # to be a relative path such that repo_root / home_env == tmp_settings.parent.
    # Easiest: set PHOTO_MANAGER_HOME to an absolute-like relative path pointing
    # to the parent directory, then patch Path.resolve to return it.
    # Simpler: use the PHOTO_MANAGER_HOME env var as an absolute path —
    # the route does (repo_root / home_env).resolve(), which on an absolute
    # home_env just resolves to home_env itself.
    monkeypatch.setenv("PHOTO_MANAGER_HOME", str(tmp_settings.parent))
    app = create_app()
    with TestClient(app, raise_server_exceptions=True) as c:
        yield c


class TestGetSettings:
    def test_returns_200_and_dict(self, client):
        resp = client.get("/api/settings")
        assert resp.status_code == 200
        body = resp.json()
        assert isinstance(body, dict)

    def test_returns_only_allowlisted_keys(self, client):
        """GET must not leak any key outside the allowlist."""
        resp = client.get("/api/settings")
        assert resp.status_code == 200
        body = resp.json()
        for key in body:
            assert key in _WEB_SETTINGS_KEYS, (
                f"GET /api/settings returned non-allowlisted key: {key!r}"
            )

    def test_allowlisted_keys_present(self, client):
        """All allowlisted keys must appear in the response (value may be None)."""
        resp = client.get("/api/settings")
        body = resp.json()
        for key in _WEB_SETTINGS_KEYS:
            assert key in body, f"Allowlisted key {key!r} missing from GET response"

    def test_does_not_leak_raw_settings(self, client):
        """Keys NOT in the allowlist (e.g. raw nested keys) must not appear."""
        resp = client.get("/api/settings")
        body = resp.json()
        # Our tmp settings.json has {"ui": {"theme": "light"}} — the raw "ui"
        # top-level key must NOT be present (only dotted allowlisted paths are).
        assert "ui" not in body, (
            "Raw top-level 'ui' key leaked — GET must return only allowlisted dotted paths"
        )


class TestPatchSettings:
    def test_round_trip_allowlisted_key(self, client, tmp_settings: Path):
        """PATCH an allowlisted key and verify it round-trips through GET."""
        resp = client.patch("/api/settings", json={
            "updates": {"sorting.defaults": [["score", False]]}
        })
        assert resp.status_code == 200
        assert resp.json()["updated"] == 1

        resp2 = client.get("/api/settings")
        body = resp2.json()
        assert body["sorting.defaults"] == [["score", False]]

    def test_non_allowlisted_key_returns_400(self, client):
        """PATCH with a key not in the allowlist must return 400 and not write."""
        resp = client.patch("/api/settings", json={
            "updates": {"secret.token": "hunter2"}
        })
        assert resp.status_code == 400
        assert "secret.token" in resp.json()["detail"]

    def test_non_allowlisted_key_is_not_written(self, client, tmp_settings: Path):
        """A rejected PATCH must not persist the bad key to disk."""
        client.patch("/api/settings", json={
            "updates": {"secret.token": "hunter2"}
        })
        raw = json.loads(tmp_settings.read_text(encoding="utf-8"))
        # Confirm the key was never written — walk nested raw dict
        assert "secret" not in raw, (
            "Non-allowlisted key 'secret.token' was written despite 400 response"
        )

    def test_mixed_batch_rejected_entirely(self, client):
        """If any key in a batch is not allowlisted, the whole PATCH is rejected."""
        resp = client.patch("/api/settings", json={
            "updates": {
                "sorting.defaults": [["score", False]],
                "bad.key": "evil",
            }
        })
        assert resp.status_code == 400

    def test_multiple_allowlisted_updates(self, client):
        resp = client.patch("/api/settings", json={
            "updates": {
                "sorting.defaults": [["score", False]],
                "ui.prune_singletons": True,
            }
        })
        assert resp.status_code == 200
        assert resp.json()["updated"] == 2

    def test_scan_sources_round_trip(self, client, tmp_settings: Path):
        """sources.list (list-of-dicts) + sources.output round-trip (s23a/s23b).

        This is the ScanDialog source-persistence contract: the web dialog
        writes the same shape the Qt ScanDialog._save_to_settings does — a
        list of {"path", "recursive"} entries plus an output string. A scalar
        round-trip (test_round_trip_allowlisted_key) wouldn't catch a list
        value being mishandled by JsonSettings.set at a dotted key.
        """
        sources = [
            {"path": "/photos/unique", "recursive": True},
            {"path": "/photos/near-dups", "recursive": False},
        ]
        resp = client.patch("/api/settings", json={
            "updates": {
                "sources.list": sources,
                "sources.output": "out/scan.db",
            }
        })
        assert resp.status_code == 200
        assert resp.json()["updated"] == 2

        body = client.get("/api/settings").json()
        assert body["sources.list"] == sources
        assert body["sources.output"] == "out/scan.db"

        # And the recursive flags survived per-entry (the row-level contract).
        on_disk = json.loads(tmp_settings.read_text(encoding="utf-8"))
        assert on_disk["sources"]["list"] == sources
        assert on_disk["sources"]["output"] == "out/scan.db"

    def test_exif_workers_round_trip(self, client, tmp_settings: Path):
        """scan.exif_workers (#652) is PATCH-writable and GET-readable — the
        allowlist entry that lets POST /api/scan's resolved_with() read this
        value back is useless if the web UI can't write it in the first place.
        """
        resp = client.patch("/api/settings", json={
            "updates": {"scan.exif_workers": 6}
        })
        assert resp.status_code == 200
        assert resp.json()["updated"] == 1

        body = client.get("/api/settings").json()
        assert body["scan.exif_workers"] == 6

        on_disk = json.loads(tmp_settings.read_text(encoding="utf-8"))
        assert on_disk["scan"]["exif_workers"] == 6

    def test_confirm_below_round_trip(self, client, tmp_settings: Path):
        """scan.auto_select.confirm_below (PR-3) is PATCH-writable and reads back
        as "high" when unset (the server default), then "medium" once written.
        The ScanDialog select depends on both halves of this contract."""
        assert client.get("/api/settings").json()["scan.auto_select.confirm_below"] == "high"

        resp = client.patch("/api/settings", json={
            "updates": {"scan.auto_select.confirm_below": "medium"}
        })
        assert resp.status_code == 200
        assert client.get("/api/settings").json()["scan.auto_select.confirm_below"] == "medium"
        on_disk = json.loads(tmp_settings.read_text(encoding="utf-8"))
        assert on_disk["scan"]["auto_select"]["confirm_below"] == "medium"

    def test_auto_select_rules_round_trip(self, client, tmp_settings: Path):
        """PR-4a — scan.auto_select.rules reads the default object when unset,
        round-trips a PATCH, and lands under scan.auto_select.rules on disk."""
        defaults = {"B3": True, "B4": True, "B5": True, "B6": True, "B7": False}
        assert client.get("/api/settings").json()["scan.auto_select.rules"] == defaults

        patched = {"B3": True, "B4": True, "B5": True, "B6": True, "B7": True}
        resp = client.patch("/api/settings", json={
            "updates": {"scan.auto_select.rules": patched}
        })
        assert resp.status_code == 200
        assert client.get("/api/settings").json()["scan.auto_select.rules"] == patched
        on_disk = json.loads(tmp_settings.read_text(encoding="utf-8"))
        assert on_disk["scan"]["auto_select"]["rules"] == patched

    def test_a_page_from_before_saves_its_rules_with_the_retired_b8(self, client):
        """Catches: the old page sends all six in one object, and none of them is saved."""
        sent = {"B3": False, "B4": True, "B5": True, "B6": True, "B7": False, "B8": False}
        assert client.patch(
            "/api/settings", json={"updates": {"scan.auto_select.rules": sent}}
        ).status_code == 200
        assert client.get("/api/settings").json()["scan.auto_select.rules"]["B3"] is False

    def test_auto_select_rules_patch_rejects_junk_and_writes_nothing(
        self, client, tmp_settings: Path
    ):
        """An unknown id or a non-bool value is a 422, and settings.json is untouched."""
        before = tmp_settings.read_text(encoding="utf-8")
        for junk in ({"B9": True}, {"B3": 1}):
            resp = client.patch("/api/settings", json={
                "updates": {"scan.auto_select.rules": junk}
            })
            assert resp.status_code == 422, junk
        assert tmp_settings.read_text(encoding="utf-8") == before

    def test_burst_grouping_round_trip_and_junk(self, client, tmp_settings: Path):
        """GROUPING 20 - the burst mode reads "camera_run" when unset, round-trips a
        PATCH, and an unknown value is a 422 that writes nothing."""
        key = "scan.burst_grouping"
        assert client.get("/api/settings").json()[key] == "camera_run"
        assert client.patch(
            "/api/settings", json={"updates": {key: "content"}}
        ).status_code == 200
        assert client.get("/api/settings").json()[key] == "content"
        before = tmp_settings.read_text(encoding="utf-8")
        for junk in ("always", True, None):
            resp = client.patch("/api/settings", json={"updates": {key: junk}})
            assert resp.status_code == 422, junk
        assert tmp_settings.read_text(encoding="utf-8") == before

    def test_decide_view_keys_seen_round_trip_and_junk(self, client):
        """The keys panel of "Decide one by one" opens by itself once: "seen" is
        false when unset and stays true after the view has written it."""
        key = "ui.decide_view.keys_seen"
        assert client.get("/api/settings").json()[key] is False
        assert client.patch(
            "/api/settings", json={"updates": {key: True}}
        ).status_code == 200
        for junk in ("yes", 1, None):
            resp = client.patch("/api/settings", json={"updates": {key: junk}})
            assert resp.status_code == 422, junk
        assert client.get("/api/settings").json()[key] is True

    @pytest.mark.parametrize("stored", [True, False])
    def test_a_file_with_the_removed_cloud_switch_still_works(self, client, tmp_settings: Path, stored: bool):
        """Versions before wrote scan.cloud_analysis_opt_in. The key is not offered any
        more, and it is no reason to lose another setting."""
        old = {"cloud_analysis_opt_in": stored, "burst_grouping": "content"}
        tmp_settings.write_text(json.dumps({"scan": old, "ui": {"locale": "zh_TW"}}), encoding="utf-8")

        served = client.get("/api/settings").json()
        assert "scan.cloud_analysis_opt_in" not in served
        assert (served["ui.locale"], served["scan.burst_grouping"]) == ("zh_TW", "content")
        assert client.patch("/api/settings", json={"updates": {
            "scan.burst_grouping": "camera_run", "sources.output": "list.sqlite",
        }}).status_code == 200
        served = client.get("/api/settings").json()
        assert (served["ui.locale"], served["scan.burst_grouping"], served["sources.output"]) == (
            "zh_TW", "camera_run", "list.sqlite")

        # A page from before the update sends the switch in a request of its own.
        before = tmp_settings.read_text(encoding="utf-8")
        answer = client.patch("/api/settings", json={"updates": {"scan.cloud_analysis_opt_in": True}})
        assert answer.status_code == 400
        assert answer.json()["detail"] == "settings key not writable: 'scan.cloud_analysis_opt_in'"
        assert tmp_settings.read_text(encoding="utf-8") == before

    def test_recent_patterns_round_trip(self, client, tmp_settings: Path):
        """ui.action_dialog.recent_patterns (#741 sub-item B) round-trips a
        list of [field-or-null, pattern] 2-element arrays — the JSON shape
        of the Qt select_dialog.py (field, pattern) tuple list. A scalar
        round-trip (test_round_trip_allowlisted_key) wouldn't catch a
        nested-list-with-null value being mishandled by JsonSettings.set.
        """
        entries = [["File Name", "IMG"], [None, "legacy_pattern"]]
        resp = client.patch("/api/settings", json={
            "updates": {"ui.action_dialog.recent_patterns": entries}
        })
        assert resp.status_code == 200
        assert resp.json()["updated"] == 1

        body = client.get("/api/settings").json()
        assert body["ui.action_dialog.recent_patterns"] == entries

        on_disk = json.loads(tmp_settings.read_text(encoding="utf-8"))
        assert on_disk["ui"]["action_dialog"]["recent_patterns"] == entries


class TestNonDictIntermediate658:
    def test_patch_returns_422_when_intermediate_is_scalar(
        self, client, tmp_settings: Path
    ):
        # Seed a scalar where the "ui" subtree belongs; PATCHing an
        # allowlisted dotted key under it must surface JsonSettings' #658
        # TypeError as a 422 — the old stack silently rewrote {"ui": ...}
        # to a dict and answered 200 {updated: 1}.
        tmp_settings.write_text(json.dumps({"ui": "light"}), encoding="utf-8")
        resp = client.patch(
            "/api/settings", json={"updates": {"ui.locale": "zh-TW"}}
        )
        assert resp.status_code == 422
        assert "ui" in resp.json()["detail"]
        # And the file is untouched — no partial restructure was persisted.
        assert json.loads(tmp_settings.read_text(encoding="utf-8")) == {"ui": "light"}
