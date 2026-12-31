"""A trial of searching the library by its content. See docs/library/trial.md.

    python -m scripts.library_trial model [--full]    download the model, --full for better Chinese
    python -m scripts.library_trial read LIST|FOLDER  read photos, can be stopped and goes on
    python -m scripts.library_trial parts             look at parts of the photos too: hours, brings little
    python -m scripts.library_trial letters           read the letters in the small pictures
    python -m scripts.library_trial letters --originals  and in the originals, needs the drive
    python -m scripts.library_trial page              open the page on this computer
    python -m scripts.library_trial judge             print how well it did, numbers only
    python -m scripts.library_trial places [LIST]     read where photos were taken, from the heads of the files
    python -m scripts.library_trial draw              random photos for a self-test, with empty cards
    python -m scripts.library_trial cards DRAW        a page to write the cards: picture by picture
    python -m scripts.library_trial write DRAW        a small model on this computer writes the cards, can be stopped and goes on
    python -m scripts.library_trial test DRAW         the page with the cards of a draw and notes of its own
    python -m scripts.library_trial score DRAW PAGE.. how far in front the photos come on each running page
    python -m scripts.library_trial sheets DRAW PAGE..  the first photos for each subject, page by page, unnamed
    python -m scripts.library_trial count [LIST]      print what was read, by kind of file
"""
from __future__ import annotations

import argparse
from contextlib import closing
import os
from pathlib import Path
import sys
import webbrowser

from infrastructure.app_data import app_data_root
from scripts.library_trial import model as models
from scripts.library_trial import letters, page, selftest, traces, write

_PORT = 8766


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("what", choices=("model", "read", "parts", "page", "judge", "count", "places", "letters", "draw", "cards", "write", "test", "score", "sheets"))
    parser.add_argument("source", nargs="?", type=Path)
    parser.add_argument("pages", nargs="*", help="with score and sheets: such as http://127.0.0.1:8766, the version before first")
    parser.add_argument("--count", type=int, default=selftest.COUNT, help="with draw: how many photos")
    parser.add_argument("--seed", type=int, help="with draw: the same number draws the same photos")
    parser.add_argument("--port", type=int, help=f"of the page, {_PORT} or {_PORT + 1} for a test")
    parser.add_argument("--folder", type=Path, default=app_data_root() / "library-trial")
    parser.add_argument("--full", action="store_true", help="with model: also the large text half, 1.1 GB")
    parser.add_argument("--originals", action="store_true", help="with letters: also in the originals")
    parser.add_argument("--writer", type=Path, help="with write: the folder with the model and the unpacked llama.cpp")
    asked = parser.parse_args()
    if asked.what in ("read", "parts", "letters", "places", "write"):
        _give_way()
    folder = asked.folder.resolve()
    model = models.Model(folder / "model")
    if asked.what == "model":
        models.fetch(folder / "model", asked.full)
        print("The model is there.")
        return 0
    with closing(traces.open_store(folder, models.NAME)) as db:
        if asked.what == "read":
            return _read(db, model, asked.source)
        if asked.what == "parts":
            try:
                traces.read_parts(db, model)
            except KeyboardInterrupt:
                print("Stopped. The same command goes on from here.")
            return 0
        if asked.what == "letters":
            return _letters(db, folder / "model", asked.originals)
        if asked.what == "places":
            try:
                traces.read_spots(db, asked.source)
            except traces.DriveGone:
                print("The photos cannot be reached. Try again when the drive is back.")
                return 1
            for name, fact in page.load(folder, models.WIDTH).spots().items():
                print(f"{name}: {fact:,}" if isinstance(fact, int) else f"{name}: {fact:.0%}")
            return 0
        if asked.what == "count":
            print("\n".join(traces.counts(db, asked.source)))
            for kind, (count, twins) in page.load(folder, models.WIDTH).folded().items():
                print(f"{kind}: on the page {count:,}, looks the same as a file of another kind {twins:,}")
            return 0
        if asked.what == "draw":
            print(selftest.draw(folder, db, asked.count, asked.seed))
            return 0
        if asked.what in ("cards", "write", "test", "score", "sheets") and not (asked.source and (asked.source / "cards.json").is_file()):
            print("There is no such draw.")
            return 1
        if asked.what in ("score", "sheets"):
            if not asked.pages:
                parser.error("say which pages to ask")
            getattr(selftest, asked.what)(db, asked.source, asked.pages)
            return 0
        if asked.what == "cards":
            _serve(selftest.form(asked.source), asked.port or _PORT + 2, True)
            return 0
        if asked.what == "write":
            return _write(db, asked.source, asked.writer or folder / "writer")
        library = page.load(folder, models.WIDTH)
        print(f"{len(library.ids):,} photos and videos, {library.traces:,} traces")
        if asked.what == "judge":
            page.judge(folder, library, model)
            return 0
        model.sentence("a photo")  # the first sentence loads the model
        test = asked.what == "test"
        site = page.build(asked.source, db, library, model, selftest.clues(asked.source)) if test else page.build(folder, db, library, model)
        _serve(site, asked.port or (_PORT + 1 if test else _PORT), not test)
    return 0


def _serve(site, port: int, show: bool) -> None:
    import uvicorn  # pylint: disable=import-outside-toplevel

    if show:
        webbrowser.open(f"http://127.0.0.1:{port}/")
    print(f"http://127.0.0.1:{port}/  Stop with Ctrl+C.")
    uvicorn.run(site, host="127.0.0.1", port=port, log_level="warning")


def _give_way() -> None:
    """Hours of work wait for whatever else the computer is used for."""
    if sys.platform == "win32":
        import ctypes  # pylint: disable=import-outside-toplevel

        kernel = ctypes.WinDLL("kernel32")
        kernel.GetCurrentProcess.restype = ctypes.c_void_p
        kernel.SetPriorityClass(ctypes.c_void_p(kernel.GetCurrentProcess()), 0x4000)  # below normal
    else:
        os.nice(10)


def _write(db, into: Path, folder: Path) -> int:
    try:
        write.write(db, into, write.writer(folder))
    except write.NotThere as missing:
        print(f"{missing} is not there, or is not the file that was tested.")
        return 1
    except KeyboardInterrupt:
        print("Stopped. The same command goes on from here.")
    return 0


def _letters(db, folder: Path, originals: bool) -> int:
    letters.fetch(folder)
    reader = letters.Letters(folder)
    try:
        traces.read_letters(db, reader)
        if originals:
            traces.read_originals(db, reader, letters.LONG_SIDE)
    except KeyboardInterrupt:
        print("Stopped. The same command goes on from here.")
        return 0
    except traces.DriveGone:
        print("The photos cannot be reached. Try again when the drive is back.")
        return 1
    seen, some = db.execute("SELECT COUNT(*), COALESCE(SUM(text <> ''), 0) FROM written").fetchone()
    print(f"looked at {seen:,}, with letters {some:,}")
    if originals:
        done, length = db.execute("SELECT SUM(original), SUM(LENGTH(text)) FROM written").fetchone()
        print(f"originals read {done:,}, letters in all {length:,}")
        return 0
    print("letters read in the same photos: " + ", ".join(
        f"{name} {count:,}" for name, count in traces.letters_by_size(db, reader).items()))
    return 0


def _read(db, model, source: Path | None) -> int:
    if source is not None:
        if not source.exists():
            print("There is no such list or folder.")
            return 1
        traces.add(db, traces.files_of(source))
    try:
        traces.read_wholes(db, model)
    except KeyboardInterrupt:
        print("Stopped. The same command without a list goes on from here.")
    except traces.DriveGone:
        print("The photos cannot be reached. Try again when the drive is back.")
        return 1
    for state, count in db.execute("SELECT state, COUNT(*) FROM photo GROUP BY state ORDER BY state"):
        print(f"{state}: {count:,}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
