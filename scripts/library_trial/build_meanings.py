"""Makes the list of meanings that ships with the program from the Chinese entries of Wiktionary.

    python -m scripts.library_trial.build_meanings FILE

FILE is kaikki.org-dictionary-Chinese.jsonl from https://kaikki.org/dictionary/Chinese/ (1.2 GB), which was drawn
from en.wiktionary.org, CC BY-SA 4.0. Needed once for each new version of the list, never on the computer of a user.
"""
from __future__ import annotations

from collections import Counter
from collections.abc import Iterable
import json
import lzma
from pathlib import Path
import re
import sys

from scripts.library_trial.meanings import DATA, LONGEST

# Words that name something. The others (and, very, three) are no clue to a picture.
_KINDS = {"noun", "name", "verb", "adj", "phrase"}
_PAST = {"obsolete", "archaic", "Classical", "literary", "no-gloss"}
_HAN = re.compile(r"[\u3400-\u9fff]+")
# These tell about the word and not what it means.
_ABOUT = re.compile(r"(an? )?(transliteration|surname|given name|orthographic borrowing|used |the chinese character|misspelling)", re.IGNORECASE)
_POINTS = re.compile(r"(synonym|alternative (form|name|term|spelling)|erhua form|short|abbreviation|ellipsis|clipping) (of|for) ", re.IGNORECASE)
_WHERE = {"Taiwan": "tw", "Taiwanese-Mandarin": "tw", "Taiwanese-Hokkien": "tw", "Mainland-China": "cn", "Hong-Kong": "hk", "Cantonese": "hk"}
_MOST_WORDS, _MOST = 8, 8
_HEAD = ("Meanings of Chinese words, shortened and rearranged from Wiktionary (en.wiktionary.org) by way of kaikki.org.\n"
         "By the authors of Wiktionary, CC BY-SA 4.0 (creativecommons.org/licenses/by-sa/4.0). This list is under the same licence.\n"
         "word, then english|chinese|where for each meaning; or word, then = and the word that has them.\n\n")


def short(gloss: str) -> str:
    """The first way of saying it, without what stands in brackets."""
    while (less := re.sub(r"\s*\([^()]*\)", "", gloss)) != gloss:
        gloss = less
    return re.sub(r"^(an?|the|to) ", "", re.split(r"[;,:|\t]", gloss)[0].strip(" ."), flags=re.IGNORECASE)


def collect(lines: Iterable[str]) -> dict[str, str]:
    """For each word its line of the list, without the word."""
    senses: dict[str, list[dict]] = {}
    same: dict[str, str] = {}
    for line in lines:
        entry = json.loads(line)
        word = entry["word"]
        if not (2 <= len(word) <= LONGEST and _HAN.fullmatch(word)):
            continue
        for other in entry.get("redirects", [])[:1]:
            same.setdefault(word, other)
        if entry["pos"] not in _KINDS:
            continue
        for form in entry.get("forms", []):
            if form.get("tags") == ["Simplified-Chinese"]:
                same.setdefault(form["form"], word)
        for sense in entry["senses"]:
            tags = set(sense.get("tags", []))
            if tags & _PAST or not sense.get("glosses"):
                continue
            gloss = sense["glosses"][-1]
            # Names given for the whole entry belong to the sense they quote, or to the only one.
            names = sense.get("synonyms", []) + [
                name for name in entry.get("synonyms", [])
                if len(entry["senses"]) == 1 or name.get("sense") and name["sense"].casefold() in gloss.casefold()]
            senses.setdefault(word, []).append({
                "gloss": gloss, "tags": tags, "names": [(name["word"], set(name.get("tags", []))) for name in names],
                "to": _HAN.findall(gloss)[:1] if _POINTS.match(gloss) or sense.get("alt_of") else []})
    _name_by_gloss(senses, same)
    told = {word: _told(word, senses, same) for word in senses}
    # A name that has no entry of its own means what it is a name for.
    borrowed: dict[str, list[str]] = {}
    for word, own in senses.items():
        for sense in own:
            for name, _ in sense["names"]:
                if name not in senses and name not in same and 2 <= len(name) <= LONGEST and _HAN.fullmatch(name) and (one := _one(name, sense, senses, same, word)):
                    borrowed.setdefault(name, []).append(one)
    out = {word: "\t".join(_ordered(ones)) for word, ones in (told | borrowed).items() if ones}
    return out | {word: f"={other}" for word, other in same.items() if other in out and word not in out and _HAN.fullmatch(word)}


def _name_by_gloss(senses: dict[str, list[dict]], same: dict[str, str]) -> None:
    """Give a sense without another name the word that means exactly this and nothing else: 單車 is a 腳踏車.

    Of several, the one that is named most as another name for something, for that is the usual one.
    """
    usual = Counter(name for own in senses.values() for sense in own for name, _ in sense["names"])
    only: dict[str, list[str]] = {}
    for word, own in senses.items():
        if len(own) == 1 and not own[0]["tags"] and word not in same:
            only.setdefault(_bare(own[0]["gloss"]), []).append(word)
    for word, own in senses.items():
        for sense in own:
            if not any(name in senses and name not in same for name, _ in sense["names"]):
                known = [other for other in only.get(_bare(sense["gloss"]), ()) if other != word]
                sense["names"] += [(name, set()) for name in sorted(known, key=lambda name: -usual[name])[:1] if usual[name]]


def _bare(gloss: str) -> str:
    return re.sub(r"\s*\(Classifier[^()]*\)", "", gloss).casefold()


def _told(word: str, senses: dict[str, list[dict]], same: dict[str, str]) -> list[str]:
    ones = []
    for sense in senses[word]:
        if sense["to"]:
            other = same.get(sense["to"][0], sense["to"][0])
            ones += [_one(word, there, senses, same, other) for there in senses.get(other, ()) if other != word and not there["to"]]
        else:
            ones.append(_one(word, sense, senses, same))
    return [one for one in ones if one]


def _one(word: str, sense: dict, senses: dict, same: dict[str, str], other: str = "") -> str:
    english = short(sense["gloss"])
    if not english or _ABOUT.match(sense["gloss"]) or sense["to"] or len(english.split()) > _MOST_WORDS or _HAN.search(english):
        return ""
    where = {_WHERE[tag] for tag in sense["tags"] if tag in _WHERE}
    # A name with other marks is said in one dialect only, and is no help to read.
    names = [(name, tags) for name, tags in sense["names"]
             if name != word and name in senses and name not in same and ("formal" in tags or tags <= {"Taiwan"})]
    # The name that is written everywhere in Taiwan, then one that is written anywhere, then any.
    names.sort(key=lambda name: -(2 * ("formal" in name[1]) + ("Taiwan" in name[1])))
    chinese = other or (names[0][0] if names else "")
    return f"{english}|{chinese}|{where.pop() if len(where) == 1 else ''}"


def _ordered(ones: list[str]) -> list[str]:
    first: dict[str, str] = {}
    for one in ones:
        first.setdefault(one.split("|")[0].casefold(), one)
    rank = {"tw": 0, "": 1, "hk": 2, "cn": 2}
    return sorted(first.values(), key=lambda one: rank[one.rsplit("|", 1)[1]])[:_MOST]


def main() -> int:
    with Path(sys.argv[1]).open(encoding="utf-8") as lines:
        found = collect(lines)
    rows = sorted(f"{word}\t{rest}\n".encode() for word, rest in found.items())
    DATA.write_bytes(lzma.compress(_HEAD.encode() + b"".join(rows), preset=9 | lzma.PRESET_EXTREME))
    print(f"{len(found):,} words, {DATA.stat().st_size / 1e6:.1f} MB")
    return 0


if __name__ == "__main__":
    sys.exit(main())
