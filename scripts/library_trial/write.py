"""A small model on this computer writes the cards of a draw, so that no photo has to leave it. See docs/library/trial.md.

It is asked about one small picture after the other, by a program that is started for each and gets files only, no address. What it
says stays in ``written.json`` beside the cards; what is printed are numbers only. The slips of a real memory, one wrong
thing in a third of the cards and a year that is a little off, are put in by dice and not by the model.
"""
from __future__ import annotations

from collections.abc import Callable
import hashlib
import json
import os
from pathlib import Path
import random
import re
import sqlite3
from statistics import median
import subprocess
import time

from scripts.library_trial.selftest import _LETTERS, _cards

# From https://huggingface.co/Qwen/Qwen3-VL-2B-Instruct-GGUF at 52d6c8ffea26cc873ac5ad116f8631268d7eb503, Apache 2.0.
MODEL = ("Qwen3VL-2B-Instruct-Q4_K_M.gguf", "089d75c52f4b7ffc56ba998ffc50aae89fcafc755f9e7208aacca281dca6c2ae")
EYES = ("mmproj-Qwen3VL-2B-Instruct-Q8_0.gguf", "f9a68fabba69c3b81e153367b2c7521030b0fa8bb0de400c9599c8e6725f9c82")
_PROGRAM = "llama-mtmd-cli"
_TRIES, _PATIENCE = 5, 900
# Room for one picture, the question and the answer. Without it llama.cpp sets aside memory for all the model could hold, over 13 GB.
_ROOM = "4096"
_WORD, _SENTENCE = 8, 80
_WRONG = 1 / 3
_YEARS_OFF = (-2, -1, -1, 0, 0, 0, 1, 1, 2)
_ASKED = """你很多年前看過這張圖片，現在幾乎忘了，只剩很淡的印象，想在一大堆照片裡把它找出來。請用台灣的繁體中文回答，只寫圖片裡真的有的東西，不要猜人名、地名或年份。
subject：圖片裡最主要的東西是什麼，2 到 6 個字。
first：這張圖片屬於哪一大類，2 到 4 個字，要籠統到很多張照片都符合，不說是哪一種。
scraps：另外五件零碎的小印象，每件 2 到 4 個字，彼此不同，也不要重複 first 和 subject。每件都是圖片裡看得到、但不重要的一樣具體東西或一種顏色。
exact：用一句話描述圖片，不超過 40 個字。
只輸出 JSON。"""
_ASKED_OF_TEXT = """這是一張以文字為主的畫面，例如文件、表格、截圖或投影片。請用台灣的繁體中文回答，外文就翻成中文。
first：它是哪一種畫面，2 到 4 個字。不要寫文字裡提到的景物。
scraps：五個畫面上真的寫著的短詞，每個 2 到 6 個字，彼此不同。
subject：這份內容的標題或主題，2 到 6 個字。
exact：先說它是哪一種畫面，再說內容，不超過 40 個字。
只輸出 JSON。"""
_TEXT = {"type": "string"}
_SHAPE = {"type": "object", "additionalProperties": False, "required": ["subject", "first", "scraps", "exact"], "properties": {
    "subject": _TEXT, "first": _TEXT, "scraps": {"type": "array", "items": _TEXT, "minItems": 5, "maxItems": 5}, "exact": _TEXT}}

Look = Callable[[Path, int, bool], str]


class NotThere(Exception):
    """A file that is needed is missing, or is not the one that was agreed on."""


def writer(folder: Path) -> Look:
    """Asks the model in this folder about a picture. The two files must be exactly the ones that were tested."""
    for name, wanted in (MODEL, EYES):
        if not (folder / name).is_file():
            raise NotThere(name)
        with (folder / name).open("rb") as file:
            if hashlib.file_digest(file, "sha256").hexdigest() != wanted:
                raise NotThere(name)
    folder = folder.resolve()
    name = _PROGRAM + (".exe" if os.name == "nt" else "")
    program = next((path for path in sorted(folder.rglob(name)) if path.is_file()), None)
    if program is None:
        raise NotThere(name)

    # Its options can also be set from outside; nobody's settings for another use may change what it does here.
    around = {key: value for key, value in os.environ.items() if not key.startswith("LLAMA_")}

    def look(picture: Path, attempt: int, of_text: bool) -> str:
        # A comma in the name of a folder would make two pictures of one, so the picture is named from inside its folder.
        said = subprocess.run(
            [program, "-m", folder / MODEL[0], "--mmproj", folder / EYES[0], "--image", picture.name, "-p", _ASKED_OF_TEXT if of_text else _ASKED, "-n", "300",
             "-c", _ROOM, "--offline", "--json-schema", json.dumps(_SHAPE), "--temp", "0.7", "--seed", str(attempt + 1)],
            cwd=picture.parent, stdin=subprocess.DEVNULL, capture_output=True, timeout=_PATIENCE, check=False, env=around)
        return said.stdout.decode("utf-8", "replace") if said.returncode == 0 else ""
    return look


def write(db: sqlite3.Connection, into: Path, look: Look) -> None:
    """Fill in the cards. Stopped halfway, the same call goes on with the next picture; the cards are filled in at the end."""
    notes, cards = into / "written.json", _cards(into)
    texts = {photo for photo, in db.execute("SELECT photo FROM written WHERE LENGTH(text) >= ?", (_LETTERS,))}
    said = json.loads(notes.read_text(encoding="utf-8")) if notes.is_file() else {}
    for at, card in enumerate(cards, 1):
        number = str(card["card"])
        if number in said:
            continue
        began, one = time.monotonic(), None
        for attempt in range(_TRIES):
            try:
                one = _understood(look(into / f"{card['card']:02}.jpg", attempt, card["photo"] in texts), card["photo"] in texts)
            except subprocess.TimeoutExpired:
                one = None
            if one:
                break
        said[number] = {"said": one, "seconds": round(time.monotonic() - began, 1)}
        _save(notes, said)
        print(f"{at} of {len(cards)}", flush=True)
    dice = random.Random(into.name)
    taken = dict(db.execute("SELECT id, taken FROM photo"))
    known = {number: one["said"] for number, one in said.items() if one["said"]}
    for card in cards:
        if one := known.get(str(card["card"])):
            words = dice.sample(one["scraps"], len(one["scraps"]))
            card.update(one, first=one["first"] or words.pop(), scraps=words[:3], years="", wrong=0, nobody=False)
            others = sorted({scrap for number, other in known.items() if number != str(card["card"]) for scrap in other["scraps"]} - {card["first"], *one["scraps"]})
            if others and dice.random() < _WRONG:
                card["wrong"] = dice.randint(1, 3)
                card["scraps"][card["wrong"] - 1] = dice.choice(others)
            if year := (taken.get(card["photo"]) or "")[:4]:
                card["years"] = f"{int(year) + dice.choice(_YEARS_OFF)}年左右"
    _save(into / "cards.json", cards)
    print(f"cards written {len(known)} of {len(cards)}, with one wrong thing {sum(card['wrong'] > 0 for card in cards)}, "
          f"seconds a picture {median(one['seconds'] for one in said.values()):.0f}" if cards else "no cards")


def _understood(answer: str, of_text: bool = False) -> dict | None:
    """The answer when a card can be made of it: at least four different short things in Traditional Chinese, a subject and a sentence.

    Who only half remembers a photo does not name the very thing it shows, and the model does so whatever it is told. So of a photo
    the words that share a sign with its subject are left out; without a first word one of the others takes its place.
    """
    try:
        one = json.loads(answer[answer.index("{"):answer.rindex("}") + 1])
        first, subject, exact = (one[key].strip() for key in ("first", "subject", "exact"))
        scraps = list(dict.fromkeys(scrap.strip() for scrap in one["scraps"]))
    except (ValueError, KeyError, TypeError, AttributeError):
        return None

    def fits(word: str) -> bool:
        return (len(word) <= _WORD and re.search("[一-鿿]", word) is not None and not any(map(_simplified, word)) and word not in _ASKED
                and (of_text or not set(word) & set(subject)))
    # The kind of a page may be a word of the question, such as a table.
    first = first if fits(first) or of_text and 0 < len(first) <= _WORD and not any(map(_simplified, first)) else ""
    scraps = [scrap for scrap in scraps if fits(scrap) and scrap != first]
    if len(scraps) + bool(first) < 4 or not 0 < len(subject) <= 2 * _WORD or not exact or any(map(_simplified, subject + exact)):
        return None
    return {"first": first, "scraps": scraps, "subject": subject, "exact": exact[:_SENTENCE]}


def _simplified(sign: str) -> bool:
    """A sign that the character set of mainland China has and the one of Taiwan has not."""
    def has(name: str) -> bool:
        try:
            return bool(sign.encode(name))
        except UnicodeEncodeError:
            return False
    return "一" <= sign <= "鿿" and has("gb2312") and not has("cp950")


def _save(path: Path, what: object) -> None:
    partial = path.with_suffix(".part")
    partial.write_text(json.dumps(what, ensure_ascii=False, indent=1), encoding="utf-8")
    partial.replace(path)
