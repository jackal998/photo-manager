"""The trial page: type a clue, look, say "like this" or "not this". Only on this computer."""
from __future__ import annotations

from contextlib import closing
import json
from pathlib import Path
import sqlite3
import threading
import time

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app.web.security import OriginHostGuard
from scripts.library_trial.search import Clue, Library, split_time

_SHOWN = 60


class Asked(BaseModel):
    text: str = Field("", max_length=300)
    hints: list[str] = Field([], max_length=12)
    like: list[int] = Field([], max_length=200)
    unlike: list[int] = Field([], max_length=200)
    directions: list[list[int]] = Field([], max_length=12)
    colour: str = Field("", max_length=10)


class Verdict(BaseModel):
    text: str = Field(max_length=300)
    found: bool
    steps: int


def build(folder: Path, db: sqlite3.Connection, library: Library, model) -> FastAPI:
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(OriginHostGuard)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "testserver"])
    one_at_a_time = threading.Lock()

    @app.get("/")
    def page() -> FileResponse:
        return FileResponse(Path(__file__).with_name("page.html"), headers={"Cache-Control": "no-store"})

    @app.get("/api/about")
    def about() -> dict:
        return {"photos": len(library.ids), "traces": library.traces}

    @app.post("/api/search")
    def search(asked: Asked) -> dict:
        start = time.perf_counter()
        times, names = [], []
        for text in (asked.text, *asked.hints):
            words, found = split_time(text)
            times += found
            names += [words] if words else []
        with one_at_a_time:
            clue = Clue([model.sentence(name) for name in names], names, times,
                        asked.like, asked.unlike, asked.directions, asked.colour)
            ranked = library.rank(clue)
            groups = library.moments(ranked, _SHOWN, asked.like + asked.unlike)
            directions = library.directions(ranked, len(asked.directions) + bool(asked.like))
            named = [int(library.named(name).sum()) for name in names]
            took = (time.perf_counter() - start) * 1000
            if asked.text.strip():
                _note(folder / "answers.jsonl", asked)
        kinds = {photo: library.kind(photo) for group in groups for photo in group}
        return {"groups": groups, "kinds": kinds, "directions": directions, "ms": round(took), "left": len(ranked),
                "named": [[name, count] for name, count in zip(names, named) if count],
                "undated": library.undated() if times else 0}

    @app.post("/api/verdict")
    def verdict(said: Verdict) -> dict:
        with one_at_a_time:
            _note(folder / "verdicts.jsonl", said)
        return {}

    @app.get("/api/photo/{photo}")
    def facts(photo: int) -> dict:
        with one_at_a_time:
            row = db.execute("SELECT path, taken FROM photo WHERE id = ?", (photo,)).fetchone()
            moments = db.execute("SELECT COUNT(*) FROM picture WHERE photo = ?", (photo,)).fetchone()[0]
        if row is None:
            raise HTTPException(404)
        return {"path": row[0], "taken": row[1], "moments": moments}

    @app.get("/picture/{photo}/{at}")
    def picture(photo: int, at: int) -> Response:
        with one_at_a_time:
            row = db.execute("SELECT jpeg FROM picture WHERE photo = ? AND at >= ? ORDER BY at", (photo, at)).fetchone()
        if row is None:
            raise HTTPException(404)
        return Response(row[0], media_type="image/jpeg", headers={"Cache-Control": "private, max-age=3600"})

    return app


def _note(path: Path, said: BaseModel) -> None:
    with path.open("a", encoding="utf-8") as out:
        out.write(json.dumps(said.model_dump(), ensure_ascii=False) + "\n")


def judge(folder: Path, library: Library, model) -> None:
    """Print how often the user found it, and how the sentences alone would have done.

    Numbers only: no sentence, no name.
    """
    said = {}
    if (folder / "verdicts.jsonl").is_file():
        for line in (folder / "verdicts.jsonl").read_text(encoding="utf-8").splitlines():
            said[json.loads(line)["text"].strip()] = json.loads(line)
    steps = sorted(one["steps"] for one in said.values() if one["found"])
    print(f"the user said: found {len(steps)} of {len(said)} clues"
          + (f", steps to narrow it: middle {steps[len(steps) // 2]}, most {steps[-1]}" if steps else ""))
    last: dict[str, dict] = {}
    path = folder / "answers.jsonl"
    if path.is_file():
        for line in path.read_text(encoding="utf-8").splitlines():
            asked = json.loads(line)
            last[asked["text"].strip()] = asked
    clues = [(text, set(asked["like"])) for text, asked in last.items() if asked["like"]]
    print(f"clues typed {len(last)}, with at least one right photo {len(clues)}")
    if not clues:
        return
    sentences = [model.sentence(text) for text, _ in clues]
    for title, weight in (("whole pictures only", 0.0), ("whole and parts, half", 0.5), ("best part only", 1.0)):
        first = []
        for (_, right), sentence in zip(clues, sentences):
            groups = library.moments(library.rank(Clue([sentence]), weight), _SHOWN)
            first.append(next((n for n, group in enumerate(groups, 1) if right & set(group)), _SHOWN + 1))
        hits = sum(place <= 20 for place in first)
        print(f"{title}: a right photo in the first 20 for {hits} of {len(clues)} clues,"
              f" middle place of the first one {sorted(first)[len(first) // 2]}")
    many = [(right, sentence) for (_, right), sentence in zip(clues, sentences) if len(right) >= 8]
    found = []
    for right, sentence in many:
        order = library.rank(Clue([sentence]))
        shown = [photo for photo in order if photo in right][:5]
        again = set(library.rank(Clue([sentence], like=shown))[:100])
        rest = right - set(shown)
        found.append(len(rest & again) / len(rest))
    if found:
        print(f"after 5 answers, {len(found)} clues with 8 or more right photos:"
              f" {sum(found) / len(found):.0%} of the others are in the first 100")


def load(folder: Path, width: int) -> Library:
    with closing(sqlite3.connect(folder / "trial.sqlite")) as db:
        return Library(db, width)
