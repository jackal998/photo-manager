"""Tests for scanner/walker.py — directory walking and Live Photo pairing."""

from __future__ import annotations

import contextlib
import itertools
import os
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image


def _write_jpeg(path: Path) -> None:
    Image.new("RGB", (16, 16), (128, 128, 128)).save(path, "JPEG")


def _write_mov(path: Path) -> None:
    # Minimal ftyp box that looks like a QuickTime MOV
    path.write_bytes(b"\x00\x00\x00\x08ftyp" + b"qt  ")


class TestScanSources:
    def test_missing_source_raises(self, tmp_path):
        from scanner.walker import scan_sources
        with pytest.raises(FileNotFoundError, match="Source directory not found"):
            scan_sources({"label": tmp_path / "nonexistent"})

    def test_finds_jpeg_files(self, tmp_path):
        from scanner.walker import scan_sources
        _write_jpeg(tmp_path / "photo.jpg")
        records = scan_sources({"test": tmp_path})
        paths = [r.path for r in records]
        assert tmp_path / "photo.jpg" in paths

    def test_skips_thumbs_db(self, tmp_path):
        from scanner.walker import scan_sources
        (tmp_path / "Thumbs.db").write_bytes(b"db")
        (tmp_path / "thumbs.db").write_bytes(b"db")
        records = scan_sources({"test": tmp_path})
        assert not records

    def test_skips_json_sidecars(self, tmp_path):
        from scanner.walker import scan_sources
        (tmp_path / "photo.jpg.json").write_text("{}", encoding="utf-8")
        records = scan_sources({"test": tmp_path})
        assert not records

    def test_skips_symlinked_file(self, tmp_path):
        """Files reached via a symlink/junction are excluded from the manifest.

        Without this guard, the recycle-bin step would later route files outside
        the configured source root through send2trash.
        """
        from scanner.walker import scan_sources

        outside = tmp_path / "outside"
        outside.mkdir()
        real = outside / "real.jpg"
        _write_jpeg(real)

        source = tmp_path / "source"
        source.mkdir()
        _write_jpeg(source / "regular.jpg")

        link = source / "link.jpg"
        try:
            link.symlink_to(real)
        except (OSError, NotImplementedError) as exc:
            pytest.skip(f"symlink creation not permitted in this environment: {exc}")

        records = scan_sources({"test": source})
        names = [r.path.name for r in records]

        assert "regular.jpg" in names
        assert "link.jpg" not in names

    def test_skips_files_under_symlinked_dir(self, tmp_path):
        """Files inside a symlinked/junctioned subdirectory are excluded too."""
        from scanner.walker import scan_sources

        outside = tmp_path / "outside"
        outside.mkdir()
        _write_jpeg(outside / "buried.jpg")

        source = tmp_path / "source"
        source.mkdir()
        _write_jpeg(source / "kept.jpg")

        link_dir = source / "linked_sub"
        try:
            link_dir.symlink_to(outside, target_is_directory=True)
        except (OSError, NotImplementedError) as exc:
            pytest.skip(f"symlink creation not permitted in this environment: {exc}")

        records = scan_sources({"test": source})
        names = [r.path.name for r in records]

        assert "kept.jpg" in names
        assert "buried.jpg" not in names

    def test_skips_files_when_path_reports_as_symlink(self, tmp_path, monkeypatch):
        """Mock-driven coverage so the skip-symlink guard runs even where
        actually creating a symlink requires admin/developer mode (Windows).
        """
        from pathlib import Path

        from scanner.walker import scan_sources

        source = tmp_path / "source"
        source.mkdir()
        _write_jpeg(source / "kept.jpg")
        fake_link = source / "fakelink.jpg"
        _write_jpeg(fake_link)

        class _Link(_Entry):
            """As the listing has a link: a file only for who follows it."""

            def __init__(self, inner):
                super().__init__(inner, inner.path, 0)
                self.is_dir = lambda *, follow_symlinks=True: False
                self.is_file = lambda *, follow_symlinks=True: follow_symlinks

        real = os.scandir

        def listing(folder):
            with real(folder) as found:
                return contextlib.nullcontext([_Link(e) if e.name == fake_link.name else e for e in found])

        monkeypatch.setattr("scanner.walker.os.scandir", listing)

        records = scan_sources({"test": source})
        names = [r.path.name for r in records]

        assert "kept.jpg" in names
        assert "fakelink.jpg" not in names

    def test_a_file_costs_no_question_to_the_disk(self, tmp_path, monkeypatch):
        """On a NAS each one is a trip there and back. The walk asked for the file and for
        every folder above it, minutes for 7,000 files."""
        from scanner.walker import scan_sources

        deep = tmp_path / "a" / "b" / "c" / "d"
        deep.mkdir(parents=True)
        for number in range(20):
            _write_jpeg(deep / f"{number}.jpg")
        asked = []
        for name in ("stat", "lstat"):
            real = getattr(os, name)
            monkeypatch.setattr(os, name, lambda path, *a, _real=real, **k: (asked.append(path), _real(path, *a, **k))[1])

        assert len(scan_sources({"test": tmp_path})) == 20
        assert not [path for path in asked if str(path).endswith(".jpg")]
        assert len(asked) < 10

    def test_source_label_assigned(self, tmp_path):
        from scanner.walker import scan_sources
        _write_jpeg(tmp_path / "a.jpg")
        records = scan_sources({"mylabel": tmp_path})
        assert all(r.source_label == "mylabel" for r in records)

    def test_recursive_walk(self, tmp_path):
        from scanner.walker import scan_sources
        subdir = tmp_path / "2024" / "event"
        subdir.mkdir(parents=True)
        _write_jpeg(subdir / "photo.jpg")
        records = scan_sources({"test": tmp_path})
        assert len(records) == 1

    def test_multiple_sources(self, tmp_path):
        from scanner.walker import scan_sources
        src_a = tmp_path / "a"
        src_b = tmp_path / "b"
        src_a.mkdir()
        src_b.mkdir()
        _write_jpeg(src_a / "x.jpg")
        _write_jpeg(src_b / "y.jpg")
        records = scan_sources({"alpha": src_a, "beta": src_b})
        labels = {r.source_label for r in records}
        assert labels == {"alpha", "beta"}


class TestScanAbortResilience:
    """#509 — a per-entry ``OSError`` raised DURING traversal must not
    abort the whole scan.

    ``rglob`` is a generator: when recursive descent reaches an
    inaccessible reparse point (broken symlink/junction, e.g.
    ``node_modules\\.bin\\acorn``), ``os.scandir`` raises ``OSError``
    [WinError 1920] *from inside* the generator. The exception
    propagates out of the walker's ``for`` loop, ``ScanWorker.run()``
    emits ``failed``, and the entire scan dies on the first bad entry —
    even though thousands of good files remain.

    The fix swaps ``rglob`` for an ``os.scandir`` stack
    (``_iter_tree``) that wraps each ``entry.is_dir()`` probe in
    ``try/except OSError`` so one bad entry is logged once and skipped
    while the walk keeps going.
    """

    def test_inaccessible_reparse_point_does_not_abort_walk(
        self, tmp_path, monkeypatch
    ):
        """Reproduce the WinError-1920 boundary as a REAL failure: one
        directory entry's ``is_dir()`` raises ``OSError`` (exactly what
        an inaccessible junction does). The walk must SKIP it and still
        return the good files alongside, not raise.
        """
        import os as _os

        from scanner.walker import scan_sources

        _write_jpeg(tmp_path / "good_a.jpg")
        _write_jpeg(tmp_path / "good_b.jpg")
        # A directory entry whose recursive probe will explode.
        bad = tmp_path / "broken_junction"
        bad.mkdir()
        _write_jpeg(bad / "buried.jpg")  # unreachable once is_dir() raises

        real_scandir = _os.scandir

        class _ExplodingEntry:
            """Wraps a real DirEntry but raises OSError on is_dir() —
            the WinError-1920 reparse-point failure mode."""

            def __init__(self, inner):
                self._inner = inner
                self.path = inner.path
                self.name = inner.name

            def is_dir(self, *, follow_symlinks=True):
                raise OSError(
                    1920,
                    "The file cannot be accessed by the system",
                )

            def is_file(self, *, follow_symlinks=True):
                return self._inner.is_file(follow_symlinks=follow_symlinks)

        class _WrappedScandirCtx:
            def __init__(self, path):
                self._it = real_scandir(path)

            def __enter__(self):
                entries = list(self._it)
                wrapped = [
                    _ExplodingEntry(e) if e.name == "broken_junction" else e
                    for e in entries
                ]
                return iter(wrapped)

            def __exit__(self, *exc):
                self._it.close()
                return False

        def fake_scandir(path):
            return _WrappedScandirCtx(path)

        monkeypatch.setattr("scanner.walker.os.scandir", fake_scandir)

        records = scan_sources({"test": tmp_path})
        names = sorted(r.path.name for r in records)
        # The walk continued past the exploding entry: both good files
        # came back, and no exception aborted the scan.
        assert names == ["good_a.jpg", "good_b.jpg"], (
            f"walk should skip the inaccessible entry and keep the good "
            f"files; got {names}"
        )

    def test_unreadable_root_logs_and_returns_empty(self, tmp_path, caplog):
        """If ``os.scandir(root)`` itself raises (whole directory
        inaccessible mid-descent), the walker logs once and returns the
        partial result rather than propagating the OSError."""
        import logging

        from loguru import logger

        from scanner.walker import scan_sources

        _write_jpeg(tmp_path / "top.jpg")
        sub = tmp_path / "locked_sub"
        sub.mkdir()
        _write_jpeg(sub / "inner.jpg")

        import os as _os

        real_scandir = _os.scandir

        def fake_scandir(path):
            if Path(path).name == "locked_sub":
                raise OSError(1920, "The file cannot be accessed by the system")
            return real_scandir(path)

        handler_id = logger.add(caplog.handler, format="{message}", level="WARNING")
        try:
            import unittest.mock as _mock

            with _mock.patch("scanner.walker.os.scandir", fake_scandir):
                with caplog.at_level(logging.WARNING):
                    records = scan_sources({"test": tmp_path})
        finally:
            logger.remove(handler_id)

        names = sorted(r.path.name for r in records)
        # Top-level good file survives; the locked subdir is skipped.
        assert names == ["top.jpg"]
        assert any("locked_sub" in r.message for r in caplog.records), (
            "expected a warning naming the skipped unreadable directory"
        )


_JUNCTION = 0xA0000003  # IO_REPARSE_TAG_MOUNT_POINT: a junction, and a volume mounted in a folder


class _Entry:
    """What ``os.scandir`` gives on Windows for a folder or file with this tag."""

    def __init__(self, inner, path: str, tag: int):
        self.name, self.path, self._tag = inner.name, path, tag
        self.is_dir, self.is_file = inner.is_dir, inner.is_file

    def stat(self, *, follow_symlinks=True):
        assert self.is_dir(follow_symlinks=False), "a file must not cost another question"
        assert not follow_symlinks, "this would ask the disk"
        return SimpleNamespace(st_reparse_tag=self._tag)


class _Windows:
    """Real folders, of which some are junctions: what Windows would say of them is made up.

    ``realpath`` is "tells", or what it does where Windows cannot tell: "gives it back"
    (a junction in a folder that another PC shares) or "fails".
    """

    def __init__(self, monkeypatch, top: Path, links: dict[str, str], realpath: str = "tells", tag=_JUNCTION):
        self._links = {top / link: top / target for link, target in links.items()}
        self._tag, self._realpath = tag, realpath
        self._scandir, self._stat = os.scandir, os.stat
        monkeypatch.setattr("scanner.walker.os.scandir", self._list)
        monkeypatch.setattr("scanner.walker.os.path.realpath", self._real_name)
        monkeypatch.setattr("scanner.walker.os.stat", lambda path, **kw: self._stat(self._where(path), **kw))

    def _where(self, path) -> Path:
        here = Path(Path(path).anchor)
        for name in Path(path).parts[1:]:
            here = self._links.get(here / name, here / name)
        return here

    def _list(self, path):
        assert len(str(path)) < 1000, "the walk goes round"
        if Path(path).name == "My Pictures":
            raise PermissionError(13, "Access is denied")
        real = self._where(path)
        with self._scandir(real) as found:
            entries = [
                _Entry(e, os.path.join(path, e.name), self._tag if real / e.name in self._links else 0)
                for e in sorted(found, key=lambda e: e.name)
            ]
        return contextlib.nullcontext(entries)

    def _real_name(self, path, **_):
        if self._realpath == "fails":
            raise OSError(1005, "The volume does not contain a recognized file system")
        return str(self._where(path) if self._realpath == "tells" else path)


@pytest.fixture
def photos(tmp_path) -> Path:
    """``P`` with two years, and two folders beside it."""
    for folder, name in (("P/2020", "a.jpg"), ("P/2021", "b.jpg"), ("far/deep", "c.jpg"), ("other", "d.jpg")):
        (tmp_path / folder).mkdir(parents=True)
        _write_jpeg(tmp_path / folder / name)
    return tmp_path


def _listed(top: Path, source: str = "P") -> list[str]:
    from scanner.walker import scan_sources

    return [r.path.relative_to(top).as_posix() for r in scan_sources({"s": top / source})]


class TestJunctions:
    """Runs everywhere, with real folders; which of them are junctions is made up here.
    That Windows says so is checked by ``TestJunctionsOnWindows``."""

    @pytest.mark.parametrize(("source", "links", "through_links"), [
        ("P", {"P/2020/far": "far"}, ["P/2020/far/deep/c.jpg"]),
        ("P", {"P/1 again": "P/2020"}, ["P/1 again/a.jpg"]),
        ("P", {"P/2020/back": "P"}, []),
        ("P", {"P/disk": "P/disk", "P/disk/in itself": "P/disk"}, ["P/disk/v.jpg"]),
        ("P", {"P/2020/to": "P/2021", "P/2021/to": "P/2020"}, ["P/2020/to/b.jpg", "P/2021/to/a.jpg"]),
        ("P", {"P/one": "far", "P/two": "far"}, ["P/one/deep/c.jpg"]),
        ("P", {"P/far": "far", "far/deep/on": "other"}, ["P/far/deep/c.jpg", "P/far/deep/on/d.jpg"]),
        ("P", {"P/cam": "far/deep", "far/deep/all": "far"}, ["P/cam/c.jpg", "P/cam/all/e.jpg", "P/cam/all/deep/c.jpg"]),
        ("P/2020", {"P/2020/up": "P"}, []),
    ], ids=["to a folder outside", "to a folder that is listed too", "to a parent", "a mounted volume, also in itself",
            "two that lead to each other", "two to one folder", "a chain", "a chain that leads up outside the source", "to a folder above the source"])
    def test_what_is_listed(self, photos, monkeypatch, source, links, through_links):
        """Nothing that a link leads to goes missing, and the walk ends."""
        for folder in links:
            (photos / folder).mkdir()
        if "P/disk" in links:
            _write_jpeg(photos / "P" / "disk" / "v.jpg")
        if "P/cam" in links:
            _write_jpeg(photos / "far" / "e.jpg")
        _Windows(monkeypatch, photos, links)
        plain = ["P/2020/a.jpg"] if source == "P/2020" else ["P/2020/a.jpg", "P/2021/b.jpg"]
        listed = _listed(photos, source)
        assert sorted(listed[:len(plain)]) == plain, "the real names come first"
        assert sorted(listed[len(plain):]) == sorted(through_links)

    @pytest.mark.parametrize("realpath", ["gives it back", "fails"])
    def test_the_walk_ends_when_nobody_tells_where_a_junction_leads(self, photos, monkeypatch, realpath):
        """Catches: a junction to a parent in a folder that another PC shares goes round."""
        links = {"P/2020/back": "P", "P/2021/far": "far", "far/again": "far"}
        for folder in links:
            (photos / folder).mkdir()
        _Windows(monkeypatch, photos, links, realpath)
        listed = _listed(photos)
        assert {Path(path).name for path in listed} == {"a.jpg", "b.jpg", "c.jpg"}
        assert len(listed) <= 6, "once by its own name, and once more at most for each junction"

    def test_the_walk_ends_while_another_program_writes_into_the_folder(self, photos, monkeypatch):
        """Each new file changes the date of its folder, and that made it look like a new one."""
        (photos / "P" / "2020" / "back").mkdir()
        _Windows(monkeypatch, photos, {"P/2020/back": "P"}, "gives it back")
        stat, now = os.stat, itertools.count()

        def stat_of_a_busy_folder(path, **kwargs):
            seen = stat(path, **kwargs)
            if not str(path).startswith(str(photos)):
                return seen  # pytest asks too
            return SimpleNamespace(
                st_mode=seen.st_mode, st_dev=seen.st_dev, st_ino=seen.st_ino,
                st_ctime_ns=seen.st_ctime_ns, st_mtime_ns=next(now),
            )

        monkeypatch.setattr("scanner.walker.os.stat", stat_of_a_busy_folder)
        assert len(_listed(photos)) == 4

    @pytest.mark.parametrize("told", ["P", "far"], ids=["the folder that holds it", "the folder of another one"])
    def test_a_wrong_answer_leaves_no_folder_out(self, photos, monkeypatch, told):
        """A server may name a folder that this junction does not lead to."""
        links = {"P/a": "far", "P/wrong": "other"}
        for folder in links:
            (photos / folder).mkdir()
        _Windows(monkeypatch, photos, links)
        realpath = os.path.realpath
        monkeypatch.setattr(
            "scanner.walker.os.path.realpath",
            lambda path: str(photos / told) if Path(path).name == "wrong" else realpath(path),
        )
        assert "P/wrong/d.jpg" in _listed(photos)

    def test_a_cancel_ends_it_between_junctions_that_are_not_entered(self, photos, monkeypatch):
        """On a network drive each of them takes a moment, and there can be thousands."""
        from scanner.walker import scan_sources

        links = {f"P/back{n}": "P" for n in range(20)}
        for folder in links:
            (photos / folder).mkdir()
        windows = _Windows(monkeypatch, photos, links)
        asked: list[str] = []

        def realpath(path):
            asked.append(path)
            return windows._real_name(path)

        monkeypatch.setattr("scanner.walker.os.path.realpath", realpath)
        scan_sources({"s": photos / "P"}, cancel_check=lambda: bool(asked))
        assert {Path(path).name for path in asked} == {"back0", "P"}

    def test_the_way_through_a_recycle_bin_does_not_count(self, photos, monkeypatch):
        """Files below ``#recycle`` are not listed, so the other way in must stay open."""
        for folder in ("P/#recycle/gone", "P/zz"):
            (photos / folder).mkdir(parents=True)
        _Windows(monkeypatch, photos, {"P/#recycle/gone": "far", "P/zz": "far"})
        assert "P/zz/deep/c.jpg" in _listed(photos)

    def test_a_junction_that_nobody_may_open_does_not_count(self, photos, monkeypatch):
        """Windows puts such a ``My Pictures`` in every Documents folder. The user's own
        junction to the same pictures must stay open."""
        for folder in ("P/2020/My Pictures", "P/2021/mine"):
            (photos / folder).mkdir()
        _Windows(monkeypatch, photos, {"P/2020/My Pictures": "far", "P/2021/mine": "far"})
        assert "P/2021/mine/deep/c.jpg" in _listed(photos)

    def test_a_onedrive_folder_is_an_ordinary_folder(self, photos, monkeypatch):
        """It is a reparse point too, with another tag. Nobody may ask where it leads."""
        _Windows(monkeypatch, photos, {"P/2020": "P/2020"}, "fails", tag=0x9000601A)
        assert sorted(_listed(photos)) == ["P/2020/a.jpg", "P/2021/b.jpg"]


@pytest.mark.skipif(
    os.name != "nt",
    reason="only Windows has junctions; not checked elsewhere: that a real one has the tag, and where it leads",
)
class TestJunctionsOnWindows:
    @staticmethod
    def _join(link: Path, target: Path) -> None:
        import _winapi

        _winapi.CreateJunction(str(target), str(link))  # needs no special right

    def test_a_junction_beside_its_target(self, photos):
        """Its real name comes first, so that is the one row the list keeps."""
        self._join(photos / "P" / "1 again", photos / "P" / "2020")
        assert _listed(photos) == ["P/2020/a.jpg", "P/2021/b.jpg", "P/1 again/a.jpg"]

    def test_a_junction_to_a_folder_outside(self, photos):
        """Catches: photos that only a junction leads to drop out of the list."""
        self._join(photos / "P" / "far", photos / "far")
        self._join(photos / "P" / "far too", photos / "far")
        assert _listed(photos) == ["P/2020/a.jpg", "P/2021/b.jpg", "P/far/deep/c.jpg"]

    def test_a_junction_to_a_parent(self, photos):
        """Catches: the walk goes round until the path is too long for the system."""
        self._join(photos / "P" / "2020" / "back", photos / "P")
        assert _listed(photos) == ["P/2020/a.jpg", "P/2021/b.jpg"]
        assert _listed(photos, "P/2020") == ["P/2020/a.jpg"]

    def test_two_junctions_that_lead_to_each_other(self, photos):
        self._join(photos / "P" / "2020" / "to", photos / "P" / "2021")
        self._join(photos / "P" / "2021" / "to", photos / "P" / "2020")
        assert _listed(photos) == ["P/2020/a.jpg", "P/2021/b.jpg", "P/2020/to/b.jpg", "P/2021/to/a.jpg"]

    def test_a_chosen_source_that_is_a_junction(self, photos):
        self._join(photos / "chosen", photos / "P")
        self._join(photos / "P" / "2020" / "back", photos / "P")
        assert _listed(photos, "chosen") == ["chosen/2020/a.jpg", "chosen/2021/b.jpg"]
        assert _listed(photos, "chosen/2020") == ["chosen/2020/a.jpg"]


class TestLivePhotoPairing:
    def test_heic_paired_with_mov(self, tmp_path):
        from scanner.walker import scan_sources
        _write_jpeg(tmp_path / "IMG_1234.HEIC")
        _write_mov(tmp_path / "IMG_1234.MOV")
        records = scan_sources({"test": tmp_path})
        heic = next(r for r in records if r.path.suffix.upper() == ".HEIC")
        assert len(heic.pair_cluster) == 1
        assert heic.pair_cluster[0].name == "IMG_1234.MOV"

    def test_jpg_paired_with_mov(self, tmp_path):
        from scanner.walker import scan_sources
        _write_jpeg(tmp_path / "IMG_5678.JPG")
        _write_mov(tmp_path / "IMG_5678.MOV")
        records = scan_sources({"test": tmp_path})
        jpg = next(r for r in records if r.path.suffix.upper() == ".JPG")
        assert len(jpg.pair_cluster) == 1

    def test_no_pairing_without_partner(self, tmp_path):
        from scanner.walker import scan_sources
        _write_jpeg(tmp_path / "IMG_9999.HEIC")
        records = scan_sources({"test": tmp_path})
        assert records[0].pair_cluster == ()

    def test_edited_not_paired(self, tmp_path):
        from scanner.walker import scan_sources
        _write_jpeg(tmp_path / "IMG_1234-已編輯.HEIC")
        _write_mov(tmp_path / "IMG_1234.MOV")
        records = scan_sources({"test": tmp_path})
        heic = next(r for r in records if "編輯" in r.path.name)
        assert heic.pair_cluster == ()

    def test_takeout_numbered_pair(self, tmp_path):
        """``IMG_0107(1).HEIC + IMG_0107(1).MOV`` pair via exact-stem
        match (clean_stem AND number match)."""
        from scanner.walker import scan_sources
        _write_jpeg(tmp_path / "IMG_0107(1).HEIC")
        _write_mov(tmp_path / "IMG_0107(1).MOV")
        records = scan_sources({"test": tmp_path})
        heic = next(r for r in records if r.path.suffix.upper() == ".HEIC")
        assert len(heic.pair_cluster) == 1

    def test_pair_emits_both_records(self, tmp_path):
        """Both halves of a Live Photo pair must appear in the records.

        Regression for the surface bug behind photo-manager#88: the old
        walker maintained a ``paired`` set and skipped any path already
        named as a partner, dropping the MOV/MP4 half entirely before
        hashing. The video never reached the manifest, so dedup-side
        pair-edge logic had only one record to work with and the pair
        couldn't form a 2-row group on the GUI side.

        Mirrors the production-data shape verified against
        ``D:\\Takeout-sample`` — 4 simple HEIC+MP4 pairs in one
        album, all observed missing their MP4 half from the manifest pre-fix.
        """
        from scanner.walker import scan_sources
        _write_jpeg(tmp_path / "IMG_0101.HEIC")
        _write_mov(tmp_path / "IMG_0101.MP4")
        records = scan_sources({"test": tmp_path})
        names = sorted(r.path.name for r in records)
        assert names == ["IMG_0101.HEIC", "IMG_0101.MP4"], (
            f"expected both halves of pair to appear; got {names}"
        )

    def test_pair_cluster_bidirectional(self, tmp_path):
        """HEIC's cluster names the MOV; MOV's cluster names the HEIC.

        Symmetric clusters mean ``_collect_pair_edges`` emits an edge
        in each direction, so union-find groups them regardless of
        iteration order or record-survival differences.
        """
        from scanner.walker import scan_sources
        _write_jpeg(tmp_path / "IMG_0101.HEIC")
        _write_mov(tmp_path / "IMG_0101.MP4")
        records = scan_sources({"test": tmp_path})
        heic = next(r for r in records if r.path.suffix == ".HEIC")
        mp4  = next(r for r in records if r.path.suffix == ".MP4")
        assert tuple(p.name for p in heic.pair_cluster) == ("IMG_0101.MP4",)
        assert tuple(p.name for p in mp4.pair_cluster)  == ("IMG_0101.HEIC",)

    def test_unpaired_video_still_emits_record(self, tmp_path):
        """A video with no same-stem image partner (e.g. a standalone
        recording, like ``IMG_0102.MOV`` in the production data set)
        must still produce its own FileRecord with empty pair_cluster.
        """
        from scanner.walker import scan_sources
        _write_mov(tmp_path / "IMG_0102.MOV")
        records = scan_sources({"test": tmp_path})
        assert len(records) == 1
        assert records[0].path.name == "IMG_0102.MOV"
        assert records[0].pair_cluster == ()

    def test_takeout_numbered_pair_emits_both(self, tmp_path):
        """Strengthening of ``test_takeout_numbered_pair`` — assert BOTH
        halves of a ``(1)``-suffixed pair appear, not just the HEIC
        side. Pre-#88 the MOV was silently dropped here too.
        """
        from scanner.walker import scan_sources
        _write_jpeg(tmp_path / "IMG_0107(1).HEIC")
        _write_mov(tmp_path / "IMG_0107(1).MOV")
        records = scan_sources({"test": tmp_path})
        names = sorted(r.path.name for r in records)
        assert names == ["IMG_0107(1).HEIC", "IMG_0107(1).MOV"]

    # ── Production-data edge cases ─────────────────────────────────────

    def test_dup_marker_clash_pairs_correctly(self, tmp_path):
        """``IMG_0103.HEIC + IMG_0103.MP4 + IMG_0103(1).HEIC + IMG_0103(1).MP4``
        in the same directory must form TWO independent pairs, not one
        confused 4-member cluster.

        Production case (``D:\\Takeout-sample\\Takeout\\Google 相簿\\2022 年的相片``):
        Google extracts the same Live Photo from two albums, adds
        ``(1)`` to disambiguate. Pre-#88 the walker matched on
        ``clean_stem`` only — ``IMG_0103.HEIC`` could pair with
        ``IMG_0103(1).MP4`` non-deterministically. Now pairing
        requires exact ``(clean_stem, number)`` match.
        """
        from scanner.walker import scan_sources
        _write_jpeg(tmp_path / "IMG_0103.HEIC")
        _write_mov(tmp_path / "IMG_0103.MP4")
        _write_jpeg(tmp_path / "IMG_0103(1).HEIC")
        _write_mov(tmp_path / "IMG_0103(1).MP4")
        records = scan_sources({"test": tmp_path})

        by_name = {r.path.name: r for r in records}
        # Unsuffixed pair: HEIC clusters only with the unsuffixed MP4
        unsuf_heic_cluster = sorted(p.name for p in by_name["IMG_0103.HEIC"].pair_cluster)
        assert unsuf_heic_cluster == ["IMG_0103.MP4"]
        # Suffixed pair: clusters only with the (1).MP4
        suf_heic_cluster = sorted(p.name for p in by_name["IMG_0103(1).HEIC"].pair_cluster)
        assert suf_heic_cluster == ["IMG_0103(1).MP4"]
        # And mirror the symmetric direction
        assert sorted(p.name for p in by_name["IMG_0103.MP4"].pair_cluster) == ["IMG_0103.HEIC"]
        assert sorted(p.name for p in by_name["IMG_0103(1).MP4"].pair_cluster) == ["IMG_0103(1).HEIC"]

    def test_image_plus_two_videos_clusters_all_three(self, tmp_path):
        """``IMG_0104.HEIC + IMG_0104.MOV + IMG_0104.MP4`` is a single
        Live Photo where Google Takeout transcoded the video to both
        formats. All three files must cluster together (downstream
        dedup will then group them under one group_id).

        Production case (``D:\\Takeout-sample\\Takeout\\Google 相簿\\2023 年的相片``).
        """
        from scanner.walker import scan_sources
        _write_jpeg(tmp_path / "IMG_0104.HEIC")
        _write_mov(tmp_path / "IMG_0104.MOV")
        _write_mov(tmp_path / "IMG_0104.MP4")
        records = scan_sources({"test": tmp_path})

        by_name = {r.path.name: r for r in records}
        # HEIC clusters with both videos
        assert sorted(p.name for p in by_name["IMG_0104.HEIC"].pair_cluster) == [
            "IMG_0104.MOV", "IMG_0104.MP4",
        ]
        # MOV clusters with HEIC and MP4
        assert sorted(p.name for p in by_name["IMG_0104.MOV"].pair_cluster) == [
            "IMG_0104.HEIC", "IMG_0104.MP4",
        ]
        # MP4 clusters with HEIC and MOV
        assert sorted(p.name for p in by_name["IMG_0104.MP4"].pair_cluster) == [
            "IMG_0104.HEIC", "IMG_0104.MOV",
        ]

    def test_image_plus_image_plus_video_clusters(self, tmp_path):
        """``IMG_0105.HEIC + IMG_0105.jpg + IMG_0105.MP4`` — a Live
        Photo with an extra JPG variant of the image (e.g. extraction
        of a still from the live photo). All three same-exact-stem
        files cluster.

        Production case (``D:\\Takeout-sample\\Takeout\\Google 相簿\\2023 年的相片``).
        """
        from scanner.walker import scan_sources
        _write_jpeg(tmp_path / "IMG_0105.HEIC")
        _write_jpeg(tmp_path / "IMG_0105.jpg")
        _write_mov(tmp_path / "IMG_0105.MP4")
        records = scan_sources({"test": tmp_path})

        by_name = {r.path.name: r for r in records}
        assert sorted(p.name for p in by_name["IMG_0105.HEIC"].pair_cluster) == [
            "IMG_0105.MP4", "IMG_0105.jpg",
        ]
        assert sorted(p.name for p in by_name["IMG_0105.jpg"].pair_cluster) == [
            "IMG_0105.HEIC", "IMG_0105.MP4",
        ]
        assert sorted(p.name for p in by_name["IMG_0105.MP4"].pair_cluster) == [
            "IMG_0105.HEIC", "IMG_0105.jpg",
        ]


class TestProgressCallback:
    """#448 — scan_sources fires progress_callback once per accepted media file.

    Lets a worker render a live "Walking sources — N files…" indicator
    on a long NAS scan where the synchronous rglob would otherwise sit
    silent for minutes.
    """

    def test_callback_fires_once_per_media_file(self, tmp_path):
        from scanner.walker import scan_sources
        _write_jpeg(tmp_path / "a.jpg")
        _write_jpeg(tmp_path / "b.jpg")
        _write_jpeg(tmp_path / "c.jpg")
        ticks = []
        scan_sources({"test": tmp_path}, progress_callback=lambda: ticks.append(1))
        assert len(ticks) == 3

    def test_callback_not_fired_for_filtered_paths(self, tmp_path):
        """``Thumbs.db`` / json sidecars / non-media extensions must not
        tick — they never reach the result set, so a counter built from
        ticks must match the eventual records length.
        """
        from scanner.walker import scan_sources
        _write_jpeg(tmp_path / "photo.jpg")
        (tmp_path / "Thumbs.db").write_bytes(b"x")
        (tmp_path / "photo.jpg.json").write_text("{}", encoding="utf-8")
        (tmp_path / "notes.txt").write_text("readme", encoding="utf-8")
        ticks = []
        records = scan_sources({"t": tmp_path}, progress_callback=lambda: ticks.append(1))
        assert len(ticks) == len(records) == 1

    def test_callback_omitted_default_keeps_existing_behaviour(self, tmp_path):
        """Existing callers passing no callback must still work."""
        from scanner.walker import scan_sources
        _write_jpeg(tmp_path / "a.jpg")
        records = scan_sources({"test": tmp_path})
        assert len(records) == 1


class TestCancelCheck:
    """#491 — cooperative cancel hook for the WALK stage.

    The walker must observe a cancel-check predicate within one rglob tick
    so a UI-side requestInterruption() doesn't have to wait for the rglob
    iterator to exhaust before stopping. Without this hook a NAS walk could
    keep running for minutes after the user clicks Cancel/X, holding the
    ExiftoolProcess subprocess alive on a detached QThread.
    """

    def test_pre_set_cancel_returns_empty_partial(self, tmp_path):
        """A cancel_check that's already True before scan_sources is even
        invoked must return immediately with no records. Exercises the
        between-source-iteration check in ``scan_sources``."""
        from scanner.walker import scan_sources
        for i in range(20):
            _write_jpeg(tmp_path / f"img_{i}.jpg")
        records = scan_sources(
            {"test": tmp_path},
            cancel_check=lambda: True,
        )
        assert records == []

    def test_a_cancel_ends_the_look_at_the_types(self, tmp_path, monkeypatch):
        """On a NAS that takes a minute for some thousand new files."""
        import scanner.walker as walker

        for n in range(400):
            (tmp_path / f"{n}.png").write_bytes(b"x")
        seen = []
        monkeypatch.setattr(walker, "get_file_type", lambda path: (seen.append(path), ("png", False))[1])
        found = walker.scan_sources({"src": tmp_path}, types_later=True)
        assert len(walker.with_types(found, lambda: len(seen) >= 5)) == 400
        assert 5 <= len(seen) < 50

    def test_a_slow_source_does_not_hold_up_the_types_of_another(self, tmp_path, monkeypatch):
        """A NAS that sleeps takes seconds to answer, and the local disk waited for it."""
        import threading

        import scanner.walker as walker

        for source in ("nas", "disk"):
            (tmp_path / source).mkdir()
            for n in range(40):
                (tmp_path / source / f"{n}.png").write_bytes(b"x")
        disk_is_seen, waited = threading.Event(), []

        def look(path):
            if path.parent.name == "disk":
                disk_is_seen.set()
            else:
                waited.append(disk_is_seen.wait(5))
            return path.parent.name, False

        monkeypatch.setattr(walker, "get_file_type", look)
        found = walker.scan_sources({"a": tmp_path / "nas", "b": tmp_path / "disk"})
        assert waited == [True] * 40
        assert [record.file_type for record in found] == ["nas"] * 40 + ["disk"] * 40

    def test_cancel_during_walk_returns_partial(self, tmp_path):
        """A cancel_check flipped to True mid-walk must break out of the
        rglob loop within a small bounded number of iterations. The
        partial result is what's been collected so far — no exception.
        """
        from scanner.walker import scan_sources
        for i in range(50):
            _write_jpeg(tmp_path / f"img_{i:02d}.jpg")

        # Flip the cancel flag after the 5th progress tick (i.e. after 5
        # media files have been accepted). The next rglob iteration will
        # see cancel_check() return True and break.
        ticks = [0]
        cancelled = [False]

        def cb() -> None:
            ticks[0] += 1
            if ticks[0] >= 5:
                cancelled[0] = True

        records = scan_sources(
            {"test": tmp_path},
            progress_callback=cb,
            cancel_check=lambda: cancelled[0],
        )
        # 5 files processed before flip; the very next iteration of the
        # rglob loop breaks. Allow a +1 overshoot — the flip happens at
        # the END of the per-file body (after by_dir append), and the
        # cancel check runs at the TOP of the loop, so iteration #6
        # always sees the flag set and breaks.
        assert 5 <= len(records) <= 6, (
            f"expected partial result of 5 or 6 records after mid-walk cancel, "
            f"got {len(records)}"
        )

    def test_cancel_check_none_keeps_existing_behaviour(self, tmp_path):
        """Existing callers passing no cancel_check must still walk to
        completion."""
        from scanner.walker import scan_sources
        for i in range(10):
            _write_jpeg(tmp_path / f"img_{i}.jpg")
        records = scan_sources({"test": tmp_path})
        assert len(records) == 10

    def test_cancel_check_stops_between_sources(self, tmp_path):
        """Between-source check skips later sources when cancel_check
        flips True after the first source completes. Covers the
        multi-source iteration path."""
        from scanner.walker import scan_sources
        src_a = tmp_path / "a"
        src_b = tmp_path / "b"
        src_a.mkdir()
        src_b.mkdir()
        _write_jpeg(src_a / "a1.jpg")
        _write_jpeg(src_b / "b1.jpg")

        seen_a = [False]
        # Flip after first source is walked — the between-source check
        # at the top of scan_sources's loop will then skip source 'b'.
        def cb() -> None:
            seen_a[0] = True

        records = scan_sources(
            {"a": src_a, "b": src_b},
            progress_callback=cb,
            cancel_check=lambda: seen_a[0],
        )
        labels = {r.source_label for r in records}
        assert labels == {"a"}, (
            f"expected only source 'a' to be walked before cancel, got {labels}"
        )


class TestFlatScan:
    def test_flat_scan_finds_top_level_file(self, tmp_path):
        from scanner.walker import scan_sources
        _write_jpeg(tmp_path / "photo.jpg")
        records = scan_sources({"test": tmp_path}, recursive_map={"test": False})
        assert len(records) == 1

    def test_flat_scan_ignores_nested_file(self, tmp_path):
        from scanner.walker import scan_sources
        subdir = tmp_path / "sub"
        subdir.mkdir()
        _write_jpeg(subdir / "photo.jpg")
        records = scan_sources({"test": tmp_path}, recursive_map={"test": False})
        assert records == []

    def test_recursive_map_none_means_all_recursive(self, tmp_path):
        """Omitting recursive_map preserves existing fully-recursive behaviour."""
        from scanner.walker import scan_sources
        subdir = tmp_path / "sub"
        subdir.mkdir()
        _write_jpeg(subdir / "nested.jpg")
        records = scan_sources({"test": tmp_path})   # no recursive_map
        assert len(records) == 1

    def test_recursive_map_per_source(self, tmp_path):
        from scanner.walker import scan_sources
        flat_dir = tmp_path / "flat"
        rec_dir = tmp_path / "rec"
        flat_dir.mkdir()
        rec_dir.mkdir()
        (flat_dir / "sub").mkdir()
        (rec_dir / "sub").mkdir()
        _write_jpeg(flat_dir / "sub" / "a.jpg")   # nested in flat — excluded
        _write_jpeg(rec_dir / "sub" / "b.jpg")    # nested in recursive — included
        records = scan_sources(
            {"flat": flat_dir, "rec": rec_dir},
            recursive_map={"flat": False, "rec": True},
        )
        labels = {r.source_label for r in records}
        assert "flat" not in labels
        assert "rec" in labels


class TestWalkerExclusionsFixture:
    """Pin the qa/sandbox/walker-exclusions/ fixture's expected walker output.

    The fixture mixes 2 real JPEGs with the three skip patterns documented
    on `scanner/walker.py` and `scanner/media.py`:

      - real_photo_a.jpg.json   (Google Takeout sidecar — non-media extension)
      - Thumbs.db               (Windows thumbnail cache — SKIP_FILENAMES)
      - desktop.ini             (Windows folder config — SKIP_FILENAMES)

    If any of the three skip rules regresses, the count flips from 2 to 3+
    and this test fails immediately rather than silently letting noise
    into hash comparisons. Companion to QA scenario s09_walker_exclusions.
    """

    def test_walker_exclusions_fixture_returns_only_real_photos(self):
        from scanner.walker import scan_sources

        fixture = Path(__file__).resolve().parent.parent / "qa" / "sandbox" / "walker-exclusions"
        if not fixture.is_dir():
            pytest.skip(f"fixture not present: {fixture}")

        records = scan_sources({"wx": fixture}, recursive_map={"wx": True})
        names = sorted(r.path.name for r in records)
        assert names == ["real_photo_a.jpg", "real_photo_b.jpg"], (
            f"walker leaked excluded files into the result set: {names}"
        )


# ---------------------------------------------------------------------------
# SKIP_DIRECTORIES — system / OS-managed folders never walked into
# ---------------------------------------------------------------------------

class TestWalkerSkipDirectories:
    """Pin the SKIP_DIRECTORIES filter — system folders like
    ``$RECYCLE.BIN`` and ``System Volume Information`` must never be
    walked into.

    Real-world regression: a user's scan against ``J:\\photo-library`` walked
    into ``J:\\photo-library\\$RECYCLE.BIN`` and pulled the recycle bin's
    ``$Rxxxxxx.jpg`` files into the manifest. The later Execute Action
    delete then failed with ``WinError -2147024809`` (E_INVALIDARG)
    on every recycle-bin row, because ``send2trash`` correctly refuses
    to send a recycle-bin file back to the recycle bin.
    """

    def test_skips_recycle_bin_directory(self, tmp_path):
        """Files inside ``$RECYCLE.BIN/`` must not appear in the
        walker's output. Mirrors a real-world Windows scan layout."""
        from scanner.walker import scan_sources

        recycle = tmp_path / "$RECYCLE.BIN"
        recycle.mkdir()
        _write_jpeg(recycle / "$RAAAAA5.jpg")
        _write_jpeg(tmp_path / "real_photo.jpg")

        records = scan_sources({"src": tmp_path})
        names = sorted(r.path.name for r in records)
        assert names == ["real_photo.jpg"], (
            f"walker pulled in recycle-bin file: {names}"
        )

    def test_skips_system_volume_information(self, tmp_path):
        """Windows ``System Volume Information`` is restore-point /
        shadow-copy store — never user-meaningful media."""
        from scanner.walker import scan_sources

        sysvol = tmp_path / "System Volume Information"
        sysvol.mkdir()
        _write_jpeg(sysvol / "shadow.jpg")
        _write_jpeg(tmp_path / "real_photo.jpg")

        records = scan_sources({"src": tmp_path})
        names = sorted(r.path.name for r in records)
        assert names == ["real_photo.jpg"]

    def test_skip_directories_case_insensitive(self, tmp_path):
        """The filter is case-insensitive — ``$Recycle.Bin``,
        ``$RECYCLE.BIN``, ``$recycle.bin`` all match. Windows
        preserves case but the recycle-bin folder name varies across
        machines / locales."""
        from scanner.walker import scan_sources

        # Mixed-case variant — same semantics as the all-uppercase form.
        recycle = tmp_path / "$Recycle.Bin"
        recycle.mkdir()
        _write_jpeg(recycle / "$RAAAAA6.jpg")
        _write_jpeg(tmp_path / "real_photo.jpg")

        records = scan_sources({"src": tmp_path})
        names = sorted(r.path.name for r in records)
        assert names == ["real_photo.jpg"]

    def test_skips_nested_recycle_bin_subfolder(self, tmp_path):
        """Recycle bin can contain its own subdirectory tree (e.g.
        ``$RAAAAA7\\Photos from 2016\\...``). Every descendant of a
        skip-directory ancestor must be excluded, not just direct
        children."""
        from scanner.walker import scan_sources

        recycle = tmp_path / "$RECYCLE.BIN" / "$RAAAAA7" / "Photos from 2016"
        recycle.mkdir(parents=True)
        _write_jpeg(recycle / "IMAG0001.jpg")
        _write_jpeg(tmp_path / "real_photo.jpg")

        records = scan_sources({"src": tmp_path})
        names = sorted(r.path.name for r in records)
        assert names == ["real_photo.jpg"]

    def test_does_not_skip_normal_files_alongside_recycle_bin(self, tmp_path):
        """A sibling ``$RECYCLE.BIN`` folder must not suppress real
        media files at the same depth — only descendants of
        ``$RECYCLE.BIN`` are filtered, not the scan root itself."""
        from scanner.walker import scan_sources

        recycle = tmp_path / "$RECYCLE.BIN"
        recycle.mkdir()
        _write_jpeg(recycle / "$RAAAAA5.jpg")
        # Normal media folder alongside the recycle bin.
        normal = tmp_path / "DCIM"
        normal.mkdir()
        _write_jpeg(normal / "IMG_0001.jpg")
        _write_jpeg(normal / "IMG_0002.jpg")

        records = scan_sources({"src": tmp_path})
        names = sorted(r.path.name for r in records)
        assert names == ["IMG_0001.jpg", "IMG_0002.jpg"]

    def test_scan_root_named_recycle_bin_is_still_scanned(self, tmp_path):
        """Edge: if the user explicitly points the scan at a path NAMED
        ``$RECYCLE.BIN`` (unlikely but possible), the root itself is
        the scan scope — only its DESCENDANTS get the skip-directory
        filter. Documents the intent of the
        ``has_skip_directory_ancestor`` walk-up-to-root pattern."""
        from scanner.walker import scan_sources

        # Treat the user's chosen root as scope, even if it happens
        # to be named like a skip directory.
        root = tmp_path / "$RECYCLE.BIN"
        root.mkdir()
        _write_jpeg(root / "real_photo.jpg")

        records = scan_sources({"src": root})
        names = sorted(r.path.name for r in records)
        assert names == ["real_photo.jpg"]

    def test_skips_synology_share_recycle_bin(self, tmp_path):
        """Synology DSM puts a share's Recycle Bin at ``<share>/#recycle``
        (#821). A source pointed at a NAS share root would otherwise walk
        straight into the user's already-deleted files — the same class of
        bug #482 fixed for Windows' ``$RECYCLE.BIN``."""
        from scanner.walker import scan_sources

        recycle = tmp_path / "#recycle"
        recycle.mkdir()
        _write_jpeg(recycle / "deleted_photo.jpg")
        _write_jpeg(tmp_path / "real_photo.jpg")

        records = scan_sources({"src": tmp_path})
        names = sorted(r.path.name for r in records)
        assert names == ["real_photo.jpg"], (
            f"walker pulled in a Synology recycle-bin file: {names}"
        )

    def test_skips_the_thumbnails_a_synology_nas_makes(self, tmp_path):
        """A folder copied on the NAS brings ``@eaDir`` along: one folder for each photo,
        with the same picture in several sizes. They would all be called copies of it."""
        from scanner.walker import scan_sources

        made_by_nas = tmp_path / "trip" / "@eaDir" / "photo.jpg"
        made_by_nas.mkdir(parents=True)
        _write_jpeg(made_by_nas / "SYNOPHOTO_THUMB_XL.jpg")
        _write_jpeg(tmp_path / "trip" / "photo.jpg")
        _write_jpeg(tmp_path / "trip" / "@eaDir.jpg")

        names = sorted(r.path.name for r in scan_sources({"src": tmp_path}))
        assert names == ["@eaDir.jpg", "photo.jpg"]


class TestHasSkipDirectoryAncestor:
    """``has_skip_directory_ancestor`` is the single definition of the
    skip-prefix rule, shared by the walker and the #821 manifest reconcile.

    The reconcile feeds it raw ``source_path`` STRINGS out of a SQLite
    manifest — Windows paths with backslashes, on whatever platform the
    process runs — and has no scan root to bound the walk with. These pin
    the two properties that split can silently get wrong.
    """

    def test_parses_backslash_paths_without_a_root(self):
        """A manifest row is a string, not a Path. Splitting must find the
        directory components of a Windows path (``PurePosixPath`` would
        collapse the whole thing into one component and report False)."""
        from scanner.walker import has_skip_directory_ancestor

        assert has_skip_directory_ancestor(
            r"J:\photos\$RECYCLE.BIN\$RAAAAA5.jpg"
        )
        assert has_skip_directory_ancestor(r"J:\photos\#recycle\a.jpg")
        assert not has_skip_directory_ancestor(r"J:\photos\2019\a.jpg")

    def test_final_component_is_never_treated_as_a_directory(self):
        """It is an ANCESTOR predicate: a FILE named like a skip directory
        is a real photo and must not match."""
        from scanner.walker import has_skip_directory_ancestor

        assert not has_skip_directory_ancestor(r"J:\photos\#recycle")
        assert not has_skip_directory_ancestor(r"J:\photos\$RECYCLE.BIN.jpg")

    def test_root_bounds_the_walk(self):
        """The walker passes its scan root so a source deliberately pointed
        AT a recycle bin still walks; the same path with no root (the
        reconcile's call) matches."""
        from scanner.walker import has_skip_directory_ancestor

        path = r"J:\photos\$RECYCLE.BIN\a.jpg"
        assert not has_skip_directory_ancestor(
            path, root=r"J:\photos\$RECYCLE.BIN"
        )
        assert has_skip_directory_ancestor(path, root=r"J:\photos")
        assert has_skip_directory_ancestor(path)


# ---------------------------------------------------------------------------
# Win32-unsafe filename detection (photo-manager#169)
# ---------------------------------------------------------------------------

class TestWin32UnsafeName:
    """``_has_win32_unsafe_name`` flags filenames the Win32 GUI layer hides.

    NTFS preserves trailing ``.`` and whitespace; Win32 GUI strips them. A
    pathlib walk from the parent enumerates the dir name but cannot recurse
    into it, so any contents are silently invisible. We warn the user instead
    of silently coercing — matches the issue's recommendation.
    """

    @pytest.mark.parametrize("name", [
        "A.B.",
        "trailing space ",
        "tabchar\t",
        "dot.",
        "ends with newline\n",
    ])
    def test_unsafe_names_detected(self, name):
        from scanner.walker import _has_win32_unsafe_name
        assert _has_win32_unsafe_name(name) is True

    @pytest.mark.parametrize("name", [
        "normal_folder",
        "A.B",                    # the Win32-stripped form — no trailing dot
        "photo.jpg",              # extension dot is mid-name, not trailing
        "name with internal spaces but ending letter",
        "trailing.tar.gz",
        ".hidden",                # leading dot is fine
    ])
    def test_safe_names_not_flagged(self, name):
        from scanner.walker import _has_win32_unsafe_name
        assert _has_win32_unsafe_name(name) is False

    def test_empty_name_not_flagged(self):
        """Defensive: empty string must not crash the boolean coercion."""
        from scanner.walker import _has_win32_unsafe_name
        assert _has_win32_unsafe_name("") is False


class TestWalkerWin32UnsafeWarning:
    """``scan_sources`` warns once per Win32-unsafe path encountered during
    the walk. The warning text must mention rename guidance — silent
    coercion would be a surprise; the issue body explicitly says don't."""

    def test_warning_emitted_on_trailing_dot_dir(self, tmp_path, caplog):
        """If the tree walk enumerates a trailing-dot directory, log a
        warning naming the path. Mocked because a real trailing-dot
        directory needs the ``\\\\?\\`` NT raw API to create on Windows
        — covered separately by the platform-gated test below.

        Patches ``scanner.walker._iter_tree`` (the #509 os.scandir-based
        traversal that replaced ``Path.rglob``) to inject the synthetic
        path."""
        from unittest.mock import patch
        from scanner.walker import scan_sources
        from loguru import logger
        import logging

        # Real directory exists so scan_sources passes the existence check;
        # we mock the tree walk to inject the synthetic trailing-dot path.
        fake_unsafe = tmp_path / "A.B."

        # Bridge loguru → caplog so pytest captures the warning.
        handler_id = logger.add(caplog.handler, format="{message}", level="WARNING")
        try:
            with patch("scanner.walker._iter_tree",
                       return_value=iter([(fake_unsafe, False)])):
                with caplog.at_level(logging.WARNING):
                    scan_sources({"label": tmp_path})
        finally:
            logger.remove(handler_id)

        warnings = [r.message for r in caplog.records
                    if "trailing dot" in r.message.lower()
                    or "win32" in r.message.lower()]
        assert warnings, (
            f"expected warning about trailing-dot path; got: "
            f"{[r.message for r in caplog.records]}"
        )
        # Warning must name the offending path so the user knows what to rename
        assert "A.B." in warnings[0]

    def test_warning_emitted_only_once_per_path(self, tmp_path, caplog):
        """If the walk yields the same unsafe path multiple times (a
        unique-by-name set is the guard), we warn once and stay quiet
        thereafter. Patches the #509 ``_iter_tree`` traversal that
        replaced ``Path.rglob``."""
        from unittest.mock import patch
        from scanner.walker import scan_sources
        from loguru import logger
        import logging

        fake_unsafe = tmp_path / "trailing.dir."

        handler_id = logger.add(caplog.handler, format="{message}", level="WARNING")
        try:
            with patch("scanner.walker._iter_tree",
                       return_value=iter([(fake_unsafe, False)] * 3)):
                with caplog.at_level(logging.WARNING):
                    scan_sources({"label": tmp_path})
        finally:
            logger.remove(handler_id)

        relevant = [r for r in caplog.records
                    if "trailing.dir." in r.message]
        assert len(relevant) == 1, (
            f"expected exactly 1 warning, got {len(relevant)}: "
            f"{[r.message for r in relevant]}"
        )
