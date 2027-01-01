"""The trial page: type a clue, look, pick the photos of the right kind. Only on this computer."""
from __future__ import annotations

from collections.abc import Sequence
from contextlib import closing
import io
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import threading
import time
from typing import Literal

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app.web.security import OriginHostGuard
from scanner.media import is_video
from scripts.library_trial.meanings import Meanings
from scripts.library_trial.places import Places
from scripts.library_trial.search import Answer, Clue, Library, one_sentence
from scripts.library_trial.traces import original_at
from scripts.library_trial.when import split_time

# Photos sent at once. The page asks for the next ones as the user comes near the end, down to the last.
_SHOWN = 120
# How many of the first ones a user looks at before picking. For the notes, to see whether the next ones get better.
_LOOKED_AT = 24
# How many photos from around the time of the picked ones stand in a row of their own.
_AROUND = 12
# The longest side of an original on the page.
_LARGE = 2560


class Said(BaseModel):
    photo: int
    kind: Literal["right", "not"]
    # Those that look nearly the same, which the page showed as one.
    alike: list[int] = []


class Asked(BaseModel):
    text: str = Field("", max_length=300)
    hints: list[str] = Field([], max_length=12)
    answers: list[Said] = Field([], max_length=1000)
    colour: str = Field("", max_length=10)
    start: int = Field(0, ge=0)
    # What the user decided about a place: only from there, or not only.
    places: dict[str, bool] = Field({}, max_length=20)
    # Only photos of these days, such as 20120503: those of the picked photos.
    days: list[int] = Field([], max_length=1000)
    # What the user said a word means, in the English of the list.
    meanings: dict[str, list[str]] = Field({}, max_length=20)
    # Photos that were picked and that the user took out again.
    out: list[int] = Field([], max_length=1000)
    # The first words do not count any more. They still say which topic this is.
    without: bool = False
    # The user is not sure of the time: photos from shortly before and after it are wanted too.
    loose: bool = False
    # Only pictures in which the words are written.
    written: bool = False
    # Which card of a self-test this is. See selftest.py.
    card: int = 0


class Verdict(BaseModel):
    text: str = Field(max_length=300)
    found: bool
    steps: int
    card: int = 0


def build(folder: Path, db: sqlite3.Connection, library: Library, model, cards: Sequence[dict] = ()) -> FastAPI:
    """``folder`` takes the notes. ``cards`` are the clues of a self-test, which the page then shows one after the other."""
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(OriginHostGuard)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "testserver"])
    one_at_a_time = threading.Lock()
    dictionary = Meanings()

    @app.get("/")
    def page() -> FileResponse:
        return FileResponse(Path(__file__).with_name("page.html"), headers={"Cache-Control": "no-store"})

    @app.get("/api/about")
    def about() -> dict:
        return {"photos": len(library.ids), "traces": library.traces, "cards": list(cards)}

    @app.post("/api/search")
    def search(asked: Asked) -> dict:
        start, timed = time.perf_counter(), False
        times, about, names, newest, places = [], [], [], False, []
        for text in (*(() if asked.without else (asked.text,)), *asked.hints):
            words, when = split_time(text)
            timed |= bool(when.times)
            (about if asked.loose else times).extend(when.times)
            about += when.about
            newest |= when.newest
            if library.places is not None:
                words, here = library.places.named(words, lambda place: library.taken_in(place)[0].any(), asked.places)
                places += here
            names += [words] if words else []
        offered = {word: meanings for name in names for word, meanings in dictionary.within(name).items()}
        meant = {word: chosen for word, meanings in offered.items()
                 if (chosen := [meaning for meaning in meanings if meaning.english in asked.meanings.get(word, ())])}
        if asked.days:
            times.append([(day, day) for day in asked.days])
        with one_at_a_time:
            # All that was typed, as one sentence, and by half what its words can mean: the model reads English better.
            sentences, weights = one_sentence(names, bool(meant))
            clue = Clue([model.sentence(sentence) for sentence in sentences], names, times, newest,
                        [Answer(said.photo, said.kind) for said in asked.answers], asked.colour,
                        [(place, model.sentence(place.name)) for place in places],
                        weights=weights, about=about,
                        meant=[[(meaning, model.sentence(meaning.english)) for meaning in chosen] for chosen in meant.values()],
                        can_mean=[[model.sentence(meaning.english) for meaning in meanings]
                                  for word, meanings in offered.items() if word not in meant])
            ranked = library.rank(clue)
            written = set().union(*map(library.showing, names))
            if asked.written:
                ranked = [photo for photo in ranked if photo in written]
            done = {photo for said in asked.answers for photo in (said.photo, *said.alike)}
            unwanted = [said.photo for said in asked.answers if said.kind == "not"]
            wanted = [photo for said in asked.answers if said.kind == "right" for photo in (said.photo, *said.alike)]
            minutes = library.around(wanted, done.union(asked.out))
            around, _ = library.moments(list(minutes), _AROUND, done, unwanted)
            # What stands in that row does not come a second time below it.
            done.update(photo for group in around for photo in group)
            groups, then = library.moments(ranked, _SHOWN, done, unwanted, asked.start, set(asked.out))
            kinds = {photo: library.kind(photo) for group in (*around, *groups) for photo in group}
            named = [int(library.named(name).sum()) for name in names]
            lettered = sorted(written.intersection(kinds))
            days = sorted({library.day(said.photo) for said in asked.answers if said.kind == "right"} - {0})
            bound = [place for place in places if place.strict]
            lost = sorted(library.unknown_place(bound).intersection(kinds)) if bound else []
            told = [{"name": place.name, "strict": place.strict, "inside": int(library.taken_in(place)[0].sum())}
                    for place in places]
            took = (time.perf_counter() - start) * 1000
            if asked.text.strip() and not asked.start:
                _note(folder / "answers.jsonl", asked.model_dump() | {
                    "looked_at": [group[0] for group in groups[:_LOOKED_AT]], "around": [group[0] for group in around]})
        return {"days": days, "on_days": library.taken_on(days), "taken": {photo: library.day(photo) for photo in kinds},
                "groups": groups, "around": around, "minutes": {group[0]: minutes[group[0]] for group in around}, "lost": lost, "lettered": lettered, "written": len(written), "kinds": kinds, "next": then, "places": told, "meanings": offered,
                "newest": newest, "timed": timed, "ms": round(took), "left": len(ranked),
                "named": [[name, count] for name, count in zip(names, named) if count],
                "undated": library.undated() if times or newest else 0}

    @app.get("/api/topics")
    def topics() -> list[dict]:
        """What was looked for before, the latest first: all that was ended, found or not, and all with photos picked or refused."""
        with one_at_a_time:
            noted = _noted(folder / "answers.jsonl")
            ended = {said["text"].strip(): said["found"] for said in _noted(folder / "verdicts.jsonl")}
        last: dict[str, dict] = {}
        for one in noted:
            answers = [said for said in one.get("answers", ()) if said["kind"] in ("right", "not") and library.has(said["photo"])]
            text, wanted = one["text"].strip(), any(said["kind"] == "right" for said in answers)
            # The same words typed afresh do not wipe out what was picked for them before.
            if wanted or (answers or text in ended) and not any(said["kind"] == "right" for said in last.get(text, {}).get("answers", ())):
                last.pop(text, None)
                last[text] = {key: one[key] for key in ("text", "hints", "places", "colour", "days", "meanings", "out", "without", "loose", "written") if key in one} | {
                    "answers": answers, "found": ended.get(text)}
        return list(last.values())[::-1]

    @app.post("/api/verdict")
    def verdict(said: Verdict) -> dict:
        with one_at_a_time:
            _note(folder / "verdicts.jsonl", said.model_dump())
        return {}

    @app.get("/api/photo/{photo}")
    def facts(photo: int) -> dict:
        with one_at_a_time:
            row = db.execute("SELECT path, taken FROM photo WHERE id = ?", (photo,)).fetchone()
            moments = db.execute("SELECT COUNT(*) FROM picture WHERE photo = ?", (photo,)).fetchone()[0]
        if row is None:
            raise HTTPException(404)
        return {"path": row[0], "taken": row[1], "moments": moments, "video": is_video(row[0])}

    def path_of(photo: int) -> str:
        with one_at_a_time:
            row = db.execute("SELECT path FROM photo WHERE id = ?", (photo,)).fetchone()
        if row is None:
            raise HTTPException(404)
        return row[0]

    @app.get("/original/{photo}")
    def original(photo: int) -> Response:
        """The photo itself, made smaller for a screen. Not for a video, and not while the drive is away."""
        path = path_of(photo)
        image = "video" if is_video(path) else original_at(path, _LARGE)
        if isinstance(image, str):
            raise HTTPException(404, image)
        out = io.BytesIO()
        image.save(out, "JPEG", quality=90)
        return Response(out.getvalue(), media_type="image/jpeg", headers={"Cache-Control": "private, max-age=3600"})

    @app.post("/api/reveal/{photo}")
    def reveal(photo: int) -> dict:
        """Show the file in the Explorer of Windows."""
        path = path_of(photo)
        if not Path(path).is_file():
            raise HTTPException(404, "missing")
        if sys.platform != "win32":
            raise HTTPException(501)
        subprocess.Popen(["explorer", "/select,", os.path.normpath(path)])  # pylint: disable=consider-using-with
        return {}

    @app.get("/picture/{photo}/{at}")
    def picture(photo: int, at: int) -> Response:
        with one_at_a_time:
            row = db.execute("SELECT jpeg FROM picture WHERE photo = ? AND at >= ? ORDER BY at", (photo, at)).fetchone()
        if row is None:
            raise HTTPException(404)
        return Response(row[0], media_type="image/jpeg", headers={"Cache-Control": "private, max-age=3600"})

    return app


def _note(path: Path, said: dict) -> None:
    with path.open("a", encoding="utf-8") as out:
        out.write(json.dumps(said, ensure_ascii=False) + "\n")


def judge(folder: Path, library: Library, model) -> None:
    """Print how often the user found it, and whether the photos got better with every round.

    Numbers only: no sentence, no name.
    """
    said = {one["text"].strip(): one for one in _noted(folder / "verdicts.jsonl")}
    steps = sorted(one["steps"] for one in said.values() if one["found"])
    print(f"the user said: found {len(steps)} of {len(said)} clues"
          + (f", steps to narrow it: middle {steps[len(steps) // 2]}, most {steps[-1]}" if steps else ""))
    asked: dict[str, list[dict]] = {}
    for one in _noted(folder / "answers.jsonl"):
        asked.setdefault(one["text"].strip(), []).append(one)
    # In the order in which they were picked, without those that the user took out in the end.
    picked = {text: [photo for photo in dict.fromkeys(answer["photo"] for one in all_of for answer in one.get("answers", ())
                                                      if answer["kind"] == "right") if photo not in all_of[-1].get("out", ())]
              for text, all_of in asked.items()}
    print(f"clues typed {len(asked)}, with at least one right photo {sum(map(bool, picked.values()))}")
    told = [any(any(one.get("meanings", {}).values()) for one in all_of) for all_of in asked.values()]
    print(f"clues for which a meaning was chosen {sum(told)}")
    _rounds(asked)
    _topics({text: [photo for photo in photos if library.has(photo)] for text, photos in picked.items()}, asked, said, library)
    _replay({text: photos for text, photos in picked.items() if photos}, library, model)


def _rounds(asked: dict[str, list[dict]]) -> None:
    """The share of the first photos that the user picked, round by round. It should rise."""
    rounds: dict[int, list[float]] = {}
    for all_of in asked.values():
        at = 0
        for now, then in zip(all_of, all_of[1:]):
            before = {answer["photo"] for answer in now.get("answers", ())}
            new = {answer["photo"] for answer in then.get("answers", ()) if answer["kind"] == "right"} - before
            if now.get("looked_at") and new:
                rounds.setdefault(at, []).append(len(new.intersection(now["looked_at"])) / len(now["looked_at"]))
                at += 1
    for at, shares in sorted(rounds.items()):
        print(f"round {at + 1}: picked {sum(shares) / len(shares):.0%} of the first {_LOOKED_AT} photos, {len(shares)} clues")


def _topics(picked: dict[str, list[int]], asked: dict[str, list[dict]], ended: dict[str, dict], library: Library) -> None:
    """One line for each topic with picked photos, by number. Then whether photos of one topic were taken on the same days."""
    later = together = chance = beside = 0
    for number, (text, photos) in enumerate(picked.items(), 1):
        if not photos:
            continue
        days = {library.day(photo) for photo in photos} - {0}
        end = {True: "found", False: "not found"}[ended[text]["found"]] if text in ended else "left open"
        print(f"topic {number}: searches {len(asked[text])}, words added {max(len(one.get('hints', ())) for one in asked[text])}, picked "
              f"{len(photos)} on {len(days)} days with {library.taken_on(days):,} photos, {end}")
        for at, photo in enumerate(photos[1:], 1):
            before = {library.day(one) for one in photos[:at]} - {0}
            if library.day(photo) and before:
                row, _ = library.moments(list(library.around(photos[:at], photos[:at])), _AROUND)
                beside += any(photo in group for group in row)
                later, together = later + 1, together + (library.day(photo) in before)
                chance += library.taken_on(before) / len(library.ids)
    if later:
        print(f"of {later} later picks {together / later:.0%} were taken on a day of an earlier one; by chance {chance / later:.1%}")
        print(f"of these {beside / later:.0%} stand, or would have stood, in the row of photos from around the same time")


def _replay(picked: dict[str, list[int]], library: Library, model) -> None:
    """Hide the later half of the picked photos and see how far in front they come, without and with the earlier half."""
    known = set(library.ids.tolist())
    for title, use in (("the words alone", False), ("the words and the earlier picks", True)):
        places = []
        for text, photos in picked.items():
            photos = [photo for photo in photos if photo in known]
            words, half = split_time(text)[0] or text, len(photos) // 2
            if not half:
                continue
            clue = Clue([model.sentence(words)], [words], answers=[Answer(photo, "right") for photo in photos[:half]] if use else ())
            place = {photo: at for at, photo in enumerate(library.rank(clue))}
            places += [place[photo] - sum(place[one] < place[photo] for one in photos[:half]) for photo in photos[half:]]
        if places:
            places.sort()
            print(f"{title}: of {len(places)} photos picked later, {sum(at < _LOOKED_AT for at in places) / len(places):.0%} come in the"
                  f" first {_LOOKED_AT}, {sum(at < _SHOWN for at in places) / len(places):.0%} in the first {_SHOWN}; middle place {places[len(places) // 2] + 1:,}")


def _noted(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.is_file() else []


def load(folder: Path, width: int) -> Library:
    with closing(sqlite3.connect(folder / "trial.sqlite")) as db:
        return Library(db, width, Places())
