"""Tests for scanner.exif — date parsing and JSON-based batch logic.

Coverage scope (post photo-manager#145 JSON migration):

* ``parse_exif_date`` — value-level parsing of EXIF date strings.
* ``_parse_exiftool_json`` — robust extraction of the JSON array from
  ``exiftool -j -G`` output, even when the surrounding text contains
  status messages or stderr noise.
* ``_read_chunk`` — binds JSON records to input paths by ``SourceFile``
  identity (not position), so reordered / missing / extra records cannot
  misalign the parser. The drift bug class is structurally eliminated.
* ``ExiftoolProcess`` — separated stdout/stderr pipes (a daemon thread
  drains stderr) so byte-level interleaving is impossible for any output
  size. ``execute()`` appends captured stderr after stdout for
  backward-compatible text-grep callers.

Static fixtures in ``tests/fixtures/exiftool_outputs/`` snapshot real
exiftool ``-j -G`` output captured against ``qa/sandbox/`` files.
"""

from __future__ import annotations

import sys
from datetime import datetime
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from scanner.exif import (
    parse_exif_date as _parse_exif_date,
    batch_read_dates,
    _read_chunk,
    _parse_exiftool_json,
    extract_pil_scoring_signals,
    _subsec_text,
    _xmp_has_local_name,
    _xmp_tag_value,
    _xmp_date_string,
)


# ── parse_exif_date ────────────────────────────────────────────────────────


class TestParseExifDate:
    def test_valid_date(self):
        result = _parse_exif_date("2024:06:15 10:30:00")
        assert result == datetime(2024, 6, 15, 10, 30, 0)

    def test_empty_string(self):
        assert _parse_exif_date("") is None

    def test_dash_sentinel(self):
        assert _parse_exif_date("-") is None

    def test_zero_date(self):
        assert _parse_exif_date("0000:00:00 00:00:00") is None

    def test_whitespace_stripped(self):
        result = _parse_exif_date("  2023:01:01 00:00:00  ")
        assert result == datetime(2023, 1, 1, 0, 0, 0)

    def test_with_timezone_suffix(self):
        """Timezone suffix should be stripped, not cause a parse error."""
        result = _parse_exif_date("2024:06:01 12:00:00+09:00")
        assert result == datetime(2024, 6, 1, 12, 0, 0)

    def test_invalid_format_returns_none(self):
        assert _parse_exif_date("not-a-date") is None


# ── parse_exif_date edge cases (deeper coverage of date-parsing edges) ─────


class TestParseExifDateEdgeCases:
    """Edge cases beyond the happy path. Dates are critical to this app —
    manifest entries, dedup grouping, sort-by-shot-date all depend on
    these parses being correct or explicitly None."""

    def test_subsecond_resolution_is_truncated(self):
        """exiftool emits sub-second precision for cameras that record it
        (verified live against qa/sandbox/exif-edge/subsecond.jpg →
        '2024:05:02 09:30:00.500'). The parser slices to 19 chars before
        strptime, so the fractional part is silently dropped."""
        result = _parse_exif_date("2024:05:02 09:30:00.500")
        assert result == datetime(2024, 5, 2, 9, 30, 0)

    def test_parse_exif_date_still_truncates_now_subsec_is_persisted(self):
        """#820 pinned the OTHER half of the decision: the sub-second digits
        and offset are now persisted in their own columns, and the price of
        that is that ``shot_date`` must NOT change format. Every consumer
        reads it back with ``datetime.fromisoformat`` and the whole
        cached-column load path assumes the 19-char shape, so a future
        "improvement" that lets the fraction through here would silently
        widen the stored string. Uses the exact combined shape the real NAS
        files carry (sub-seconds AND a +09:00 offset)."""
        result = _parse_exif_date("2024:06:27 21:34:03.958+09:00")
        assert result == datetime(2024, 6, 27, 21, 34, 3)
        assert result.microsecond == 0
        assert len(result.isoformat()) == 19

    def test_negative_timezone_offset_stripped(self):
        result = _parse_exif_date("2024:06:01 12:00:00-05:00")
        assert result == datetime(2024, 6, 1, 12, 0, 0)

    def test_zero_offset_suffix_stripped(self):
        result = _parse_exif_date("2024:06:01 12:00:00+00:00")
        assert result == datetime(2024, 6, 1, 12, 0, 0)

    def test_zero_date_with_surrounding_whitespace(self):
        assert _parse_exif_date("  0000:00:00 00:00:00  ") is None

    def test_date_only_no_time_returns_none(self):
        assert _parse_exif_date("2024:06:01") is None

    def test_time_only_no_date_returns_none(self):
        assert _parse_exif_date("12:00:00") is None

    def test_two_digit_year_returns_none(self):
        """Legacy formats sometimes emit '94:06:01 12:00:00'. strptime
        with %Y requires 4 digits and will reject this."""
        assert _parse_exif_date("94:06:01 12:00:00") is None

    def test_far_future_date_parses_fine(self):
        result = _parse_exif_date("2099:12:31 23:59:59")
        assert result == datetime(2099, 12, 31, 23, 59, 59)

    def test_leap_second_returns_none(self):
        """Python datetime rejects ':60' seconds (no leap-second support)."""
        assert _parse_exif_date("2024:06:30 23:59:60") is None

    def test_invalid_month_returns_none(self):
        assert _parse_exif_date("2024:13:01 12:00:00") is None

    def test_invalid_day_returns_none(self):
        assert _parse_exif_date("2024:02:30 12:00:00") is None

    def test_zero_date_with_timezone_suffix_returns_none(self):
        """The zero-date prefix check happens before slicing, so a
        decorated zero sentinel '0000:00:00 00:00:00+09:00' must still
        return None."""
        assert _parse_exif_date("0000:00:00 00:00:00+09:00") is None


# ── _parse_exiftool_json ───────────────────────────────────────────────


class TestParseExiftoolJson:
    """The JSON slicer is responsible for finding the ``[ ... ]`` blob
    in the middle of arbitrary surrounding text (stderr appended by
    ``ExiftoolProcess.execute()``, status messages, leading whitespace,
    etc.). Each test pins one shape that real exiftool / wrapper code
    is known to produce."""

    def test_clean_json_array(self):
        out = '[{"SourceFile": "/a.jpg", "EXIF:DateTimeOriginal": "2024:01:01 12:00:00"}]'
        result = _parse_exiftool_json(out)
        assert result == [{
            "SourceFile": "/a.jpg",
            "EXIF:DateTimeOriginal": "2024:01:01 12:00:00",
        }]

    def test_trailing_status_message_ignored(self):
        """Real exiftool with stderr separated emits the JSON, then the
        ``    N image files read`` summary (now from stderr, appended after
        stdout in execute()). The slicer must ignore everything after the
        last ``]``."""
        out = (
            '[{"SourceFile": "/a.jpg", "EXIF:DateTimeOriginal": "2024:01:01 12:00:00"}]\n'
            '    1 image files read'
        )
        result = _parse_exiftool_json(out)
        assert len(result) == 1
        assert result[0]["EXIF:DateTimeOriginal"] == "2024:01:01 12:00:00"

    def test_leading_status_message_ignored(self):
        """Defensive: warning lines on stderr could end up before the JSON
        in pathological orderings. The slicer finds ``[`` no matter where
        it sits in the output."""
        out = (
            'Warning: some non-fatal warning here\n'
            '[{"SourceFile": "/a.jpg", "EXIF:DateTimeOriginal": "2024:01:01 12:00:00"}]'
        )
        result = _parse_exiftool_json(out)
        assert len(result) == 1

    def test_status_messages_both_sides(self):
        out = (
            'pre noise\n'
            '[{"SourceFile": "/a.jpg"}]\n'
            'post noise: 1 image files read'
        )
        result = _parse_exiftool_json(out)
        assert result == [{"SourceFile": "/a.jpg"}]

    def test_malformed_json_no_closing_bracket_returns_empty(self):
        """If JSON is truncated (no closing ``]``) the slicer's
        ``end <= start`` guard fires before json.loads is even called."""
        out = '[{"SourceFile": "/a.jpg", "EXIF:DateTimeOriginal": broken'
        assert _parse_exiftool_json(out) == []

    def test_malformed_json_with_brackets_returns_empty(self):
        """Has both ``[`` and ``]`` so the slicer reaches json.loads, but
        the content between them is invalid JSON. Caught by the
        ``json.JSONDecodeError`` handler."""
        out = '[{"SourceFile": broken_no_quotes}]'
        assert _parse_exiftool_json(out) == []

    def test_empty_output_returns_empty_list(self):
        assert _parse_exiftool_json("") == []

    def test_no_brackets_returns_empty_list(self):
        assert _parse_exiftool_json("just some text") == []

    def test_non_array_root_returns_empty_list(self):
        """exiftool always emits an array under -j; a bare object would be
        a wrapper bug. Defend against it."""
        out = '{"SourceFile": "/a.jpg"}'
        # Note: { has no [ before it, find returns -1
        assert _parse_exiftool_json(out) == []

    def test_object_inside_array_is_kept(self):
        out = '[{"SourceFile": "/a.jpg"}, {"SourceFile": "/b.jpg"}]'
        result = _parse_exiftool_json(out)
        assert len(result) == 2

    def test_empty_array_is_valid(self):
        """exiftool with zero matching files emits ``[]`` then summary."""
        out = '[]\n    0 image files read'
        assert _parse_exiftool_json(out) == []


# ── _make_mock_et helper + batch_read_dates ────────────────────────────


def _make_mock_et(
    paths_and_dates: list[tuple[Path | str, dict | None]],
    trailing_summary: bool = True,
    extra_stderr: str = "",
) -> MagicMock:
    """Build a mock ExiftoolProcess that returns realistic ``-j -G`` JSON.

    ``paths_and_dates`` is a list of ``(path, record)`` pairs:
    * ``path`` becomes the ``SourceFile`` field.
    * ``record`` is a dict of additional JSON keys for that file (e.g.
      ``{"EXIF:DateTimeOriginal": "2024:..."}``). Pass ``None`` to emit
      a record with only ``SourceFile`` (which is what real exiftool emits
      for files where every queried tag was absent — see the
      ``datetime_tag_only.jpg`` capture in the static fixtures).

    Output mirrors what real exiftool emits (verified live against
    ``qa/sandbox/``):

        [{
          "SourceFile": "<path>",
          ...record fields...
        },
        ...]
            N image files read

    The trailing summary is appended via the ``ExiftoolProcess.execute()``
    stderr-merge mechanism in the real code; here we simulate that by
    appending it directly to the mock return value. Set
    ``trailing_summary=False`` to omit (e.g. for testing what happens when
    exiftool produced no progress message).

    History: this helper used to emit a flat ``3 * N`` line-positional
    shape with no headers, matching the pre-#145 buggy parser's mental
    model. The parser indexed against that shape and the mock provided
    exactly that shape, so tests passed by tautology. The shape was
    revised to include ``========`` headers in the metaline-strip era,
    then again to JSON for the structural fix in google-album-metadata#5.
    Each iteration brought the mock closer to what real exiftool emits.
    """
    import json as _json

    records: list[dict] = []
    for path, rec in paths_and_dates:
        record = {"SourceFile": str(path)}
        if rec:
            record.update(rec)
        records.append(record)

    json_text = _json.dumps(records, indent=2)
    output = json_text
    if trailing_summary:
        output += f"\n    {len(paths_and_dates)} image files read"
    if extra_stderr:
        output += "\n" + extra_stderr

    et = MagicMock()
    et.execute.return_value = output
    return et


class TestBatchReadDates:
    def test_empty_paths_returns_empty(self):
        et = MagicMock()
        result = batch_read_dates([], et)
        assert result == {}
        et.execute.assert_not_called()

    def test_single_file_with_date(self):
        paths = [Path("/fake/img.jpg")]
        et = _make_mock_et([
            (paths[0], {"EXIF:DateTimeOriginal": "2024:06:15 10:30:00"}),
        ])
        result = batch_read_dates(paths, et)
        assert result[paths[0]] == datetime(2024, 6, 15, 10, 30, 0)

    def test_falls_back_to_create_date(self):
        """No DateTimeOriginal, but EXIF:CreateDate present (the
        ``createdate_only.jpg`` shape)."""
        paths = [Path("/fake/img.jpg")]
        et = _make_mock_et([
            (paths[0], {"EXIF:CreateDate": "2024:01:01 08:00:00"}),
        ])
        result = batch_read_dates(paths, et)
        assert result[paths[0]] == datetime(2024, 1, 1, 8, 0, 0)

    def test_falls_back_to_quicktime_create_date(self):
        paths = [Path("/fake/vid.mov")]
        et = _make_mock_et([
            (paths[0], {"QuickTime:CreateDate": "2023:12:25 18:00:00"}),
        ])
        result = batch_read_dates(paths, et)
        assert result[paths[0]] == datetime(2023, 12, 25, 18, 0, 0)

    def test_xmp_datetime_original_used_for_png_etc(self):
        """PNG / GIF / WebP carry the date in XMP rather than EXIF in some
        write pipelines. The fallback chain checks EXIF then XMP for
        DateTimeOriginal."""
        paths = [Path("/fake/img.png")]
        et = _make_mock_et([
            (paths[0], {"XMP:DateTimeOriginal": "2024:03:15 14:00:00"}),
        ])
        result = batch_read_dates(paths, et)
        assert result[paths[0]] == datetime(2024, 3, 15, 14, 0, 0)

    def test_no_date_returns_none(self):
        """Record exists but has no recognized date keys."""
        paths = [Path("/fake/img.jpg")]
        et = _make_mock_et([(paths[0], None)])
        result = batch_read_dates(paths, et)
        assert result[paths[0]] is None

    def test_chunking_calls_execute_multiple_times(self):
        """With chunk_size=2 and 5 files, execute is called once per file (5
        times): chunk_size bounds the outer chunk, not the ``-execute`` call."""
        import json as _json

        paths = [Path(f"/fake/{i}.jpg") for i in range(5)]

        def fake_execute(args, read_timeout=None):
            chunk_paths = [a for a in args if not a.startswith("-")]
            records = [{"SourceFile": p} for p in chunk_paths]
            return _json.dumps(records)

        et = MagicMock()
        et.execute.side_effect = fake_execute

        batch_read_dates(paths, et, chunk_size=2)
        assert et.execute.call_count == 5  # one -execute per file

    def test_chunking_returns_all_paths(self):
        """All input paths should appear as keys in the result."""
        import json as _json

        paths = [Path(f"/fake/{i}.jpg") for i in range(7)]

        def fake_execute(args, read_timeout=None):
            chunk_paths = [a for a in args if not a.startswith("-")]
            records = [{"SourceFile": p} for p in chunk_paths]
            return _json.dumps(records)

        et = MagicMock()
        et.execute.side_effect = fake_execute

        result = batch_read_dates(paths, et, chunk_size=3)
        assert set(result.keys()) == set(paths)


# ── ExiftoolProcess (mocked subprocess so tests run without exiftool) ──


class TestExiftoolProcess:
    """Cover ExiftoolProcess by mocking subprocess.Popen.

    These tests exercise the lifecycle without requiring exiftool on PATH —
    important because windows-latest CI runners don't have it installed,
    while a local dev box typically does.

    Post photo-manager#145: stderr is now drained on a daemon thread, so
    every mock proc must provide a stderr.readline that returns "" (EOF)
    immediately. Otherwise the drain thread spins on a MagicMock, leaks
    memory, and pollutes other tests.
    """

    def _make_mock_proc(
        self,
        stdout_lines: list[str],
        stderr_lines: list[str] | None = None,
    ) -> MagicMock:
        """Build a mock subprocess with stdout AND stderr behaviour.

        stderr_lines defaults to [] (immediate EOF) so the drain thread
        exits cleanly. Pass a list to simulate exiftool emitting messages
        on stderr (progress reports, warnings).
        """
        proc = MagicMock()
        proc.stdin = MagicMock()
        proc.stdout = MagicMock()
        proc.stderr = MagicMock()

        # stdout: lines + {ready} sentinel.
        stdout_iter = iter(stdout_lines + ["{ready}\n"])
        proc.stdout.readline.side_effect = lambda: next(stdout_iter, "")

        # stderr: lines + EOF (so drain thread exits).
        if stderr_lines is None:
            stderr_lines = []
        stderr_iter = iter(stderr_lines + [""])
        proc.stderr.readline.side_effect = lambda: next(stderr_iter, "")

        return proc

    def test_init_invokes_exiftool_in_stay_open_mode(self, monkeypatch):
        """ExiftoolProcess.__init__ runs subprocess.Popen with -stay_open True."""
        from scanner import exif

        captured: list[list[str]] = []
        captured_kwargs: list[dict] = []

        def fake_popen(args, **kwargs):
            captured.append(args)
            captured_kwargs.append(kwargs)
            return self._make_mock_proc([])

        monkeypatch.setattr(exif.subprocess, "Popen", fake_popen)
        exif.ExiftoolProcess()

        assert len(captured) == 1
        assert captured[0][:3] == ["exiftool", "-stay_open", "True"]

    def test_init_uses_separate_stderr_pipe(self, monkeypatch):
        """Regression for photo-manager#145 Bug B (stream interleaving).

        ``stderr=subprocess.STDOUT`` merges the streams into a single OS
        pipe, allowing byte-level interleaving when the buffer fills.
        ``stderr=subprocess.PIPE`` keeps them on separate pipes.
        """
        from scanner import exif

        captured_kwargs: list[dict] = []

        def fake_popen(args, **kwargs):
            captured_kwargs.append(kwargs)
            return self._make_mock_proc([])

        monkeypatch.setattr(exif.subprocess, "Popen", fake_popen)
        exif.ExiftoolProcess()

        # stderr must be PIPE (separate), NOT STDOUT (merged).
        assert captured_kwargs[0]["stderr"] is exif.subprocess.PIPE
        assert captured_kwargs[0]["stderr"] is not exif.subprocess.STDOUT

    def test_init_passes_create_no_window_on_windows(self, monkeypatch):
        """Regression for #427: PyInstaller ``--noconsole`` build (PR #420)
        spawned a visible exiftool console window because Popen was called
        without ``creationflags``. The fix is to pass
        ``creationflags=_CREATE_NO_WINDOW`` (== Win32 ``CREATE_NO_WINDOW``
        == 0x08000000 on Windows; 0 on POSIX).

        Use the literal hex (0x08000000) rather than
        ``subprocess.CREATE_NO_WINDOW`` so this test runs on POSIX CI
        runners where the constant is undefined.
        """
        from scanner import exif

        captured_kwargs: list[dict] = []

        def fake_popen(args, **kwargs):
            captured_kwargs.append(kwargs)
            return self._make_mock_proc([])

        monkeypatch.setattr(exif.subprocess, "Popen", fake_popen)
        # Pin _CREATE_NO_WINDOW to the literal Win32 value so the assertion
        # is platform-independent (the module-level constant resolves to 0
        # on POSIX at import time).
        monkeypatch.setattr(exif, "_CREATE_NO_WINDOW", 0x08000000)
        exif.ExiftoolProcess()

        assert captured_kwargs[0]["creationflags"] == 0x08000000

    def test_init_creationflags_zero_on_non_windows(self, monkeypatch):
        """Pins the cross-platform contract: on POSIX the constant
        resolves to 0, which Popen accepts as a no-op ``creationflags``
        value. Asserts the kwarg is explicitly forwarded — not omitted —
        so the call shape stays uniform across platforms.
        """
        from scanner import exif

        captured_kwargs: list[dict] = []

        def fake_popen(args, **kwargs):
            captured_kwargs.append(kwargs)
            return self._make_mock_proc([])

        monkeypatch.setattr(exif.subprocess, "Popen", fake_popen)
        monkeypatch.setattr(exif, "_CREATE_NO_WINDOW", 0)
        exif.ExiftoolProcess()

        assert "creationflags" in captured_kwargs[0]
        assert captured_kwargs[0]["creationflags"] == 0

    def test_execute_returns_lines_until_ready_sentinel(self, monkeypatch):
        """execute() collects readline output until '{ready}' is hit."""
        from scanner import exif

        proc = self._make_mock_proc(["2024:06:15 10:30:00\n", "-\n", "-\n"])
        monkeypatch.setattr(exif.subprocess, "Popen", lambda *a, **k: proc)

        et = exif.ExiftoolProcess()
        out = et.execute(["-DateTimeOriginal", "/fake/img.jpg"])

        # stdin write was called with the args + -execute trailer
        proc.stdin.write.assert_called()
        write_arg = proc.stdin.write.call_args[0][0]
        assert "-execute" in write_arg
        assert "/fake/img.jpg" in write_arg

        # Output is the joined readline lines (sans the {ready} sentinel)
        assert "2024:06:15 10:30:00" in out
        assert "{ready}" not in out

    def test_execute_appends_stderr_after_stdout(self, monkeypatch):
        """If exiftool emitted on stderr, execute() must append that text
        after stdout (on a new line) so callers grepping for 'error' /
        'warning' still see them. JSON parsers slicing on ``[ ... ]``
        ignore the trailing text; this is the backward-compat shim."""
        import time
        from scanner import exif

        proc = self._make_mock_proc(
            stdout_lines=['[{"SourceFile": "/a.jpg"}]\n'],
            stderr_lines=["    1 image files read\n"],
        )
        monkeypatch.setattr(exif.subprocess, "Popen", lambda *a, **k: proc)

        et = exif.ExiftoolProcess()
        # Give the daemon thread a tick to drain the mock stderr line.
        time.sleep(0.05)
        out = et.execute(["-j", "-G", "-DateTimeOriginal", "/a.jpg"])

        assert "[" in out
        # The stderr line should be appended somewhere in the output.
        assert "image files read" in out

    def test_execute_stops_on_empty_readline(self, monkeypatch):
        """If readline returns '' (EOF), execute breaks out of the loop."""
        from scanner import exif

        proc = self._make_mock_proc([])
        # Override stdout to return a single line then EOF — no {ready}.
        proc.stdout.readline.side_effect = ["line1\n", ""]

        monkeypatch.setattr(exif.subprocess, "Popen", lambda *a, **k: proc)
        et = exif.ExiftoolProcess()
        out = et.execute(["-DateTimeOriginal"])
        assert "line1" in out

    def test_close_sends_stay_open_false(self, monkeypatch):
        """close() writes '-stay_open\\nFalse\\n' and waits for the process."""
        from scanner import exif

        proc = self._make_mock_proc([])
        monkeypatch.setattr(exif.subprocess, "Popen", lambda *a, **k: proc)
        et = exif.ExiftoolProcess()

        et.close()

        # Last write should request stay_open=False
        all_writes = [c[0][0] for c in proc.stdin.write.call_args_list]
        assert any("-stay_open" in w and "False" in w for w in all_writes)
        proc.wait.assert_called_once()

    def test_close_kills_on_wait_failure(self, monkeypatch):
        """If wait() raises (e.g. timeout), close() falls back to kill."""
        from scanner import exif

        proc = self._make_mock_proc([])
        proc.wait.side_effect = Exception("synthetic wait failure")
        monkeypatch.setattr(exif.subprocess, "Popen", lambda *a, **k: proc)
        et = exif.ExiftoolProcess()

        et.close()  # must not raise
        proc.kill.assert_called_once()

    def test_context_manager_calls_close_on_exit(self, monkeypatch):
        from scanner import exif

        proc = self._make_mock_proc([])
        monkeypatch.setattr(exif.subprocess, "Popen", lambda *a, **k: proc)

        with exif.ExiftoolProcess() as et:
            assert isinstance(et, exif.ExiftoolProcess)

        # close() writes the stay_open=False signal on exit
        all_writes = [c[0][0] for c in proc.stdin.write.call_args_list]
        assert any("-stay_open" in w and "False" in w for w in all_writes)

    def test_execute_raises_timeout_when_stdout_idle(self, monkeypatch):
        """#465 — when exiftool's stdout produces no line within the
        ``read_timeout`` window, ``execute()`` must raise
        ``ExiftoolTimeout`` instead of blocking ``readline()`` forever.

        This is the regression that pre-#465 wedged the entire scan
        worker: a corrupt input / dropped NAS / kernel pipe stall would
        leave the consumer thread stuck inside ``readline()`` and the
        wider scan would deadlock until process exit. With the timeout
        the wedge surfaces as a clean exception the caller can act on
        (close + rotate to a fresh ExiftoolProcess).
        """
        import threading as _threading
        from scanner import exif

        # Block stdout.readline forever — simulates a wedged exiftool.
        # The drain thread will sit inside readline; the queue stays
        # empty; execute()'s queue.get(timeout=...) must give up.
        blocker = _threading.Event()  # never set → wait blocks forever

        def blocking_readline():
            blocker.wait()
            return ""

        proc = MagicMock()
        proc.stdin = MagicMock()
        proc.stdout = MagicMock()
        proc.stdout.readline.side_effect = blocking_readline
        proc.stderr = MagicMock()
        proc.stderr.readline.side_effect = lambda: ""   # immediate EOF

        monkeypatch.setattr(exif.subprocess, "Popen", lambda *a, **k: proc)
        et = exif.ExiftoolProcess()

        # Short timeout so the test completes quickly; production
        # default is 60s (constant in scanner/exif.py).
        with pytest.raises(exif.ExiftoolTimeout) as exc_info:
            et.execute(["-DateTimeOriginal"], read_timeout=0.1)

        # Error message names the timeout window so triage from a log
        # snippet alone doesn't require reading the source.
        assert "0.1" in str(exc_info.value)
        assert "wedged" in str(exc_info.value).lower()

        # Unblock the drain thread so it can exit (it's a daemon so it
        # would die with the test process anyway, but cleaning up
        # explicitly keeps subsequent tests' state clean).
        blocker.set()

    def test_execute_normal_path_unaffected_by_timeout_default(self, monkeypatch):
        """Regression guard: the queue+timeout refactor must not change
        the happy-path return value. Same input → same output as the
        pre-#465 implementation."""
        from scanner import exif

        proc = self._make_mock_proc(
            ["[{\"SourceFile\":\"/a.jpg\",\"EXIF:DateTimeOriginal\":\"2024:01:01 12:00:00\"}]\n"],
        )
        monkeypatch.setattr(exif.subprocess, "Popen", lambda *a, **k: proc)
        et = exif.ExiftoolProcess()
        out = et.execute(["-j", "-G", "-DateTimeOriginal", "/a.jpg"])

        assert "2024:01:01 12:00:00" in out
        assert "/a.jpg" in out


# ── _read_chunk: JSON structural guarantees (the photo-manager#145 fixes) ─


class TestReadChunkJSONStructural:
    """Tests that pin the structural guarantees of the JSON-based parser.

    The whole point of switching from line-positional to JSON parsing is
    that records bind to paths by ``SourceFile`` identity, not by index.
    These tests verify that property holds against every shape that
    line-positional parsing was vulnerable to.

    With the previous line-positional parser these tests fail by
    construction (i.e. drift would assign one file's date to a different
    file's row). With JSON, they pass by construction. Together they
    make the bug class structurally impossible.
    """

    def test_records_returned_in_different_order_still_match(self):
        """exiftool guarantees records-in-input-order, but a structural
        regression-protective test should not rely on that. Build records
        in REVERSED order and verify each path still gets ITS OWN date."""
        paths = [
            Path("/fake/a.jpg"),
            Path("/fake/b.jpg"),
            Path("/fake/c.jpg"),
        ]
        # Records returned in c, b, a order — the OPPOSITE of input order.
        et = _make_mock_et([
            (paths[2], {"EXIF:DateTimeOriginal": "2024:03:03 09:00:00"}),
            (paths[1], {"EXIF:DateTimeOriginal": "2024:02:02 09:00:00"}),
            (paths[0], {"EXIF:DateTimeOriginal": "2024:01:01 09:00:00"}),
        ])
        result = _read_chunk(paths, et)

        assert result[paths[0]] == datetime(2024, 1, 1, 9, 0, 0)
        assert result[paths[1]] == datetime(2024, 2, 2, 9, 0, 0)
        assert result[paths[2]] == datetime(2024, 3, 3, 9, 0, 0)

    def test_extra_records_for_unknown_paths_ignored(self):
        """If exiftool emits a record for a path we didn't ask for (a
        ghost-binding), it must NOT pollute results for any of the paths
        we did ask for."""
        paths = [Path("/fake/a.jpg"), Path("/fake/b.jpg")]
        et = _make_mock_et([
            (paths[0], {"EXIF:DateTimeOriginal": "2024:01:01 09:00:00"}),
            (paths[1], {"EXIF:DateTimeOriginal": "2024:02:02 09:00:00"}),
            ("/fake/ghost.jpg", {"EXIF:DateTimeOriginal": "1999:12:31 23:59:59"}),
        ])
        result = _read_chunk(paths, et)

        assert result[paths[0]] == datetime(2024, 1, 1, 9, 0, 0)
        assert result[paths[1]] == datetime(2024, 2, 2, 9, 0, 0)
        # Ghost record's date is nowhere in the result.
        assert datetime(1999, 12, 31, 23, 59, 59) not in result.values()

    def test_missing_record_yields_none_with_no_drift(self):
        """If exiftool fails to produce a record for path[1], path[2] must
        STILL get its own data — not path[1]'s. Position-independence."""
        paths = [
            Path("/fake/a.jpg"),
            Path("/fake/b.jpg"),
            Path("/fake/c.jpg"),
        ]
        # B is missing entirely from the JSON.
        et = _make_mock_et([
            (paths[0], {"EXIF:DateTimeOriginal": "2024:01:01 09:00:00"}),
            (paths[2], {"EXIF:DateTimeOriginal": "2024:03:03 09:00:00"}),
        ])
        result = _read_chunk(paths, et)

        assert result[paths[0]] == datetime(2024, 1, 1, 9, 0, 0)
        assert result[paths[1]] is None  # missing record
        assert result[paths[2]] == datetime(2024, 3, 3, 9, 0, 0)  # NOT shifted

    def test_status_message_in_output_does_not_break_parser(self):
        """When the wrapper has properly separated stdout/stderr, status
        messages appear AFTER the JSON. The slicer must ignore them."""
        paths = [Path("/fake/a.jpg")]
        et = _make_mock_et(
            [(paths[0], {"EXIF:DateTimeOriginal": "2024:01:01 09:00:00"})],
            extra_stderr="    1 image files read\n",
        )
        result = _read_chunk(paths, et)
        assert result[paths[0]] == datetime(2024, 1, 1, 9, 0, 0)

    def test_iphone_batch_all_three_tags_each_gets_own_date(self):
        """The signature failure mode of the pre-#145 parser: iPhone HEIC
        files where all three date tags are populated identically. The
        line-positional parser would short-circuit onto the previous
        file's tag value due to the ``or`` chain. JSON binds by path,
        so this is structurally correct."""
        paths = [Path(f"/fake/IMG_{i:04d}.HEIC") for i in range(4)]
        records = [
            (paths[0], {
                "EXIF:DateTimeOriginal": "2024:06:19 20:09:39",
                "EXIF:CreateDate": "2024:06:19 20:09:39",
                "QuickTime:CreateDate": "2024:06:19 20:09:39",
            }),
            (paths[1], {
                "EXIF:DateTimeOriginal": "2024:06:22 10:14:57",
                "EXIF:CreateDate": "2024:06:22 10:14:57",
                "QuickTime:CreateDate": "2024:06:22 10:14:57",
            }),
            (paths[2], {
                "EXIF:DateTimeOriginal": "2024:07:08 15:03:34",
                "EXIF:CreateDate": "2024:07:08 15:03:34",
                "QuickTime:CreateDate": "2024:07:08 15:03:34",
            }),
            (paths[3], {
                "EXIF:DateTimeOriginal": "2024:07:09 09:00:00",
                "EXIF:CreateDate": "2024:07:09 09:00:00",
                "QuickTime:CreateDate": "2024:07:09 09:00:00",
            }),
        ]
        et = _make_mock_et(records)
        result = _read_chunk(paths, et)

        assert result[paths[0]] == datetime(2024, 6, 19, 20, 9, 39)
        assert result[paths[1]] == datetime(2024, 6, 22, 10, 14, 57)
        assert result[paths[2]] == datetime(2024, 7, 8, 15, 3, 34)
        assert result[paths[3]] == datetime(2024, 7, 9, 9, 0, 0)

    def test_50_file_batch_no_drift(self):
        """Stress test — 50 distinct dates each must arrive at its own
        path. Catches any indexing regression at the tail."""
        paths = [Path(f"/fake/img_{i:03d}.jpg") for i in range(50)]
        records = [
            (paths[i], {
                "EXIF:DateTimeOriginal": f"2024:01:01 {i // 6:02d}:{(i % 6) * 10:02d}:00",
            })
            for i in range(50)
        ]
        et = _make_mock_et(records)
        result = _read_chunk(paths, et)

        for i, p in enumerate(paths):
            expected = datetime(2024, 1, 1, i // 6, (i % 6) * 10, 0)
            assert result[p] == expected, (
                f"file {i} mis-attributed: got {result[p]!r} expected {expected!r}"
            )


# ── _read_chunk: tag-fallback edge cases (with realistic JSON shape) ──


class TestReadChunkTagFallbacks:
    """Verify the EXIF/XMP/QuickTime fallback chain via realistic JSON
    records. Each record carries exactly the tags real exiftool would
    emit for that file type."""

    def test_exif_datetime_original_preferred_over_xmp(self):
        """When both EXIF and XMP DateTimeOriginal are present, EXIF wins
        per the key order in _JSON_DATE_KEYS."""
        paths = [Path("/fake/a.jpg")]
        et = _make_mock_et([
            (paths[0], {
                "EXIF:DateTimeOriginal": "2024:01:01 12:00:00",
                "XMP:DateTimeOriginal": "2024:06:01 12:00:00",
            }),
        ])
        result = _read_chunk(paths, et)
        assert result[paths[0]] == datetime(2024, 1, 1, 12, 0, 0)

    def test_xmp_datetime_original_used_when_exif_absent(self):
        """PNG / GIF / WebP path: only XMP DateTimeOriginal is present."""
        paths = [Path("/fake/a.png")]
        et = _make_mock_et([
            (paths[0], {"XMP:DateTimeOriginal": "2024:03:15 14:00:00"}),
        ])
        result = _read_chunk(paths, et)
        assert result[paths[0]] == datetime(2024, 3, 15, 14, 0, 0)

    def test_create_date_used_when_no_datetime_original(self):
        """Real ``createdate_only.jpg`` shape: only EXIF:CreateDate present."""
        paths = [Path("/fake/a.jpg")]
        et = _make_mock_et([
            (paths[0], {"EXIF:CreateDate": "2024:05:03 09:30:00"}),
        ])
        result = _read_chunk(paths, et)
        assert result[paths[0]] == datetime(2024, 5, 3, 9, 30, 0)

    def test_quicktime_create_date_used_for_video(self):
        """Real ``dummy.mov`` shape: only QuickTime:CreateDate present."""
        paths = [Path("/fake/clip.mov")]
        et = _make_mock_et([
            (paths[0], {"QuickTime:CreateDate": "2023:12:25 18:00:00"}),
        ])
        result = _read_chunk(paths, et)
        assert result[paths[0]] == datetime(2023, 12, 25, 18, 0, 0)

    def test_dash_sentinel_in_datetime_original_falls_through(self):
        """Real ``dash_sentinel.jpg``: EXIF:DateTimeOriginal is literally
        ``"-"``. parse_exif_date returns None for that, the loop continues
        to the next key. With no other valid tag → result is None."""
        paths = [Path("/fake/a.jpg")]
        et = _make_mock_et([
            (paths[0], {"EXIF:DateTimeOriginal": "-"}),
        ])
        result = _read_chunk(paths, et)
        assert result[paths[0]] is None

    def test_zero_date_falls_through_to_create_date(self):
        """A file whose DateTimeOriginal is the zero-date sentinel
        '0000:00:00 00:00:00' should fall through to CreateDate, not
        latch onto the sentinel."""
        paths = [Path("/fake/a.jpg")]
        et = _make_mock_et([
            (paths[0], {
                "EXIF:DateTimeOriginal": "0000:00:00 00:00:00",
                "EXIF:CreateDate": "2024:03:15 09:00:00",
            }),
        ])
        result = _read_chunk(paths, et)
        assert result[paths[0]] == datetime(2024, 3, 15, 9, 0, 0)

    def test_subsecond_truncation_per_row(self):
        paths = [Path(f"/fake/sub{i}.jpg") for i in range(3)]
        et = _make_mock_et([
            (paths[0], {"EXIF:DateTimeOriginal": "2024:05:02 09:30:00.500"}),
            (paths[1], {"EXIF:DateTimeOriginal": "2024:05:02 09:30:01.123"}),
            (paths[2], {"EXIF:DateTimeOriginal": "2024:05:02 09:30:02.999"}),
        ])
        result = _read_chunk(paths, et)
        assert result[paths[0]] == datetime(2024, 5, 2, 9, 30, 0)
        assert result[paths[1]] == datetime(2024, 5, 2, 9, 30, 1)
        assert result[paths[2]] == datetime(2024, 5, 2, 9, 30, 2)

    def test_tz_suffix_per_row(self):
        paths = [Path(f"/fake/tz{i}.jpg") for i in range(3)]
        et = _make_mock_et([
            (paths[0], {"EXIF:DateTimeOriginal": "2024:05:01 09:30:00+09:00"}),
            (paths[1], {"EXIF:DateTimeOriginal": "2024:05:01 09:30:00-05:00"}),
            (paths[2], {"EXIF:DateTimeOriginal": "2024:05:01 09:30:00+05:45"}),
        ])
        result = _read_chunk(paths, et)
        assert result[paths[0]] == datetime(2024, 5, 1, 9, 30, 0)
        assert result[paths[1]] == datetime(2024, 5, 1, 9, 30, 0)
        assert result[paths[2]] == datetime(2024, 5, 1, 9, 30, 0)

    def test_path_with_spaces_or_unicode(self):
        """Real users have folder names like '東京旅行' or 'My Photos'.
        The path is the SourceFile string; pathlib normalises slashes,
        and JSON doesn't care about unicode in field values."""
        paths = [
            Path("/fake/My Photos/a.jpg"),
            Path("/fake/東京旅行/b.heic"),
            Path("/fake/café/c (copy).jpg"),
        ]
        et = _make_mock_et([
            (paths[0], {"EXIF:DateTimeOriginal": "2024:01:01 12:00:00"}),
            (paths[1], {"EXIF:DateTimeOriginal": "2024:01:02 12:00:00"}),
            (paths[2], {"EXIF:DateTimeOriginal": "2024:01:03 12:00:00"}),
        ])
        result = _read_chunk(paths, et)
        assert result[paths[0]] == datetime(2024, 1, 1, 12, 0, 0)
        assert result[paths[1]] == datetime(2024, 1, 2, 12, 0, 0)
        assert result[paths[2]] == datetime(2024, 1, 3, 12, 0, 0)


# ── _read_chunk: boundary cases ────────────────────────────────────────


class TestReadChunkBoundaries:
    """Pathological / degenerate inputs at the chunk boundary."""

    def test_empty_output_yields_none_for_all_paths(self):
        """If exiftool emits nothing (process died, args invalid) the
        JSON parser returns [], and every path gets None."""
        paths = [Path(f"/fake/x{i}.jpg") for i in range(3)]
        et = MagicMock()
        et.execute.return_value = ""

        result = _read_chunk(paths, et)
        assert all(result[p] is None for p in paths)
        assert set(result.keys()) == set(paths)

    def test_only_summary_yields_none_for_all_paths(self):
        """exiftool successfully ran but reported zero files. Output is
        just the summary line. No JSON brackets → parse returns []."""
        paths = [Path(f"/fake/x{i}.jpg") for i in range(3)]
        et = MagicMock()
        et.execute.return_value = "    0 image files read"

        result = _read_chunk(paths, et)
        assert all(result[p] is None for p in paths)

    def test_empty_array_yields_none_for_all_paths(self):
        """exiftool emitted ``[]\\n0 image files read`` (zero matching files)."""
        paths = [Path(f"/fake/x{i}.jpg") for i in range(3)]
        et = MagicMock()
        et.execute.return_value = "[]\n    0 image files read"

        result = _read_chunk(paths, et)
        assert all(result[p] is None for p in paths)

    def test_malformed_json_yields_none_for_all_paths(self):
        """If interleaved garbage corrupted the JSON (would-be Bug B
        symptom on the old wrapper), every path gets None — never a
        partially-corrupt result for some paths."""
        paths = [Path(f"/fake/x{i}.jpg") for i in range(3)]
        et = MagicMock()
        et.execute.return_value = '[{"SourceFile": "/fake/x0.jpg", "EXIF:DateTimeOriginal": broken'

        result = _read_chunk(paths, et)
        assert all(result[p] is None for p in paths)

    def test_chunk_size_one_works_through_batch_read_dates(self):
        """When chunk_size=1, every chunk has exactly one record."""
        import json as _json

        paths = [Path(f"/fake/c{i}.jpg") for i in range(3)]
        call_count = [0]

        def fake_execute(args, read_timeout=None):
            chunk_paths = [a for a in args if not a.startswith("-")]
            assert len(chunk_paths) == 1
            idx = call_count[0]
            call_count[0] += 1
            records = [{
                "SourceFile": chunk_paths[0],
                "EXIF:DateTimeOriginal": f"2024:01:0{idx + 1} 12:00:00",
            }]
            return _json.dumps(records)

        et = MagicMock()
        et.execute.side_effect = fake_execute

        result = batch_read_dates(paths, et, chunk_size=1)
        assert et.execute.call_count == 3
        assert result[paths[0]] == datetime(2024, 1, 1, 12, 0, 0)
        assert result[paths[1]] == datetime(2024, 1, 2, 12, 0, 0)
        assert result[paths[2]] == datetime(2024, 1, 3, 12, 0, 0)

    def test_record_with_non_string_sourcefile_skipped(self):
        """Defensive: if a record's SourceFile is None or a number (which
        real exiftool never emits but a corrupt blob might), it shouldn't
        crash the binding step — just be ignored."""
        import json as _json

        paths = [Path("/fake/a.jpg")]
        records = [
            {"SourceFile": None, "EXIF:DateTimeOriginal": "1999:12:31 23:59:59"},
            {"SourceFile": "/fake/a.jpg", "EXIF:DateTimeOriginal": "2024:01:01 09:00:00"},
        ]
        et = MagicMock()
        et.execute.return_value = _json.dumps(records)

        result = _read_chunk(paths, et)
        # None-SourceFile record is ignored; the legit one wins.
        assert result[paths[0]] == datetime(2024, 1, 1, 9, 0, 0)


# ── Real-life exiftool output snapshots ────────────────────────────────


_FIXTURE_DIR = Path(__file__).parent / "fixtures" / "exiftool_outputs"


class TestRealExiftoolFixtures:
    """Tests fed by captured real-exiftool ``-j -G`` output from the
    qa/sandbox/ fixtures.

    Snapshot-style: a one-time live capture of exiftool against real
    on-disk files, saved as a plain-text file, then replayed through the
    parser in unit-test land. No live exiftool dependency at test-run
    time, but the input is shape-and-content-faithful to what users hit
    in practice.

    If exiftool ever changes its output format (different JSON key
    casing, different Group prefix scheme, etc.), the static fixtures go
    stale and these tests fail loudly. That's the point — we want to
    know.

    Recapture procedure (manual, when the fixtures need refreshing):

        from scanner.exif import ExiftoolProcess
        with ExiftoolProcess() as et:
            args = ['-j', '-G', '-DateTimeOriginal', '-CreateDate',
                    '-QuickTime:CreateDate', '-fast']
            args += [str(p) for p in paths]
            print(et.execute(args))

    Then write the printed output to the fixture file (one trailing
    newline; preserve exact whitespace including the leading 4-space
    indent on the summary line).
    """

    def _replay(self, fixture_name: str, paths: list[Path]) -> dict:
        """Replay a captured fixture through ``_read_chunk``."""
        output = (_FIXTURE_DIR / fixture_name).read_text(encoding="utf-8").rstrip("\n")
        et = MagicMock()
        et.execute.return_value = output
        return _read_chunk(paths, et)

    def test_exif_edge_batch_all_six_resolve_correctly(self):
        """Replay the 6-file capture from qa/sandbox/exif-edge/, exercising
        every edge-case file in one batch. Each fixture has a known
        intended date (or None for sentinels)."""
        paths = [
            Path("qa/sandbox/exif-edge/createdate_only.jpg"),
            Path("qa/sandbox/exif-edge/dash_sentinel.jpg"),
            Path("qa/sandbox/exif-edge/datetime_tag_only.jpg"),
            Path("qa/sandbox/exif-edge/subsecond.jpg"),
            Path("qa/sandbox/exif-edge/tz_offset.jpg"),
            Path("qa/sandbox/exif-edge/zero_date_sentinel.jpg"),
        ]
        result = self._replay("exif_edge_batch.txt", paths)

        # createdate_only: DateTimeOriginal absent, CreateDate populated.
        assert result[paths[0]] == datetime(2024, 5, 3, 9, 30, 0)
        # dash_sentinel: EXIF:DateTimeOriginal is literally "-", no fallback works → None.
        assert result[paths[1]] is None
        # datetime_tag_only: written via the bare DateTime tag, none of
        # our queried keys present → record exists but no match → None.
        assert result[paths[2]] is None
        # subsecond: '.500' truncated by the [:19] slice.
        assert result[paths[3]] == datetime(2024, 5, 2, 9, 30, 0)
        # tz_offset: '+09:00' suffix dropped.
        assert result[paths[4]] == datetime(2024, 5, 1, 9, 30, 0)
        # zero_date_sentinel: '0000:...' rejected by the prefix check.
        assert result[paths[5]] is None

    def test_mixed_batch_resolves_per_format(self):
        """Replay a 4-file mixed-format capture (HEIC + JPG + MOV + MP4)."""
        paths = [
            Path("qa/sandbox/formats/fmt_heic.heic"),
            Path("qa/sandbox/unique/unique_00.jpg"),
            Path("qa/sandbox/videos/dummy.mov"),
            Path("qa/sandbox/videos/dummy.mp4"),
        ]
        result = self._replay("mixed_batch.txt", paths)

        assert result[paths[0]] == datetime(2024, 4, 1, 10, 0, 0)
        assert result[paths[1]] == datetime(2024, 1, 1, 12, 0, 0)
        assert result[paths[2]] is None
        assert result[paths[3]] is None

    def test_fixture_files_exist(self):
        """Sanity check: ensure the fixture files are present in the
        package. Catches packaging regressions if `__init__.py` files
        get removed."""
        assert (_FIXTURE_DIR / "exif_edge_batch.txt").exists()
        assert (_FIXTURE_DIR / "mixed_batch.txt").exists()


# ── batch_read_extracts (#187 — PR 2) ──────────────────────────────────────


class TestBatchReadExtracts:
    """Extended exiftool batch for the scoring system.

    Critical sentinel contract: after this function runs, ``gps_present`` and
    ``xmp_derived`` are *never* None — they are always explicit booleans
    (False = checked and absent, True = present). A None on either field
    post-pipeline is the silent-dropout regression we are protecting against.
    """

    def test_empty_paths_returns_empty(self):
        from scanner.exif import batch_read_extracts
        et = MagicMock()
        result = batch_read_extracts([], et)
        assert result == {}
        et.execute.assert_not_called()

    def test_gps_present_true_when_latitude_in_record(self):
        from scanner.exif import batch_read_extracts
        paths = [Path("/fake/img.jpg")]
        et = _make_mock_et([
            (paths[0], {
                "EXIF:GPSLatitude": "37 deg 46' 0.00\" N",
                "EXIF:GPSLongitude": "122 deg 25' 0.00\" W",
            }),
        ])
        result = batch_read_extracts(paths, et)
        assert result[paths[0]].gps_present is True

    def test_gps_present_false_when_no_gps_tags(self):
        """Silent-dropout regression: an image without GPS must yield
        gps_present=False (not None), proving the exiftool pass ran."""
        from scanner.exif import batch_read_extracts
        paths = [Path("/fake/img.jpg")]
        et = _make_mock_et([
            (paths[0], {"EXIF:DateTimeOriginal": "2024:06:15 10:30:00"}),
        ])
        result = batch_read_extracts(paths, et)
        assert result[paths[0]].gps_present is False  # NOT None

    def test_gps_present_true_for_video_quicktime_coords(self):
        from scanner.exif import batch_read_extracts
        paths = [Path("/fake/clip.mov")]
        et = _make_mock_et([
            (paths[0], {"QuickTime:GPSCoordinates": "37.7,-122.4"}),
        ])
        result = batch_read_extracts(paths, et)
        assert result[paths[0]].gps_present is True

    def test_xmp_derived_true_when_derivedfrom_present(self):
        from scanner.exif import batch_read_extracts
        paths = [Path("/fake/edited.jpg")]
        et = _make_mock_et([
            (paths[0], {"XMP:DerivedFrom": "uuid:original-abc-123"}),
        ])
        result = batch_read_extracts(paths, et)
        assert result[paths[0]].xmp_derived is True

    def test_xmp_derived_false_when_absent(self):
        """Silent-dropout regression for xmp_derived."""
        from scanner.exif import batch_read_extracts
        paths = [Path("/fake/img.jpg")]
        et = _make_mock_et([(paths[0], None)])
        result = batch_read_extracts(paths, et)
        assert result[paths[0]].xmp_derived is False  # NOT None

    def test_xmp_rating_counts_toward_census_but_has_no_value_field(self):
        """#786 dropped the dead ``xmp_rating`` value field (parsed since
        #187, never consumed — no manifest column, no scoring weight, no
        API). ``XMP:Rating`` presence must still count toward
        ``exif_tag_count`` (a real census-completeness signal) even though
        the rating value itself is no longer extracted."""
        from scanner.exif import batch_read_extracts
        paths = [Path("/fake/img.jpg")]
        et = _make_mock_et([
            (paths[0], {"XMP:Rating": 5}),
        ])
        result = batch_read_extracts(paths, et)
        extract = result[paths[0]]
        assert not hasattr(extract, "xmp_rating")
        assert extract.exif_tag_count == 1

    def test_exif_tag_count_counts_census_tags(self):
        """Count includes only tags in the documented census set
        (image + video tags). Non-census tags like ``EXIF:CreateDate``
        do not contribute even when present in the record."""
        from scanner.exif import batch_read_extracts
        paths = [Path("/fake/img.jpg")]
        et = _make_mock_et([
            (paths[0], {
                "EXIF:DateTimeOriginal": "2024:06:15 10:30:00",
                "EXIF:Make": "Canon",
                "EXIF:Model": "EOS 5D",
                "EXIF:ISO": "400",
                # EXIF:CreateDate is in the date fallback chain but NOT in
                # the census — counting it would double-credit dates.
                "EXIF:CreateDate": "2024:06:15 10:30:00",
            }),
        ])
        result = batch_read_extracts(paths, et)
        assert result[paths[0]].exif_tag_count == 4

    def test_exif_tag_count_zero_when_no_census_tags(self):
        from scanner.exif import batch_read_extracts
        paths = [Path("/fake/img.jpg")]
        et = _make_mock_et([(paths[0], None)])
        result = batch_read_extracts(paths, et)
        assert result[paths[0]].exif_tag_count == 0

    def test_exif_date_tag_records_source_tag(self):
        """When DateTimeOriginal produces the date, exif_date_tag carries
        the exact tag name so the date_provenance scorer (PR 3) can
        weight DateTimeOriginal-derived dates higher than CreateDate
        fallbacks."""
        from scanner.exif import batch_read_extracts
        paths = [Path("/fake/img.jpg")]
        et = _make_mock_et([
            (paths[0], {"EXIF:DateTimeOriginal": "2024:06:15 10:30:00"}),
        ])
        result = batch_read_extracts(paths, et)
        assert result[paths[0]].exif_date == datetime(2024, 6, 15, 10, 30, 0)
        assert result[paths[0]].exif_date_tag == "EXIF:DateTimeOriginal"

    def test_exif_date_tag_fallback_path(self):
        """When DateTimeOriginal is absent, the tag name reflects which
        tag actually produced the date (CreateDate, QuickTime:CreateDate,
        etc.)."""
        from scanner.exif import batch_read_extracts
        paths = [Path("/fake/img.jpg")]
        et = _make_mock_et([
            (paths[0], {"EXIF:CreateDate": "2024:01:01 08:00:00"}),
        ])
        result = batch_read_extracts(paths, et)
        assert result[paths[0]].exif_date == datetime(2024, 1, 1, 8, 0, 0)
        assert result[paths[0]].exif_date_tag == "EXIF:CreateDate"

    def test_extracted_by_marks_exiftool(self):
        """Every MediaExtract returned must have ``"exiftool"`` in
        extracted_by — provenance for debugging/auditing which tool
        produced this file's extract (exiftool vs. the in-memory JPEG
        pass, #786)."""
        from scanner.exif import batch_read_extracts
        paths = [Path("/fake/img.jpg")]
        et = _make_mock_et([(paths[0], None)])
        result = batch_read_extracts(paths, et)
        assert "exiftool" in result[paths[0]].extracted_by

    def test_missing_record_returns_partial_with_error(self):
        """If exiftool returns no record for a path (e.g. file vanished
        mid-batch), we still emit a MediaExtract with extracted_by={
        'exiftool'} and an error message — never silently drop the path."""
        from scanner.exif import batch_read_extracts
        paths = [Path("/fake/img.jpg")]
        et = _make_mock_et([])  # empty output — no records for any path
        result = batch_read_extracts(paths, et)
        assert paths[0] in result
        assert "exiftool" in result[paths[0]].extracted_by
        assert len(result[paths[0]].extraction_errors) == 1
        # All signals stay None for missing records (the scorer treats them
        # as "no signal").
        assert result[paths[0]].gps_present is None

    def test_chunking_calls_execute_multiple_times(self):
        """Same chunking semantics as batch_read_dates — chunk_size bounds the
        outer chunk; each file is still its own execute call."""
        import json as _json
        from scanner.exif import batch_read_extracts

        paths = [Path(f"/fake/{i}.jpg") for i in range(5)]

        def fake_execute(args, read_timeout=None):
            chunk_paths = [a for a in args if not a.startswith("-")]
            records = [{"SourceFile": p} for p in chunk_paths]
            return _json.dumps(records)

        et = MagicMock()
        et.execute.side_effect = fake_execute

        batch_read_extracts(paths, et, chunk_size=2)
        assert et.execute.call_count == 5  # one -execute per file

    def test_args_omit_fast_flag(self):
        """Critical: the extended batch must NOT use ``-fast``. GPS and
        XMP tags live in segments past the first IFD that ``-fast`` skips,
        so including it would silently zero out gps_present / xmp_derived
        for every file. Regression-protect that decision."""
        from scanner.exif import batch_read_extracts
        paths = [Path("/fake/img.jpg")]
        et = _make_mock_et([(paths[0], None)])
        batch_read_extracts(paths, et)
        called_args = et.execute.call_args[0][0]
        assert "-fast" not in called_args

    def test_args_include_gps_and_xmp_selectors(self):
        """Sanity check that the new tag selectors actually reach exiftool.
        If someone removes ``-GPSLatitude`` later, gps_present would always
        be False — caught here at the args layer instead of in production."""
        from scanner.exif import batch_read_extracts
        paths = [Path("/fake/img.jpg")]
        et = _make_mock_et([(paths[0], None)])
        batch_read_extracts(paths, et)
        called_args = et.execute.call_args[0][0]
        # GPS
        assert "-GPSLatitude" in called_args
        assert "-QuickTime:GPSCoordinates" in called_args
        # XMP provenance + rating
        assert "-XMP-xmpMM:DerivedFrom" in called_args
        assert "-XMP:Rating" in called_args


# ── Per-batch read budget for -execute (2026-11-05 NAS regression) ─────────


def _per_file_block_buffered_proc(delay_for) -> MagicMock:
    """Fake exiftool that answers each ``-execute`` like Perl writing to a
    pipe: nothing arrives for the sum of ``delay_for(p)`` over the call's paths, then that call's
    output (one record) and the ``{ready}`` sentinel arrive at once. The
    fake reads the paths out of the command text it is sent, so every call
    gets its own answer, and a multi-path call waits once per path."""
    import json as _json
    import queue as _queue
    import threading as _threading

    out: "_queue.Queue[str]" = _queue.Queue()

    def write(cmd: str) -> None:
        lines = cmd.splitlines()
        if "-execute" not in lines:
            return  # ``-stay_open False`` from close(): nothing to answer
        paths = [ln for ln in lines if ln and not ln.startswith("-")]
        records = [
            {"SourceFile": p, "EXIF:DateTimeOriginal": "2024:01:01 12:00:00"}
            for p in paths
        ]
        chunk = _json.dumps(records).splitlines(keepends=True) + ["{ready}\n"]

        def emit() -> None:
            for line in chunk:
                out.put(line)

        timer = _threading.Timer(sum(delay_for(p) for p in paths), emit)
        timer.daemon = True
        timer.start()

    proc = MagicMock()
    proc.stdin = MagicMock()
    proc.stdin.write.side_effect = write
    proc.stdout = MagicMock()
    proc.stdout.readline.side_effect = out.get
    proc.stderr = MagicMock()
    proc.stderr.readline.side_effect = lambda: ""
    return proc


class TestExecuteBudgetPerBatch:
    """Read budget is per ``-execute`` call, and each call carries one file.

    Production numbers: a 300 s base per file (a bandwidth-starved NAS during
    HASH silenced 16-file calls for > 360 s) plus 12 s per cost unit. The
    tests scale the constants down (base 0.4 s, 0.2 s per unit) and keep the
    same ratio of delay to budget.
    """

    @staticmethod
    def _scale_down(monkeypatch) -> None:
        from scanner import exif

        monkeypatch.setattr(exif, "_EXIFTOOL_READ_TIMEOUT_SECONDS", 0.4)
        monkeypatch.setattr(exif, "_EXIFTOOL_UNIT_SECONDS", 0.2, raising=False)
        # ``execute()``'s default read_timeout is bound at def time to the
        # base; scale that default too, so a caller that omits it is measured
        # at the same scaled-down budget.
        monkeypatch.setattr(exif.ExiftoolProcess.execute, "__defaults__", (0.4,))

    def test_slow_block_buffered_file_is_not_killed(self, monkeypatch):
        """Regression for 2026-11-05: each file's first output arrives after
        0.5 s, which is above the 0.4 s base but within that file's 0.6 s
        budget (0.4 + 0.2 for one image). Every record must come back."""
        from scanner import exif

        self._scale_down(monkeypatch)
        paths = [Path(f"/fake/{i}.heic") for i in range(3)]
        proc = _per_file_block_buffered_proc(lambda p: 0.5)
        monkeypatch.setattr(exif.subprocess, "Popen", lambda *a, **k: proc)

        with exif.ExiftoolProcess() as et:
            result = exif.batch_read_extracts(paths, et)

        assert set(result) == set(paths)
        assert all(result[p].exif_date is not None for p in paths)

    def test_truly_wedged_file_still_raises_timeout(self, monkeypatch):
        """A delay beyond the per-file budget is still a wedge: the timeout
        must propagate so PR #1035's rotation can fire."""
        from scanner import exif

        self._scale_down(monkeypatch)
        paths = [Path(f"/fake/{i}.heic") for i in range(3)]
        proc = _per_file_block_buffered_proc(lambda p: 3.0)
        monkeypatch.setattr(exif.subprocess, "Popen", lambda *a, **k: proc)

        with exif.ExiftoolProcess() as et:
            with pytest.raises(exif.ExiftoolTimeout) as info:
                exif.batch_read_extracts(paths, et)
        # The message carries the path count and elapsed time for diagnosis.
        import re as _re

        assert _re.search(r"\(1 paths, [\d.]+s since -execute\)", str(info.value))
        assert "wedged" in str(info.value)

    def test_silent_file_times_out_and_later_files_are_not_sent(self, monkeypatch):
        """File 3 of 5 stays silent beyond its budget. Files 1-2 complete,
        file 3 raises ``ExiftoolTimeout``, and files 4-5 are never sent: the
        ``execute`` spy sees exactly three calls."""
        from scanner import exif

        self._scale_down(monkeypatch)
        paths = [Path(f"/fake/{i}.heic") for i in range(5)]
        silent = str(paths[2])
        proc = _per_file_block_buffered_proc(
            lambda p: 3.0 if p == silent else 0.0,
        )
        monkeypatch.setattr(exif.subprocess, "Popen", lambda *a, **k: proc)
        real_execute = exif.ExiftoolProcess.execute
        sent: list[list] = []

        def spy(self, args, read_timeout=None):
            sent.append(list(args))
            return real_execute(self, args, read_timeout=read_timeout)

        monkeypatch.setattr(exif.ExiftoolProcess, "execute", spy)

        with exif.ExiftoolProcess() as et:
            with pytest.raises(exif.ExiftoolTimeout):
                exif.batch_read_extracts(paths, et)

        assert len(sent) == 3
        assert [args[-1] for args in sent] == [str(p) for p in paths[:3]]

    def test_budget_counts_cost_units(self):
        """Image = 1 unit (12 s), video = 4 units. 25 images → 300 + 25×12;
        6 videos = 24 units → 300 + 24×12; 3 images + 2 videos = 11 units."""
        from scanner import exif

        images = [Path(f"/fake/{i}.jpg") for i in range(25)]
        videos = [Path(f"/fake/{i}.mov") for i in range(6)]
        mixed = [Path(f"/fake/{i}.heic") for i in range(3)]
        mixed += [Path(f"/fake/v{i}.mp4") for i in range(2)]
        assert exif.execute_budget(images) == 300.0 + 25 * 12.0
        assert exif.execute_budget(videos) == 300.0 + 24 * 12.0
        assert exif.execute_budget(mixed) == 300.0 + 11 * 12.0

    def test_sixty_paths_are_sent_one_per_execute_with_per_file_budget(self):
        """60 paths in one outer chunk → sixty ``-execute`` calls, each
        carrying exactly one path and that path's own budget; all 60 records
        come back keyed by path."""
        import json as _json
        from scanner import exif

        paths = [Path(f"/fake/{i}.jpg") for i in range(60)]
        calls: list[tuple[list, float]] = []

        def fake_execute(args, read_timeout=None):
            batch = [a for a in args if not a.startswith("-")]
            calls.append((batch, read_timeout))
            return _json.dumps([{"SourceFile": p} for p in batch])

        et = MagicMock()
        et.execute.side_effect = fake_execute

        result = exif.batch_read_extracts(paths, et, chunk_size=500)

        assert et.execute.call_count == 60
        assert [batch for batch, _ in calls] == [[str(p)] for p in paths]
        assert [t for _, t in calls] == [exif.execute_budget([p]) for p in paths]
        assert set(result) == set(paths)
        assert len(result) == 60

    def test_timeout_message_names_the_wedged_file(self, monkeypatch):
        """Master's message counted paths but never said which one wedged, so
        the log could not name the file. One path per -execute now names it."""
        from scanner import exif

        self._scale_down(monkeypatch)
        paths = [Path("/fake/wedged.heic")]
        proc = _per_file_block_buffered_proc(lambda p: 3.0)
        monkeypatch.setattr(exif.subprocess, "Popen", lambda *a, **k: proc)

        with exif.ExiftoolProcess() as et:
            with pytest.raises(exif.ExiftoolTimeout) as info:
                exif.batch_read_extracts(paths, et)

        assert str(paths[0]) in str(info.value)

    def test_batch_timeout_carries_records_read_and_resume_point(self):
        """Third of five files wedges. The timeout carries the two records read
        before it, the wedged path, and the two unsent paths after it, so the
        consumer can resume after the wedged file. Master has no such type:
        it would re-raise a bare timeout and the caller could only retry all five."""
        import json as _json
        from scanner import exif

        paths = [Path(f"/fake/{i}.jpg") for i in range(5)]
        sent: list[str] = []

        def fake_execute(args, read_timeout=None):
            path = args[-1]
            sent.append(path)
            if path == str(paths[2]):
                raise exif.ExiftoolTimeout("stalled")
            return _json.dumps([{"SourceFile": path}])

        et = MagicMock()
        et.execute.side_effect = fake_execute

        with pytest.raises(exif.ExiftoolBatchTimeout) as info:
            exif._execute_in_batches(et, ["-j", "-G"], paths)

        exc = info.value
        assert isinstance(exc, exif.ExiftoolTimeout)
        assert [r["SourceFile"] for r in exc.completed] == [str(p) for p in paths[:2]]
        assert exc.completed_paths == paths[:2]
        assert exc.failed_path == paths[2]
        assert exc.remaining == paths[3:]
        assert sent == [str(p) for p in paths[:3]], "no file after the wedge is sent"


# ── Sub-second / offset on the exiftool path (#820) ────────────────────────


class TestSubsecExiftoolPath:
    """``SubSecTimeOriginal`` / ``OffsetTimeOriginal`` on the HEIC/RAW/video
    path. ``shot_date`` is truncated to whole seconds by design, so these
    two values are the ONLY thing separating frames of a burst shot in the
    same second — dropping either one loses the ordering entirely."""

    @pytest.mark.parametrize(
        "raw, expected",
        [
            (None, None),        # tag absent — the only case that may be None
            (0, "0"),            # 0 ms IS a value; falsy in Python, real in EXIF
            (5, "5"),            # exiftool's int form (728 of 824 real files)
            ("05", "05"),        # its str form — leading zero is 50 ms, not 500
            ("087", "087"),
            ("", None),          # tag present but empty → no signal
            ("   ", None),       # whitespace-only, same
            ("  414  ", "414"),  # real value with padding survives
        ],
    )
    def test_subsec_exiftool_value_domain(self, raw, expected):
        """The whole value domain of ``_subsec_text``, including the halves
        the implementing sample never hit.

        ``0`` is the trap: it is the one falsy input that must NOT become
        ``None``. Simplifying the guard to ``if not raw: return None`` — the
        obvious tidy-up — would silently drop the 0 ms frame of a burst, and
        without this case no test would go red. ``''`` and whitespace are the
        opposite corner: present-but-empty is genuinely no signal, so it must
        NOT be stored as a sub-second that would sort ahead of every real one.
        """
        assert _subsec_text(raw) == expected

    def test_subsec_exiftool_int_json_value_lands_on_extract(self):
        """exiftool's ``-j`` emits SubSecTimeOriginal as a JSON **int**
        whenever the value has no leading zero — 728 of 824 dated files
        measured on the real NAS library. A str-only guard would drop 88 %
        of them silently, so the coercion must accept an int."""
        from scanner.exif import batch_read_extracts
        paths = [Path("/fake/burst1.heic")]
        et = _make_mock_et([
            (paths[0], {
                "EXIF:DateTimeOriginal": "2024:06:27 21:34:03",
                "EXIF:SubSecTimeOriginal": 958,
                "EXIF:OffsetTimeOriginal": "+09:00",
            }),
        ])
        result = batch_read_extracts(paths, et)
        assert result[paths[0]].subsec_time_original == "958"
        assert result[paths[0]].offset_time_original == "+09:00"

    def test_subsec_exiftool_leading_zero_string_kept_verbatim(self):
        """The other 96 of 824: exiftool quotes exactly the values whose
        leading zero JSON cannot express. ``"087"`` is 87 ms; parsing it as
        a number and re-rendering would make it 870 ms and reorder the
        burst, so the digits are stored as text, unnormalised."""
        from scanner.exif import batch_read_extracts
        paths = [Path("/fake/burst2.heic")]
        et = _make_mock_et([
            (paths[0], {"EXIF:SubSecTimeOriginal": "087"}),
        ])
        result = batch_read_extracts(paths, et)
        assert result[paths[0]].subsec_time_original == "087"

    def test_subsec_exiftool_absent_tag_is_none(self):
        """A camera that writes no sub-second tag must leave the column
        NULL, not "" — "" would sort as a real sub-second value below every
        other frame."""
        from scanner.exif import batch_read_extracts
        paths = [Path("/fake/plain.heic")]
        et = _make_mock_et([
            (paths[0], {"EXIF:DateTimeOriginal": "2024:06:15 10:30:00"}),
        ])
        result = batch_read_extracts(paths, et)
        assert result[paths[0]].subsec_time_original is None
        assert result[paths[0]].offset_time_original is None

    def test_subsec_exiftool_selectors_reach_exiftool(self):
        """Same rationale as ``test_args_include_gps_and_xmp_selectors``:
        drop the selector and the field is silently None for every file,
        with nothing in the manifest to show the tag was never asked for."""
        from scanner.exif import batch_read_extracts
        paths = [Path("/fake/img.heic")]
        et = _make_mock_et([(paths[0], None)])
        batch_read_extracts(paths, et)
        called_args = et.execute.call_args[0][0]
        assert "-EXIF:SubSecTimeOriginal" in called_args
        assert "-EXIF:OffsetTimeOriginal" in called_args

    def test_subsec_exiftool_does_not_change_exif_tag_count(self):
        """The two new tags must stay OUT of the completeness census. If
        they joined it, every re-scanned file would gain up to 2 tags,
        which moves the EXIF-completeness sub-score and therefore the
        keeper pick for groups that were previously tied — a scoring
        change disguised as a metadata addition."""
        from scanner.exif import batch_read_extracts
        paths = [Path("/fake/a.heic"), Path("/fake/b.heic")]
        et = _make_mock_et([
            (paths[0], {"EXIF:Make": "Apple", "EXIF:Model": "iPhone 15"}),
            (paths[1], {
                "EXIF:Make": "Apple", "EXIF:Model": "iPhone 15",
                "EXIF:SubSecTimeOriginal": 958,
                "EXIF:OffsetTimeOriginal": "+09:00",
            }),
        ])
        result = batch_read_extracts(paths, et)
        assert (
            result[paths[0]].exif_tag_count == result[paths[1]].exif_tag_count == 2
        )


class TestContentIdentifierExtract:
    """GROUPING 10 (G1) — the Apple ContentIdentifier read from a synthetic
    exiftool record. No exiftool runs here: the pytest job has none, and the
    value domain is the same whichever key carries it."""

    _UUID = "a1b2c3d4-0000-4000-8000-00000000abcd"

    @pytest.mark.parametrize("key", [
        "QuickTime:ContentIdentifier",
        "MakerNotes:ContentIdentifier",
        "MakerNotes:MediaGroupUUID",
    ])
    def test_each_key_yields_upper_cased_value(self, key):
        """All three keys are read, and the value is upper-cased so the still
        and its video compare equal whatever case each file wrote."""
        from scanner.exif import _record_to_extract

        ex = _record_to_extract(Path("/fake/IMG_1.HEIC"), {key: self._UUID})
        assert ex.content_identifier == self._UUID.upper()

    def test_quicktime_key_wins_over_makernote_key(self):
        from scanner.exif import _record_to_extract

        rec = {
            "QuickTime:ContentIdentifier": "QT-ID",
            "MakerNotes:ContentIdentifier": "MN-ID",
            "MakerNotes:MediaGroupUUID": "GROUP-ID",
        }
        ex = _record_to_extract(Path("/fake/IMG_1.MOV"), rec)
        assert ex.content_identifier == "QT-ID"

    def test_makernote_key_used_when_quicktime_absent(self):
        from scanner.exif import _record_to_extract

        rec = {"MakerNotes:ContentIdentifier": "MN-ID", "MakerNotes:MediaGroupUUID": "G"}
        ex = _record_to_extract(Path("/fake/IMG_1.JPG"), rec)
        assert ex.content_identifier == "MN-ID"

    @pytest.mark.parametrize("rec", [
        {},
        {"QuickTime:ContentIdentifier": ""},
        {"QuickTime:ContentIdentifier": "   "},
        {"MakerNotes:ContentIdentifier": ""},
    ])
    def test_absent_or_empty_is_none(self, rec):
        """A missing identity is no evidence, never a match: None, not ''."""
        from scanner.exif import _record_to_extract

        assert _record_to_extract(Path("/fake/x.MOV"), rec).content_identifier is None

    def test_identifier_does_not_change_exif_tag_count(self):
        """The three keys stay OUT of ``_CENSUS_TAGS``: adding one to the
        census would move every composite score for files that carry it."""
        from scanner.exif import _CENSUS_TAGS, _CONTENT_ID_KEYS, _record_to_extract

        for key in _CONTENT_ID_KEYS:
            assert key not in _CENSUS_TAGS
        base = {"EXIF:Make": "Apple", "EXIF:Model": "iPhone 15"}
        without = _record_to_extract(Path("/fake/a.HEIC"), dict(base))
        with_id = _record_to_extract(
            Path("/fake/a.HEIC"), {**base, "MakerNotes:ContentIdentifier": self._UUID},
        )
        assert without.exif_tag_count == with_id.exif_tag_count == 2

    def test_args_request_both_identifier_families(self):
        """Without the selectors the field is silently None for every file.
        The group is left unqualified so both QuickTime and MakerNote keys
        come back."""
        from scanner.exif import batch_read_extracts

        paths = [Path("/fake/live.MOV")]
        et = _make_mock_et([(paths[0], None)])
        batch_read_extracts(paths, et)
        called_args = et.execute.call_args[0][0]
        assert "-ContentIdentifier" in called_args
        assert "-MediaGroupUUID" in called_args


# ── HashResult.to_media_extract adapter (#187 — PR 2) ──────────────────────


class TestHashResultToMediaExtract:
    """HashResult is the existing single-read hasher output. The adapter
    converts it into a MediaExtract — for JPEG (#786) the caller
    (``core/app_service/scan_runner.py::_route_outcome``) enriches this
    directly with the in-memory scoring signals and writes it straight
    into the pipeline's ``extracts`` dict; for other formats it documents
    what PIL/rawpy contributed.

    extracted_by must reflect which tools actually contributed data.
    """

    def test_jpeg_extract_marks_hasher_and_pil(self):
        from scanner.dedup import HashResult
        from scanner.walker import FileRecord
        rec = FileRecord(
            path=Path("/x/a.jpg"), source_label="src",
            file_type="jpeg",
        )
        hr = HashResult(
            record=rec, sha256="abc", phash="defg",
            exif_date=datetime(2024, 1, 1, 12, 0, 0),
            mean_color="100,120,140",
            pixel_width=4032, pixel_height=3024,
        )
        me = hr.to_media_extract()
        assert me.path == Path("/x/a.jpg")
        assert me.file_type == "jpeg"
        assert me.sha256 == "abc"
        assert me.phash == "defg"
        assert me.mean_color == "100,120,140"
        assert me.pixel_width == 4032
        assert me.extracted_by == {"hasher", "pil"}

    def test_raw_extract_marks_rawpy(self):
        """For RAW files with dims, rawpy must be in extracted_by —
        provenance that the sensor dims (not PIL's thumbnail) were used."""
        from scanner.dedup import HashResult
        from scanner.walker import FileRecord
        rec = FileRecord(
            path=Path("/x/photo.nef"), source_label="src",
            file_type="raw",
        )
        hr = HashResult(
            record=rec, sha256="abc", phash="thumbphash",
            exif_date=None,  # RAW dates come from exiftool, not PIL
            pixel_width=6000, pixel_height=4000,
        )
        me = hr.to_media_extract()
        assert "rawpy" in me.extracted_by
        assert "pil" in me.extracted_by   # phash means PIL also ran
        assert "hasher" in me.extracted_by

    def test_video_extract_marks_only_hasher(self):
        """Video files: only sha256 is computed (streamed); no PIL, no rawpy."""
        from scanner.dedup import HashResult
        from scanner.walker import FileRecord
        rec = FileRecord(
            path=Path("/x/clip.mov"), source_label="src",
            file_type="mov",
        )
        hr = HashResult(
            record=rec, sha256="abc", phash=None,
            exif_date=None,
        )
        me = hr.to_media_extract()
        assert me.extracted_by == {"hasher"}

    def test_no_exif_date_tag_from_pil(self):
        """PIL doesn't surface which EXIF IFD/tag produced the date, so
        exif_date_tag is None on a PIL-only partial. The exiftool partial
        fills it in during merge."""
        from scanner.dedup import HashResult
        from scanner.walker import FileRecord
        rec = FileRecord(
            path=Path("/x/a.jpg"), source_label="src",
            file_type="jpeg",
        )
        hr = HashResult(
            record=rec, sha256="abc", phash="defg",
            exif_date=datetime(2024, 1, 1, 12, 0, 0),
        )
        me = hr.to_media_extract()
        assert me.exif_date == datetime(2024, 1, 1, 12, 0, 0)
        assert me.exif_date_tag is None


# --- #549(a) — shared KILL_ON_JOB_CLOSE assignment helper ---


def test_assign_pid_to_kill_job_noop_without_job(monkeypatch):
    """Fail-open: with no Job Object available (POSIX, pywin32 missing, or a
    Win32 failure creating the job) the assignment is a no-op that returns
    False and never raises — so a scan on an unsupported platform is not
    aborted, and a caller can treat the result as a soft hint. This is the
    contract both ExiftoolProcess and the #549 process-pool path rely on.
    """
    from scanner import exif

    monkeypatch.setattr(exif, "_get_kill_on_close_job", lambda: None)
    assert exif.assign_pid_to_kill_job(12345) is False


@pytest.mark.skipif(
    sys.platform != "win32",
    reason=(
        "Win32 Job Object API is Windows-only; mocking win32api.OpenProcess "
        "would be the banned padding pattern (it can't catch the int() "
        "handle-lifetime regression). Skipped on POSIX — that path is "
        "covered by test_assign_pid_to_kill_job_noop_without_job above."
    ),
)
def test_assign_pid_to_kill_job_real_child_win32():
    """#555 regression: assign_pid_to_kill_job must return True against a
    real live child process.

    Before the fix, win32api.OpenProcess() returned a PyHANDLE that was
    immediately wrapped in int(), dropping the Python object and closing
    the OS handle on GC. AssignProcessToJobObject then received a stale
    handle → ERROR_INVALID_HANDLE (6), the bare except swallowed it, and
    assign returned False. Nothing was ever placed in the kill-on-close
    job, so exiftool and process-pool workers orphaned on a hard parent-kill.

    This test spawns a real short-lived child (15-second sleep) and asserts
    the assignment succeeds. It would return False (not True) against the
    int()-wrapped handle, so it catches the exact regression.
    """
    import subprocess as _subprocess
    from scanner import exif

    child = _subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(15)"]
    )
    try:
        result = exif.assign_pid_to_kill_job(child.pid)
        assert result is True, (
            f"assign_pid_to_kill_job returned {result!r} for pid {child.pid} — "
            "likely the int(PyHANDLE) regression: the OS handle was closed "
            "before AssignProcessToJobObject ran."
        )
    finally:
        child.kill()
        child.wait()


# --- #561 — hard-kill for the scan cancel path ---


def test_exiftool_process_kill_terminates_subprocess():
    """#561 — kill() hard-terminates the exiftool subprocess so a consumer
    wedged in a batch unblocks (execute() hits EOF) instead of the cancel join
    timing out and orphaning the process. Uses a fake Popen (no real exiftool
    spawn) — bypasses __init__ to avoid launching a process."""
    from scanner.exif import ExiftoolProcess

    class _FakeProc:
        def __init__(self):
            self.killed = False

        def kill(self):
            self.killed = True

    et = ExiftoolProcess.__new__(ExiftoolProcess)
    et.proc = _FakeProc()
    et.kill()
    assert et.proc.killed is True


def test_exiftool_process_kill_is_best_effort():
    """kill() must never raise — it runs from the cancel path, so a double-kill
    or an already-dead process must not abort teardown."""
    from scanner.exif import ExiftoolProcess

    class _BoomProc:
        def kill(self):
            raise OSError("already dead")

    et = ExiftoolProcess.__new__(ExiftoolProcess)
    et.proc = _BoomProc()
    et.kill()  # must not raise


# --- #558 — gated exiftool kill-on-close (avoid job-nesting corruption) ---


def test_process_in_any_job_true_on_posix(monkeypatch):
    """On non-Windows the Job Object machinery is inert; the gate reports
    'in a job' (True) so exiftool is never jailed and the Windows-only API is
    never touched. This is what keeps the whole #460/#558 reaping path a clean
    no-op on POSIX/macOS dev and CI hosts."""
    from scanner import exif

    monkeypatch.setattr(exif.sys, "platform", "linux")
    assert exif._process_in_any_job() is True


def test_process_in_any_job_failsafe_without_pywin32(monkeypatch):
    """Fail-safe: when the platform reports Windows but pywin32 can't be
    imported (a dev checkout without the optional deps, or a locked-down host),
    the gate returns True so exiftool is NOT jailed — the no-corruption choice —
    rather than raising into ``ExiftoolProcess.__init__``. Mirrors the
    optional-pywin32 fallback ``_get_kill_on_close_job`` already relies on, and
    is the only way to exercise the except branch on the Windows coverage host
    (where pywin32 IS present)."""
    import builtins

    from scanner import exif

    monkeypatch.setattr(exif.sys, "platform", "win32")
    real_import = builtins.__import__

    def _no_pywin32(name, *args, **kwargs):
        if name in ("win32api", "win32job"):
            raise ImportError(f"simulated missing optional dep: {name}")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", _no_pywin32)
    assert exif._process_in_any_job() is True


def _fake_exiftool_proc(pid: int) -> MagicMock:
    """Minimal stand-in for the exiftool Popen object: stdout yields the
    ``{ready}`` sentinel then EOF and stderr EOFs immediately, so the reader /
    drain threads exit and ``ExiftoolProcess.__init__`` completes without a
    real exiftool spawn."""
    proc = MagicMock()
    proc.pid = pid
    stdout_iter = iter(["{ready}\n", ""])
    proc.stdout.readline.side_effect = lambda: next(stdout_iter, "")
    stderr_iter = iter([""])
    proc.stderr.readline.side_effect = lambda: next(stderr_iter, "")
    return proc


def test_exiftool_jailed_when_parent_not_in_job(monkeypatch):
    """#558 — on a bare desktop (NOT already inside a Job Object) the exiftool
    launcher IS assigned to the KILL_ON_JOB_CLOSE job, restoring #460's
    hard-exit reaping: a crash / Task Manager force-kill of the parent no longer
    orphans exiftool holding handles into the scanned tree (the Explorer-freeze
    #460 was filed for)."""
    from scanner import exif

    assigned: list[int] = []
    monkeypatch.setattr(
        exif.subprocess, "Popen", lambda *a, **k: _fake_exiftool_proc(4242)
    )
    monkeypatch.setattr(exif, "_process_in_any_job", lambda: False)
    monkeypatch.setattr(
        exif, "assign_pid_to_kill_job", lambda pid: assigned.append(pid) or True
    )

    exif.ExiftoolProcess()
    assert assigned == [4242]


def test_exiftool_not_jailed_when_parent_in_job(monkeypatch):
    """#558 / #556 regression — when the parent is ALREADY in a job (the
    GitHub Actions runner, a console host), exiftool is NOT assigned, so our
    KILL_ON_JOB_CLOSE job never nests under the outer job and exiftool's PAR
    child interpreter is never starved/killed by the outer job's intersected
    limits. This is the exact condition that broke s42_scoring in #556
    (non-deterministic NULL exif_tag_count) — the gate prevents it."""
    from scanner import exif

    assigned: list[int] = []
    monkeypatch.setattr(
        exif.subprocess, "Popen", lambda *a, **k: _fake_exiftool_proc(4242)
    )
    monkeypatch.setattr(exif, "_process_in_any_job", lambda: True)
    monkeypatch.setattr(
        exif, "assign_pid_to_kill_job", lambda pid: assigned.append(pid) or True
    )

    exif.ExiftoolProcess()
    assert assigned == []


# ── extract_pil_scoring_signals — in-memory JPEG extraction (#786) ─────────
#
# Layer 1: pure logic against synthetic PIL images, no exiftool involved.
# Real-exiftool ground-truth parity lives at layer 2:
# tests/integration/test_scanner_exif_parity.py (skip-if-missing exiftool).


def _synthetic_jpeg(
    path,
    *,
    main_ifd: dict | None = None,
    exif_ifd: dict | None = None,
    gps_ifd: dict | None = None,
    xmp: bytes | None = None,
) -> None:
    """Build a real JPEG with the given raw EXIF/GPS/XMP tags — same
    no-piexif technique ``scripts/make_qa_sandbox.py`` uses (write via
    ``img.getexif()`` + ``exif.tobytes()``, reopen to get a real,
    decodable file)."""
    from PIL import Image
    import numpy as np

    arr = np.zeros((32, 32, 3), dtype=np.uint8)
    img = Image.fromarray(arr)
    exif = img.getexif()
    for tag_id, value in (main_ifd or {}).items():
        exif[tag_id] = value
    if exif_ifd:
        sub = exif.get_ifd(0x8769)
        for tag_id, value in exif_ifd.items():
            sub[tag_id] = value
    if gps_ifd:
        sub = exif.get_ifd(0x8825)
        for tag_id, value in gps_ifd.items():
            sub[tag_id] = value
    save_kwargs = {"exif": exif.tobytes()}
    if xmp is not None:
        save_kwargs["xmp"] = xmp
    img.save(str(path), "JPEG", quality=90, **save_kwargs)


def _open_and_extract(path) -> dict:
    from PIL import Image
    with Image.open(path) as img:
        return extract_pil_scoring_signals(img)


def _xmp_date_packet(*, datetime_original: str | None = None, create_date: str | None = None) -> bytes:
    """Build a minimal real XMP packet carrying the given ISO-8601 date(s)
    as compact attributes (the Lightroom/Photoshop shape verified live
    against real exiftool — see _xmp_date_string's docstring)."""
    attrs = []
    if datetime_original is not None:
        attrs.append(f'exif:DateTimeOriginal="{datetime_original}"')
    if create_date is not None:
        attrs.append(f'xmp:CreateDate="{create_date}"')
    return (
        b'<x:xmpmeta xmlns:x="adobe:ns:meta/">'
        b'<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
        b'<rdf:Description rdf:about=""'
        b' xmlns:exif="http://ns.adobe.com/exif/1.0/"'
        b' xmlns:xmp="http://ns.adobe.com/xap/1.0/" '
        + " ".join(attrs).encode() +
        b'/></rdf:RDF></x:xmpmeta>'
    )


class TestExtractPilScoringSignalsRobustness:
    """getexif() itself can raise on a malformed base EXIF IFD (#793)."""

    def test_getexif_raising_does_not_crash(self):
        """A malformed base EXIF IFD makes PIL's ``getexif()`` raise (e.g.
        ``SyntaxError`` / ``struct.error``) even on an otherwise-decodable
        image. ``extract_pil_scoring_signals`` must degrade to empty-EXIF
        signals, not propagate — otherwise the broad except in
        ``compute_from_bytes`` turns the file into a HashFailure and drops it
        from the manifest entirely (#793)."""
        img = MagicMock()
        img.getexif.side_effect = SyntaxError("malformed EXIF IFD")
        img.info = {}  # no XMP either

        signals = extract_pil_scoring_signals(img)  # must NOT raise

        assert isinstance(signals, dict)
        assert signals["exif_date"] is None
        assert signals["gps_present"] is False


class TestExtractPilScoringSignalsDateChain:
    """Date fallback chain — EXACT exiftool precedence order (_JSON_DATE_KEYS'
    EXIF portion): EXIF:DateTimeOriginal -> XMP:DateTimeOriginal ->
    EXIF:CreateDate -> XMP:CreateDate. EXIF tags are checked in both the
    ExifIFD sub-block and IFD0 (real exiftool reports both placements under
    the ``EXIF:`` group regardless of physical IFD — verified live; some
    tools, incl. this repo's own qa/sandbox generators, write straight to
    IFD0)."""

    def test_date_time_original_in_exif_ifd(self, tmp_path):
        p = tmp_path / "a.jpg"
        _synthetic_jpeg(p, exif_ifd={36867: "2024:08:01 12:00:00"})
        result = _open_and_extract(p)
        assert result["exif_date"] == datetime(2024, 8, 1, 12, 0, 0)
        assert result["exif_date_tag"] == "EXIF:DateTimeOriginal"

    def test_date_time_original_in_main_ifd(self, tmp_path):
        """qa/sandbox's own fixtures write DateTimeOriginal directly to
        IFD0 — must still resolve (regression for #786's own test corpus)."""
        p = tmp_path / "a.jpg"
        _synthetic_jpeg(p, main_ifd={36867: "2024:08:01 12:00:00"})
        result = _open_and_extract(p)
        assert result["exif_date"] == datetime(2024, 8, 1, 12, 0, 0)
        assert result["exif_date_tag"] == "EXIF:DateTimeOriginal"

    def test_falls_back_to_createdate(self, tmp_path):
        p = tmp_path / "a.jpg"
        _synthetic_jpeg(p, main_ifd={36868: "2024:05:03 09:30:00"})
        result = _open_and_extract(p)
        assert result["exif_date"] == datetime(2024, 5, 3, 9, 30, 0)
        assert result["exif_date_tag"] == "EXIF:CreateDate"

    def test_datetime_original_wins_over_createdate(self, tmp_path):
        p = tmp_path / "a.jpg"
        _synthetic_jpeg(
            p,
            exif_ifd={36867: "2024:08:01 12:00:00", 36868: "2020:01:01 00:00:00"},
        )
        result = _open_and_extract(p)
        assert result["exif_date"] == datetime(2024, 8, 1, 12, 0, 0)
        assert result["exif_date_tag"] == "EXIF:DateTimeOriginal"

    def test_none_when_neither_tag_present(self, tmp_path):
        p = tmp_path / "a.jpg"
        _synthetic_jpeg(p)
        result = _open_and_extract(p)
        assert result["exif_date"] is None
        assert result["exif_date_tag"] is None

    def test_falls_back_to_xmp_datetime_original_when_no_exif_date(self, tmp_path):
        """A JPEG with NO EXIF date tags at all but a real XMP
        exif:DateTimeOriginal must not silently lose its date — this is
        the exact regression a fresh-context review caught: the chain
        used to stop at EXIF:CreateDate and never check XMP."""
        p = tmp_path / "a.jpg"
        _synthetic_jpeg(
            p, xmp=_xmp_date_packet(datetime_original="2024-07-15T10:30:00")
        )
        result = _open_and_extract(p)
        assert result["exif_date"] == datetime(2024, 7, 15, 10, 30, 0)
        assert result["exif_date_tag"] == "XMP:DateTimeOriginal"

    def test_falls_back_to_xmp_createdate_when_only_that_is_present(self, tmp_path):
        p = tmp_path / "a.jpg"
        _synthetic_jpeg(p, xmp=_xmp_date_packet(create_date="2024-05-03T09:30:00"))
        result = _open_and_extract(p)
        assert result["exif_date"] == datetime(2024, 5, 3, 9, 30, 0)
        assert result["exif_date_tag"] == "XMP:CreateDate"

    def test_exif_datetime_original_wins_over_xmp(self, tmp_path):
        """Precedence: EXIF:DateTimeOriginal beats XMP:DateTimeOriginal,
        matching _JSON_DATE_KEYS' order exactly."""
        p = tmp_path / "a.jpg"
        _synthetic_jpeg(
            p,
            exif_ifd={36867: "2024:08:01 12:00:00"},
            xmp=_xmp_date_packet(datetime_original="2020-01-01T00:00:00"),
        )
        result = _open_and_extract(p)
        assert result["exif_date"] == datetime(2024, 8, 1, 12, 0, 0)
        assert result["exif_date_tag"] == "EXIF:DateTimeOriginal"

    def test_xmp_datetime_original_wins_over_exif_createdate(self, tmp_path):
        """Precedence: XMP:DateTimeOriginal (rung 2) beats EXIF:CreateDate
        (rung 3) — the fallback chain checks ALL of DateTimeOriginal
        (EXIF then XMP) before falling through to CreateDate."""
        p = tmp_path / "a.jpg"
        _synthetic_jpeg(
            p,
            exif_ifd={36868: "2020:01:01 00:00:00"},
            xmp=_xmp_date_packet(datetime_original="2024-07-15T10:30:00"),
        )
        result = _open_and_extract(p)
        assert result["exif_date"] == datetime(2024, 7, 15, 10, 30, 0)
        assert result["exif_date_tag"] == "XMP:DateTimeOriginal"

    def test_exif_createdate_wins_over_xmp_createdate(self, tmp_path):
        p = tmp_path / "a.jpg"
        _synthetic_jpeg(
            p,
            exif_ifd={36868: "2024:05:03 09:30:00"},
            xmp=_xmp_date_packet(create_date="2020-01-01T00:00:00"),
        )
        result = _open_and_extract(p)
        assert result["exif_date"] == datetime(2024, 5, 3, 9, 30, 0)
        assert result["exif_date_tag"] == "EXIF:CreateDate"

    def test_xmp_date_with_subsecond_and_timezone_truncated(self, tmp_path):
        """Same [:19] truncation contract as EXIF dates — converting
        ISO-8601 to the EXIF colon format must not break subsecond/tz
        stripping (parse_exif_date does the truncation either way)."""
        p = tmp_path / "a.jpg"
        _synthetic_jpeg(
            p, xmp=_xmp_date_packet(datetime_original="2024-07-15T10:30:00.500+09:00")
        )
        result = _open_and_extract(p)
        assert result["exif_date"] == datetime(2024, 7, 15, 10, 30, 0)

    def test_plain_datetime_tag_306_is_not_in_the_chain(self, tmp_path):
        """Tag 306 (bare 'DateTime') is intentionally NOT checked — exiftool's
        own ``-DateTimeOriginal``/``-CreateDate`` query (what
        ``_read_extract_chunk`` sends) doesn't alias to it either, so
        including it here would break parity for this exact real-world
        edge case (qa/sandbox/exif-edge/datetime_tag_only.jpg)."""
        p = tmp_path / "a.jpg"
        _synthetic_jpeg(p, main_ifd={306: "2024:05:04 09:30:00"})
        result = _open_and_extract(p)
        assert result["exif_date"] is None

    def test_sentinel_and_malformed_values_handled_via_parse_exif_date(self, tmp_path):
        p = tmp_path / "a.jpg"
        _synthetic_jpeg(p, main_ifd={36867: "-"})
        result = _open_and_extract(p)
        assert result["exif_date"] is None


class TestSubsecPilBypassPath:
    """#820 on the JPEG side. Since #786 a JPEG never reaches exiftool
    (``_INMEMORY_EXIF_TYPES``), and JPEG is 56 % of the user's library — so
    without this the format that most needs sub-second ordering is the one
    format that would not have it."""

    def test_subsec_pil_reads_exif_ifd(self, tmp_path):
        """Where real cameras put them: the ExifIFD sub-block (0x8769).
        The leading zero is preserved end-to-end — "087" must not become
        "87" or 87, either of which reorders the burst by 10x."""
        p = tmp_path / "a.jpg"
        _synthetic_jpeg(p, exif_ifd={
            36867: "2024:06:27 21:34:03",
            0x9291: "087",
            0x9011: "+09:00",
        })
        result = _open_and_extract(p)
        assert result["subsec_time_original"] == "087"
        assert result["offset_time_original"] == "+09:00"
        # The date itself is unaffected: still whole seconds.
        assert result["exif_date"] == datetime(2024, 6, 27, 21, 34, 3)

    def test_subsec_pil_reads_main_ifd_fallback(self, tmp_path):
        """Some writers (incl. this repo's own qa/sandbox generators) put
        EXIF tags straight on IFD0; exiftool's ``-G`` reports both
        placements as ``EXIF:``, so the PIL port must check both or the two
        paths disagree on the same file."""
        p = tmp_path / "a.jpg"
        _synthetic_jpeg(p, main_ifd={0x9291: "512", 0x9011: "-05:00"})
        result = _open_and_extract(p)
        assert result["subsec_time_original"] == "512"
        assert result["offset_time_original"] == "-05:00"

    def test_subsec_pil_absent_tag_is_none(self, tmp_path):
        p = tmp_path / "a.jpg"
        _synthetic_jpeg(p, exif_ifd={36867: "2024:06:27 21:34:03"})
        result = _open_and_extract(p)
        assert result["subsec_time_original"] is None
        assert result["offset_time_original"] is None

    def test_subsec_pil_does_not_change_exif_tag_count(self, tmp_path):
        """Census parity with the exiftool path — see the exiftool-side
        twin of this test. Two JPEGs identical but for the sub-second tags
        must score identically."""
        plain = tmp_path / "plain.jpg"
        tagged = tmp_path / "tagged.jpg"
        _synthetic_jpeg(plain, exif_ifd={36867: "2024:06:27 21:34:03"})
        _synthetic_jpeg(tagged, exif_ifd={
            36867: "2024:06:27 21:34:03",
            0x9291: "087",
            0x9011: "+09:00",
        })
        assert (
            _open_and_extract(plain)["exif_tag_count"]
            == _open_and_extract(tagged)["exif_tag_count"]
        )


class TestExtractPilScoringSignalsGps:
    def test_gps_present_true_from_latitude(self, tmp_path):
        p = tmp_path / "a.jpg"
        _synthetic_jpeg(p, gps_ifd={1: "N", 2: (37.0, 46.0, 0.0)})
        assert _open_and_extract(p)["gps_present"] is True

    def test_gps_present_false_when_absent(self, tmp_path):
        p = tmp_path / "a.jpg"
        _synthetic_jpeg(p)
        assert _open_and_extract(p)["gps_present"] is False


class TestExtractPilScoringSignalsCensus:
    def test_all_14_image_census_tags_counted(self, tmp_path):
        """Mirrors _CENSUS_TAGS' 14 image-EXIF entries (excludes the 2 XMP
        ones, covered separately below, and the 9 QuickTime ones, N/A for
        JPEG)."""
        p = tmp_path / "a.jpg"
        _synthetic_jpeg(
            p,
            main_ifd={271: "Make", 272: "Model", 274: 1, 305: "Soft"},
            exif_ifd={
                36867: "2024:08:01 12:00:00", 34855: 200, 37386: (50, 1),
                33434: (1, 200), 33437: (28, 10), 37385: 0, 42036: "Lens",
                40961: 1, 41987: 0,
            },
            gps_ifd={2: (37.0, 46.0, 0.0)},
        )
        result = _open_and_extract(p)
        # 13 EXIF tags above + GPSLatitude = 14.
        assert result["exif_tag_count"] == 14

    def test_zero_when_no_census_tags_present(self, tmp_path):
        p = tmp_path / "a.jpg"
        _synthetic_jpeg(p)
        assert _open_and_extract(p)["exif_tag_count"] == 0

    def test_non_census_tag_not_counted(self, tmp_path):
        """EXIF:CreateDate (36868) is in the date chain but NOT a census
        tag — same non-double-credit rule as the exiftool path."""
        p = tmp_path / "a.jpg"
        _synthetic_jpeg(p, exif_ifd={36868: "2024:05:03 09:30:00"})
        assert _open_and_extract(p)["exif_tag_count"] == 0


class TestXmpHasLocalName:
    """xmpMM:DerivedFrom / xmp:Rating / dc:subject presence detection from
    the raw XMP packet. Real exiftool parity for the attribute form
    (Lightroom's compact shape) is verified in the layer-2 harness; these
    are the unit-level branch tests for the parser itself."""

    _ATTR_XMP = (
        b'<x:xmpmeta xmlns:x="adobe:ns:meta/">'
        b'<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
        b'<rdf:Description rdf:about=""'
        b' xmlns:xmpMM="http://ns.adobe.com/xap/1.0/mm/"'
        b' xmlns:xmp="http://ns.adobe.com/xap/1.0/"'
        b' xmlns:dc="http://purl.org/dc/elements/1.1/"'
        b' xmpMM:DerivedFrom="marker-original-id">'
        b'<xmp:Rating>4</xmp:Rating>'
        b'<dc:subject><rdf:Bag><rdf:li>vacation</rdf:li></rdf:Bag></dc:subject>'
        b'</rdf:Description></rdf:RDF></x:xmpmeta>'
    )

    _ELEMENT_XMP = (
        b'<x:xmpmeta xmlns:x="adobe:ns:meta/">'
        b'<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
        b'<rdf:Description rdf:about=""'
        b' xmlns:xmpMM="http://ns.adobe.com/xap/1.0/mm/"'
        b' xmlns:stRef="http://ns.adobe.com/xap/1.0/sType/ResourceRef#">'
        b'<xmpMM:DerivedFrom rdf:parseType="Resource">'
        b'<stRef:instanceID>marker-original-id</stRef:instanceID>'
        b'</xmpMM:DerivedFrom>'
        b'</rdf:Description></rdf:RDF></x:xmpmeta>'
    )

    def test_attribute_form_derived_from_detected(self):
        assert _xmp_has_local_name(self._ATTR_XMP, "DerivedFrom") is True

    def test_element_form_derived_from_detected(self):
        assert _xmp_has_local_name(self._ELEMENT_XMP, "DerivedFrom") is True

    def test_rating_element_detected(self):
        assert _xmp_has_local_name(self._ATTR_XMP, "Rating") is True

    def test_subject_element_detected(self):
        assert _xmp_has_local_name(self._ATTR_XMP, "subject") is True

    def test_absent_local_name_returns_false(self):
        assert _xmp_has_local_name(self._ATTR_XMP, "Nonexistent") is False

    def test_none_bytes_returns_false(self):
        assert _xmp_has_local_name(None, "DerivedFrom") is False

    def test_empty_bytes_returns_false(self):
        assert _xmp_has_local_name(b"", "DerivedFrom") is False

    def test_malformed_xml_falls_back_to_substring_search(self):
        """Non-well-formed XMP (truncated/corrupt) must not crash — falls
        back to a raw substring search rather than losing the signal."""
        malformed = b'<x:xmpmeta><rdf:RDF><rdf:Description xmpMM:DerivedFrom="x"'
        assert _xmp_has_local_name(malformed, "DerivedFrom") is True
        assert _xmp_has_local_name(malformed, "Rating") is False


class TestXmpTagValueAndDateString:
    """Value extraction (not just presence) — the pieces the date fallback
    chain leans on."""

    def test_tag_value_from_attribute(self):
        xmp = _xmp_date_packet(datetime_original="2024-07-15T10:30:00")
        assert _xmp_tag_value(xmp, "DateTimeOriginal") == "2024-07-15T10:30:00"

    def test_tag_value_from_element_text(self):
        xmp = (
            b'<x:xmpmeta xmlns:x="adobe:ns:meta/">'
            b'<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
            b'<rdf:Description xmlns:xmp="http://ns.adobe.com/xap/1.0/">'
            b'<xmp:CreateDate>2024-05-03T09:30:00</xmp:CreateDate>'
            b'</rdf:Description></rdf:RDF></x:xmpmeta>'
        )
        assert _xmp_tag_value(xmp, "CreateDate") == "2024-05-03T09:30:00"

    def test_tag_value_none_when_absent(self):
        xmp = _xmp_date_packet(datetime_original="2024-07-15T10:30:00")
        assert _xmp_tag_value(xmp, "CreateDate") is None

    def test_tag_value_none_when_no_xmp(self):
        assert _xmp_tag_value(None, "DateTimeOriginal") is None

    def test_tag_value_none_on_malformed_xml(self):
        """Unlike _xmp_has_local_name, value extraction has no substring
        fallback — a malformed packet just means 'no XMP date'."""
        malformed = b'<x:xmpmeta><rdf:RDF><rdf:Description exif:DateTimeOriginal="2024-07-15T10:30:00"'
        assert _xmp_tag_value(malformed, "DateTimeOriginal") is None

    @pytest.mark.parametrize("encoding", ["utf-7", "no-such-encoding"])
    def test_a_packet_in_an_odd_encoding_is_no_date_not_an_error(self, encoding):
        """The XML parser raises ValueError / LookupError for these, not
        ParseError. It escaped into the hash pass, which then dropped a
        readable photo from the scan (#1076)."""
        packet = (
            f'<?xml version="1.0" encoding="{encoding}"?><a DateTimeOriginal="2024"/>'
        ).encode()
        assert _xmp_tag_value(packet, "DateTimeOriginal") is None
        assert _xmp_has_local_name(packet, "DateTimeOriginal") is True

    def test_date_string_converts_iso_to_exif_colon_format(self):
        xmp = _xmp_date_packet(datetime_original="2024-07-15T10:30:00")
        assert _xmp_date_string(xmp, "DateTimeOriginal") == "2024:07:15 10:30:00"

    def test_date_string_none_when_tag_absent(self):
        xmp = _xmp_date_packet(datetime_original="2024-07-15T10:30:00")
        assert _xmp_date_string(xmp, "CreateDate") is None

    def test_date_string_none_when_no_xmp(self):
        assert _xmp_date_string(None, "DateTimeOriginal") is None


class TestExtractPilScoringSignalsXmpIntegration:
    """End-to-end through a real saved-and-reopened JPEG (not just the raw
    XMP-bytes unit tests above) — confirms PIL's JPEG plugin round-trips
    the ``xmp=`` save kwarg into ``img.info["xmp"]`` the way the hasher
    relies on."""

    def test_xmp_derived_true_when_present_on_real_file(self, tmp_path):
        p = tmp_path / "a.jpg"
        _synthetic_jpeg(p, xmp=TestXmpHasLocalName._ATTR_XMP)
        result = _open_and_extract(p)
        assert result["xmp_derived"] is True
        # Rating + Subject present -> +2 census; no EXIF/GPS tags -> total 2.
        assert result["exif_tag_count"] == 2

    def test_xmp_derived_false_when_no_xmp_packet(self, tmp_path):
        p = tmp_path / "a.jpg"
        _synthetic_jpeg(p)
        assert _open_and_extract(p)["xmp_derived"] is False


class TestInMemoryJpegWiring:
    """Wiring test (layer 1, no exiftool): a JPEG FileRecord run through
    ``run_hash_for_record`` must populate ``HashResult.inmemory_signals``,
    and ``to_media_extract()`` must layer those onto the returned
    MediaExtract (exif_date/exif_date_tag/exif_tag_count/gps_present/
    xmp_derived) and mark ``"pil_exif_inmemory"`` in extracted_by."""

    def test_jpeg_record_gets_inmemory_signals(self, tmp_path):
        from scanner.hasher import run_hash_for_record
        from scanner.walker import FileRecord

        p = tmp_path / "a.jpg"
        _synthetic_jpeg(
            p,
            exif_ifd={36867: "2024:08:01 12:00:00"},
            gps_ifd={2: (37.0, 46.0, 0.0)},
        )
        rec = FileRecord(path=p, source_label="src", file_type="jpeg")
        idx, outcome = run_hash_for_record(0, rec)

        assert outcome.inmemory_signals is not None
        assert outcome.inmemory_signals["exif_date"] == datetime(2024, 8, 1, 12, 0, 0)
        assert outcome.inmemory_signals["gps_present"] is True

        me = outcome.to_media_extract()
        assert me.exif_date == datetime(2024, 8, 1, 12, 0, 0)
        assert me.exif_date_tag == "EXIF:DateTimeOriginal"
        assert me.gps_present is True
        assert "pil_exif_inmemory" in me.extracted_by

    def test_raw_record_has_no_inmemory_signals(self):
        """Only formats in hasher._INMEMORY_EXIF_TYPES get the in-memory
        pass; RAW stays on exiftool."""
        from scanner.dedup import HashResult
        from scanner.walker import FileRecord

        rec = FileRecord(path=Path("/x/photo.nef"), source_label="src", file_type="raw")
        hr = HashResult(record=rec, sha256="abc", phash=None, exif_date=None)
        assert hr.inmemory_signals is None
        me = hr.to_media_extract()
        assert "pil_exif_inmemory" not in me.extracted_by
        assert me.exif_tag_count is None


# ── #793 acceptance — a REAL malformed-EXIF JPEG ───────────────────────────
#
# PR #811 guarded ``img.getexif()`` inside ``extract_pil_scoring_signals``
# (scanner/exif.py:645-655). The test that shipped with it drives a MagicMock
# whose ``getexif`` raises (``TestExtractPilScoringSignalsRobustness`` above);
# #793's acceptance asks for a REAL malformed-EXIF JPEG, proven to still be
# hashed rather than silently dropped from the manifest. That is what the
# fixture and tests below supply.


def _malformed_exif_jpeg(path) -> None:
    """Write a REAL JPEG that decodes fine but whose EXIF cannot be parsed.

    Both halves of the recipe are load-bearing (verified against Pillow
    12.2 — see the assertions in ``test_fixture_getexif_really_raises``,
    which fail loudly if a Pillow upgrade makes the file benign):

    * Build a normal EXIF payload, then zero the two-byte TIFF byte-order
      mark that follows the ``Exif\\0\\0`` prefix. The APP1 segment is still
      recognised as EXIF (the prefix survives), but ``ImageFileDirectory_v2``
      rejects the header — ``SyntaxError: not a TIFF file``. Nothing else is
      touched, so the entropy-coded scan data still decodes: the "malformed
      base IFD on an otherwise-decodable image" shape #793 describes.

    * ``dpi=(72, 72)`` is REQUIRED, not cosmetic. Without a JFIF DPI,
      ``JpegImageFile._open`` calls ``_read_dpi_from_exif`` → ``getexif()``
      at OPEN time and swallows the ``SyntaxError`` itself
      (``PIL/JpegImagePlugin.py`` 402 → 507); ``Exif.load`` assigns
      ``_loaded_exif`` *before* parsing, so the failed parse is cached and
      every later ``getexif()`` quietly returns ``{}``. With a JFIF DPI
      present that pre-warm returns early, and the first ``getexif()`` a
      caller makes is the one that raises.
    """
    from PIL import Image
    import numpy as np

    arr = np.zeros((32, 32, 3), dtype=np.uint8)
    arr[:16] = 200          # two bands so the image has real pHash entropy
    arr[:, :8] = 90
    img = Image.fromarray(arr)
    exif = img.getexif()
    exif.get_ifd(0x8769)[36867] = "2024:08:01 12:00:00"
    payload = bytearray(exif.tobytes())
    assert payload[:6] == b"Exif\x00\x00", (
        f"unexpected EXIF payload prefix {payload[:6]!r} — corruption offset "
        "below assumes the Exif\\0\\0 header"
    )
    payload[6:8] = b"\x00\x00"          # destroy the TIFF byte-order mark
    img.save(str(path), "JPEG", quality=90, exif=bytes(payload), dpi=(72, 72))


class TestMalformedExifJpegIsNotDropped:
    """#793 — a JPEG with a malformed base EXIF IFD must survive the scan.

    User-visible failure being pinned: a perfectly viewable photo whose EXIF
    block happens to be damaged (a truncated card write, a buggy editor)
    vanishes from the manifest entirely — the user sees a folder of 500
    photos scan to 499 rows with no way to tell which one went missing.
    """

    def test_fixture_getexif_really_raises(self, tmp_path):
        """Precondition for the two tests below: the fixture is genuinely
        malformed on THIS Pillow. Asserted here rather than assumed, so a
        Pillow upgrade that starts swallowing the error turns this into a
        red test instead of silently making the guard tests vacuous."""
        from PIL import Image

        p = tmp_path / "malformed.jpg"
        _malformed_exif_jpeg(p)

        with Image.open(p) as img:
            img.load()
            assert img.size == (32, 32), "the fixture's pixels must still decode"

        with Image.open(p) as img:
            with pytest.raises(SyntaxError, match="not a TIFF file"):
                img.getexif()

    def test_extract_pil_scoring_signals_degrades_on_real_malformed_exif(
        self, tmp_path
    ):
        """``extract_pil_scoring_signals`` must return empty-EXIF signals
        rather than propagating — the unguarded call (pre-#811) raises
        ``SyntaxError`` here, which ``compute_from_bytes``' broad except
        turns into a ``HashFailure`` and drops the file (#793)."""
        from PIL import Image

        p = tmp_path / "malformed.jpg"
        _malformed_exif_jpeg(p)

        with Image.open(p) as img:
            signals = extract_pil_scoring_signals(img)   # must NOT raise

        assert signals["exif_date"] is None
        assert signals["exif_date_tag"] is None
        assert signals["exif_tag_count"] == 0
        assert signals["gps_present"] is False
        assert signals["xmp_derived"] is False

    def test_malformed_exif_jpeg_still_hashes_via_compute_from_bytes(
        self, tmp_path
    ):
        """The real COMPUTE entry the scan pipeline uses must return a
        ``HashResult`` with a pHash — not a ``HashFailure``, which is what
        routes a file into the ``skipped`` log and out of the manifest.

        Scope, stated honestly: this pins the user-visible OUTCOME, and it
        passes even with the #811 guard removed — because ``hasher.
        _raw_exif_date`` runs first on the same ``Image`` object and its own
        ``except Exception`` leaves PIL's failed parse cached (``Exif.load``
        assigns ``_loaded_exif`` before parsing). That is precisely the
        "crash-safe today only because" mechanism #793 describes, and it is
        one reorder away from being untrue. The guard's own non-vacuous test
        is ``test_extract_pil_scoring_signals_degrades_on_real_malformed_exif``
        above, which fails with ``SyntaxError`` when the guard is removed.
        """
        from scanner.dedup import HashResult
        from scanner.hasher import compute_from_bytes
        from scanner.walker import FileRecord

        p = tmp_path / "malformed.jpg"
        _malformed_exif_jpeg(p)
        rec = FileRecord(path=p, source_label="src", file_type="jpeg")

        _idx, outcome = compute_from_bytes(0, rec, p.read_bytes())

        assert isinstance(outcome, HashResult), (
            f"malformed EXIF must not turn a decodable JPEG into a "
            f"HashFailure; got {outcome!r}"
        )
        assert outcome.phash, "a decodable JPEG must still yield a pHash"
        assert outcome.inmemory_signals is not None, (
            "JPEG is in _INMEMORY_EXIF_TYPES — the in-memory signal pass must "
            "still have run (degraded), not been skipped"
        )
        assert outcome.inmemory_signals["exif_date"] is None
