"""Does the search find a photo that somebody half remembers? Asked of random photos, before the owner tries a version.

A draw is a folder ``selftest/NAME`` beside the store, with one small picture and one card for each photo. Somebody who sees the
picture fills in the cards. Others who never saw it look for it on the page. Everything stays on this computer; what is
printed are numbers only. See docs/library/trial.md.
"""
from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import io
import json
from pathlib import Path
import random
import sqlite3
from statistics import median
import urllib.request

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from PIL import Image, ImageOps
from pydantic import BaseModel, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app.web.security import OriginHostGuard

COUNT = 48
_NEAR = (24, 40, 120, 600)
_SHEET = 24
# From this many letters on a picture counts as one of text.
_LETTERS = 30
_EMPTY = {"first": "", "scraps": ["", "", ""], "wrong": 0, "years": "", "subject": "", "exact": "", "nobody": False}

Ask = Callable[[dict], dict]


class Written(BaseModel):
    first: str = Field(max_length=300)
    scraps: list[str] = Field(max_length=3)
    years: str = Field(max_length=100)
    nobody: bool


def form(into: Path) -> FastAPI:
    """A page on this computer for the person who writes the cards: a picture, and what they would remember of it."""
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(OriginHostGuard)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "testserver"])

    @app.get("/")
    def page() -> FileResponse:
        return FileResponse(Path(__file__).with_name("cards.html"), headers={"Cache-Control": "no-store"})

    @app.get("/cards")
    def cards() -> list[dict]:
        return _cards(into)

    @app.get("/picture/{card}")
    def picture(card: int) -> FileResponse:
        if card not in {one["card"] for one in _cards(into)}:
            raise HTTPException(404)
        return FileResponse(into / f"{card:02}.jpg")

    @app.post("/card/{card}")
    async def write(card: int, said: Written) -> dict:
        # Without a wait inside, two of these never run at the same time.
        every = _cards(into)
        for one in every:
            if one["card"] == card:
                one.update(said.model_dump())
        partial = into / "cards.part"
        partial.write_text(json.dumps(every, ensure_ascii=False, indent=1), encoding="utf-8")
        partial.replace(into / "cards.json")
        return {}

    return app


def draw(folder: Path, db: sqlite3.Connection, count: int = COUNT, seed: int | None = None) -> Path:
    """Random photos, one of a day at most, none of an earlier draw."""
    seed = random.SystemRandom().randrange(1 << 30) if seed is None else seed
    before = {card["photo"] for old in (folder / "selftest").glob("*/cards.json") for card in _cards(old.parent)}
    rows = db.execute("SELECT id, taken FROM photo WHERE state IN ('whole', 'all') ORDER BY id").fetchall()
    random.Random(seed).shuffle(rows)
    days, drawn = set(), []
    for photo, taken in rows:
        day = (taken or "")[:10] or photo
        if photo not in before and day not in days and len(drawn) < count:
            days.add(day)
            drawn.append(photo)
    into = folder / "selftest" / f"{datetime.now():%Y%m%d-%H%M%S}-{seed}"
    into.mkdir(parents=True)
    for number, photo in enumerate(drawn, 1):
        (into / f"{number:02}.jpg").write_bytes(_small(db, photo))
    (into / "cards.json").write_text(json.dumps(
        [{"card": number, "photo": photo} | _EMPTY for number, photo in enumerate(drawn, 1)], ensure_ascii=False, indent=1), encoding="utf-8")
    return into


def clues(into: Path) -> list[dict]:
    """What somebody who looks for the photos may see: the words in their order, never which photo it is."""
    return [{"card": card["card"], "said": [card["first"], *filter(None, card["scraps"]), *([card["years"]] if card["years"] else [])]}
            for card in _ready(into)]


def score(db: sqlite3.Connection, into: Path, pages: list[str], ask: Callable[[str], Ask] | None = None) -> None:
    """Print how far in front the photos come on each page. The even cards are kept back: only their sums are printed."""
    asks = [(ask or _over_http)(page) for page in pages]
    letters = {photo: length for photo, length in db.execute("SELECT photo, LENGTH(text) FROM written")}
    everything = db.execute("SELECT COUNT(*) FROM photo WHERE state IN ('whole', 'all')").fetchone()[0]
    print(f"pictures of text: {sum(length >= _LETTERS for length in letters.values()) / max(1, everything):.0%} of all")
    # Who writes a card may remember fewer things than three.
    cards = [card | {"scraps": [scrap for scrap in card["scraps"] if scrap]} for card in _ready(into)]
    ways = {"the first word": lambda card: [card["first"]],
            "and one more": lambda card: [card["first"], *(card["scraps"] + [""])[:1]],
            "and two more": lambda card: [card["first"], *(card["scraps"] + ["", ""])[:2]],
            "all words": lambda card: [card["first"], *card["scraps"]],
            "all words and the years": lambda card: [card["first"], *card["scraps"], card["years"]],
            "the first word and the years": lambda card: [card["first"], card["years"]],
            "the exact description": lambda card: [card["exact"]]}
    kinds: dict[bool, list[list[int]]] = {text: [[] for _ in asks] for text in (False, True)}
    for half, title in ((1, "to look at"), (0, "kept back")):
        some = [card for card in cards if card["card"] % 2 == half]
        print(f"\n{title}, {len(some)} cards: in the first {' / '.join(map(str, _NEAR))}, middle place")
        for way, words in ways.items():
            asked = [(card, words(card)) for card in some if all(words(card))]
            places = _of_each(asks, lambda one, asked=asked: [_place(one, {"hints": said}, card["photo"]) for card, said in asked])
            _compared(way, places)
            if way == "all words":
                for (card, _), *at in zip(asked, *places):
                    for one, place in zip(kinds[letters.get(card["photo"], 0) >= _LETTERS], at):
                        one.append(place)
            if half and way == "all words":
                for (card, _), *at in zip(asked, *places):
                    print(f"  card {card['card']}: " + ", ".join(map(str, at)))
        for way, words in (("the first word", "first"), ("the subject", "subject")):
            for text, kind in ((False, "scenes"), (True, "pictures of text")):
                asked = [card[words] for card in some if card[words] and (letters.get(card["photo"], 0) >= _LETTERS) == text]
                if asked:
                    shares = _of_each(asks, lambda one, asked=asked: [_text(one({"text": "", "hints": [said]}), letters) for said in asked])
                    print(f"cards that want {kind} ({len(asked)}), {way}: pictures of text in the first {_SHEET}: "
                          + ", ".join(f"{sum(share) / len(share):.0%}" for share in shares))
    print("\nall words, both halves, by what is wanted")
    _compared("scenes", kinds[False])
    _compared("pictures of text", kinds[True])
    _searched(into, {card["card"]: card["photo"] for card in cards}, asks)
    _fine(into, pages)


def sheets(db: sqlite3.Connection, into: Path, pages: list[str], ask: Callable[[str], Ask] | None = None) -> None:
    """The first photos for each broad subject, one sheet a page, in mixed order, so that nobody knows which page it is.

    Who looks at them writes how many fit into ``fine.json``: {"3-a": 17, "3-b": 9}.
    """
    dice, key = random.Random(1), {}
    asks = [(ask or _over_http)(page) for page in pages]
    for card in _ready(into):
        if not card["subject"]:
            continue
        for sign, at in zip("abcdef", dice.sample(range(len(pages)), len(pages))):
            leads = [group[0] for group in asks[at]({"text": "", "hints": [card["subject"]]})["groups"][:_SHEET]]
            sheet = Image.new("RGB", (6 * 200, 4 * 200))
            for place, photo in enumerate(leads):
                with Image.open(io.BytesIO(_small(db, photo))) as picture:
                    sheet.paste(ImageOps.contain(picture, (196, 196)), (place % 6 * 200, place // 6 * 200))
            sheet.save(into / f"sheet-{card['card']}-{sign}.jpg", quality=85)
            key[f"{card['card']}-{sign}"] = at
    (into / "key.json").write_text(json.dumps(key), encoding="utf-8")


def _cards(into: Path) -> list[dict]:
    return json.loads((into / "cards.json").read_text(encoding="utf-8"))


def _ready(into: Path) -> list[dict]:
    """The cards that are filled in, without the photos nobody would look for."""
    return [card for card in _cards(into) if card["first"] and not card["nobody"]]


def _small(db: sqlite3.Connection, photo: int) -> bytes:
    return db.execute("SELECT jpeg FROM picture WHERE photo = ? ORDER BY at", (photo,)).fetchone()[0]


def _over_http(page: str) -> Ask:
    def ask(clue: dict) -> dict:
        request = urllib.request.Request(f"{page.rstrip('/')}/api/search", json.dumps(clue).encode(), {"Content-Type": "application/json"})
        with urllib.request.urlopen(request, timeout=60) as answer:
            return json.load(answer)
    return ask


def _of_each(asks: list[Ask], work: Callable[[Ask], list]) -> list[list]:
    """The same work on every page at the same time."""
    with ThreadPoolExecutor(len(asks)) as workers:
        return list(workers.map(work, asks))


def _place(ask: Ask, clue: dict, photo: int) -> int:
    """At which place on the page the photo stands, or the one it is folded behind. One more than the last looked at when it is not there."""
    start = seen = 0
    while seen < _NEAR[-1]:
        # Without a first word the page takes no note of the search.
        found = ask(clue | {"text": "", "start": start})
        for at, group in enumerate(found["groups"], seen + 1):
            if photo in group:
                return min(at, _NEAR[-1] + 1)
        if not found["groups"] or found["next"] >= found["left"]:
            break
        seen, start = seen + len(found["groups"]), found["next"]
    return _NEAR[-1] + 1


def _compared(title: str, places: list[list[int]]) -> None:
    if not places[0]:
        return
    print(f"{title}: " + "  |  ".join(
        f"{' / '.join(f'{sum(at <= near for at in one) / len(one):.0%}' for near in _NEAR)}, {_middle(one)}" for one in places)
          + (f"  |  the last page is better for {sum(b < a for a, b in zip(places[0], places[-1]))},"
             f" worse for {sum(b > a for a, b in zip(places[0], places[-1]))}" if len(places) > 1 else ""), flush=True)


def _middle(places: list[int]) -> str:
    at = median(places)
    return f"{at:g}" if at <= _NEAR[-1] else f"over {_NEAR[-1]}"


def _text(found: dict, letters: dict[int, int]) -> float:
    leads = [group[0] for group in found["groups"][:_SHEET]]
    return sum(letters.get(photo, 0) >= _LETTERS for photo in leads) / max(1, len(leads))


def _searched(into: Path, wanted: dict[int, int], asks: list[Ask]) -> None:
    """What those who looked for the photos did: how it ended, and the same rounds played again on each page."""
    rounds, ends = {}, {}
    for one in _lines(into / "answers.jsonl"):
        rounds.setdefault(one.get("card", 0), []).append(one)
    for one in _lines(into / "verdicts.jsonl"):
        ends[one.get("card", 0)] = one
    rounds = {card: all_of for card, all_of in rounds.items() if card in wanted}
    if not rounds:
        return
    picked = {card: {photo for said in all_of[-1]["answers"] if said["kind"] == "right" for photo in (said["photo"], *said["alike"])}
              for card, all_of in rounds.items()}
    print(f"\nlooked for on the page: {len(rounds)} cards, {sum(map(len, rounds.values()))} searches; "
          f"picked the photo itself {sum(wanted[card] in photos for card, photos in picked.items())}, "
          f"said found {sum(end['found'] for card, end in ends.items() if card in rounds)}")
    played = []
    for card, all_of in rounds.items():
        for one in all_of:
            if any(wanted[card] in (said["photo"], *said["alike"]) for said in one["answers"]):
                break
            played.append((one | {"hints": [*(() if one.get("without") else (one["text"],)), *one["hints"]]}, wanted[card]))
    places = _of_each(asks, lambda one: [_place(one, clue, photo) for clue, photo in played])
    _compared(f"these rounds up to the photo, {len(places[0])}", places)


def _fine(into: Path, pages: list[str]) -> None:
    if not (into / "fine.json").is_file():
        return
    fine, key = (json.loads((into / name).read_text(encoding="utf-8")) for name in ("fine.json", "key.json"))
    of = [[count / _SHEET for sheet, count in fine.items() if key[sheet] == at] for at in range(len(pages))]
    print(f"\nfitting photos among the first {_SHEET} for the subjects: "
          + ", ".join(f"{sum(shares) / len(shares):.0%} of {len(shares)} sheets" for shares in of if shares))


def _lines(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.is_file() else []
