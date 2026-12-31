"""Many made-up users look for many random sets of photos. Every change of the search has to pass here.

    python -m scripts.library_trial.simulate FOLDER CAPTIONS [--check] [--only PART]

FOLDER is a trial folder that has read the photos of Crossmodal-3600, CAPTIONS its captions.jsonl. What
belongs together is decided by what people wrote about the photos in 36 languages, never by the
model that is tested. The user types a word that people wrote, looks at 24 photos, and picks, with mistakes.

What counts is how good the photos are that the user has not picked. So half of the photos are kept away from
the user, and the first 20 of that half are judged after each round. To count the picked ones as found, as an earlier
version did, hides a search that learns nothing.

Tune on the usual sets only. The sets of --check are for the last look at a change that is finished.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from dataclasses import dataclass
import json
from pathlib import Path
import re
import zlib

import numpy as np

from scripts.library_trial import model as models
from scripts.library_trial import page
from scripts.library_trial.search import Answer, Clue, Library, one_sentence

ROUNDS, SHOWN, LOOKED_AT = 4, 20, 24
_COLUMNS = 1 << 14
_OTHER_WRITING = ("zh", "ja", "th", "ko", "ru", "uk", "el", "he", "ar", "fa", "hi", "bn", "te")
_NO_SPACES = ("zh", "ja", "th")
# Chinese characters that hold a sentence together and are no topic.
# The photos were taken where their language is spoken.
_COUNTRIES = {
    "ja": "日本", "ko": "韓國", "th": "泰國", "vi": "越南", "tr": "土耳其", "it": "義大利", "el": "希臘", "fi": "芬蘭", "sv": "瑞典",
    "no": "挪威", "da": "丹麥", "pl": "波蘭", "cs": "捷克", "hu": "匈牙利", "ro": "羅馬尼亞", "uk": "烏克蘭", "ru": "俄羅斯",
    "hr": "克羅埃西亞", "he": "以色列", "id": "印尼", "fil": "菲律賓", "nl": "荷蘭", "de": "德國", "fr": "法國", "mi": "紐西蘭",
    "hi": "印度", "zh": "中國"}
_GLUE = set("的一在是了和与有个上下着中里正这那张只位名条座辆它他她们及被把从到向对为以并或其之，。、 .,0123456789")


@dataclass
class Wanted:
    topic: str
    photos: np.ndarray  # their rows
    unsure: np.ndarray  # rows of which the descriptions do not say whether they belong
    hint: str | None = None
    both: np.ndarray | None = None  # those that fit the hint too


class World:
    """What people wrote, as one vector for each photo, and the Chinese words they used."""

    def __init__(self, library: Library, names: dict[int, str], captions: Path) -> None:
        told = {}
        for line in captions.read_text(encoding="utf-8").splitlines():
            one = json.loads(line)
            told[one["image/key"]] = one
        self.spoken = np.array([told.get(names[photo], {}).get("image/locale", "") for photo in library.ids.tolist()])
        self.names = _names([told.get(names[photo], {}) for photo in library.ids.tolist()])
        written = [told.get(names[photo], {}) for photo in library.ids.tolist()]
        self.size = len(written)
        table, chinese = np.zeros((self.size, _COLUMNS), np.float32), []
        for row, one in enumerate(written):
            texts = {language: said["caption"] for language, said in one.items()
                     if isinstance(said, dict) and said.get("caption")}
            chinese.append(" ".join(texts.get("zh", ())))
            for language, lines in texts.items():
                for line in lines:
                    pieces = ([line[at:at + 2] for at in range(len(line) - 1)] if language in _NO_SPACES
                              else re.findall(r"\w{3,}", line.lower()))
                    for piece in set(pieces):
                        table[row, zlib.crc32((language + piece).encode()) % _COLUMNS] += 1
        table = np.log1p(table) * np.log((self.size + 1) / ((table > 0).sum(axis=0) + 1))
        values, vectors = np.linalg.eigh((table @ table.T).astype(np.float64))
        # The strongest direction is what all descriptions share.
        self.meaning = _unit((vectors[:, -200:-1] * np.sqrt(np.maximum(values[-200:-1], 0))).astype(np.float32))
        self.words = _words(chinese)

    def topics(self) -> list[Wanted]:
        """Words for what a person can see: the descriptions in all languages together predict where the word is used."""
        spread = np.cov(self.meaning.T)
        sharp = np.linalg.inv(spread + 0.3 * np.trace(spread) / len(spread) * np.eye(len(spread)))
        centre = self.meaning.mean(axis=0)
        ready, fold, found = (self.meaning - centre) @ sharp, np.random.default_rng(1).integers(0, 5, self.size), []
        for word, rows in sorted(self.words.items()):
            if not 25 <= len(rows) <= 400:
                continue
            said, score = np.isin(np.arange(self.size), rows), np.empty(self.size)
            for part in range(5):
                near = ready @ (self.meaning[said & (fold != part)].mean(axis=0) - centre)
                score[fold == part] = ((near - near[fold != part].mean()) / near[fold != part].std())[fold == part]
            place = np.argsort(np.argsort(-score))
            if said[place < len(rows)].mean() < 0.4:
                continue
            sure = (place < len(rows)) | said & (place < 4 * len(rows))
            found.append(Wanted(word, np.flatnonzero(sure), np.flatnonzero((said | (place < 2 * len(rows))) & ~sure)))
        return found

    def alike(self, dice) -> Wanted:
        """40 to 250 photos that people described like a random one, and a word that is said of many of them."""
        while True:
            size = round(float(np.exp(dice.uniform(np.log(40), np.log(250)))))
            rows = np.argsort(-(self.meaning @ self.meaning[dice.integers(self.size)]))[:size]
            share = {word: len(np.intersect1d(has, rows)) / size for word, has in self.words.items()}
            said = [word for word, part in share.items() if part >= 0.3]
            if said:
                odds = np.array([share[word] * np.sqrt(len(self.words[word])) for word in said])
                return Wanted(str(dice.choice(said, p=odds / odds.sum())), rows, np.array([], np.int64))


def _names(told: list[dict]) -> dict[str, np.ndarray]:
    """Names that people wrote in Latin letters in the middle of another writing (LEGO, Lufthansa), with their photos."""
    said = [{language: " ".join(one["caption"]) for language, one in photo.items() if isinstance(one, dict) and one.get("caption")}
            for photo in told]
    names = {name for photo in said for language in _OTHER_WRITING if language in photo
             for name in re.findall(r"(?<![A-Za-z0-9])[A-Z][A-Za-z&'\-]{2,}", photo[language])}
    everything = [" ".join(photo.values()).lower() for photo in said]
    found = {}
    for name in sorted(names):
        word = re.compile(rf"(?<![a-z0-9]){re.escape(name.lower())}(?![a-z0-9])")
        rows = [row for row, text in enumerate(everything) if name.lower() in text and word.search(text)]
        if 1 <= len(rows) <= 8:
            found[name] = np.array(rows)
    return found


def _words(texts: list[str]) -> dict[str, np.ndarray]:
    """Pieces of two to four characters that are used as words, with the photos they are said of."""
    single = Counter(sign for text in texts for sign in set(text))
    found = defaultdict(set)
    for row, text in enumerate(texts):
        for size in (2, 3, 4):
            for at in range(len(text) - size + 1):
                if not set(text[at:at + size]) & _GLUE:
                    found[text[at:at + size]].add(row)
    kept = {word: rows for word, rows in found.items() if len(rows) >= 8
            and (len(word) > 2 or len(rows) * len(texts) >= 3 * single[word[0]] * single[word[1]])}
    longer = defaultdict(list)
    for word in kept:
        for size in range(2, len(word)):
            for at in range(len(word) - size + 1):
                longer[word[at:at + size]].append(word)
    return {word: np.array(sorted(rows)) for word, rows in kept.items()
            if all(len(kept[more]) <= 0.7 * len(rows) for more in longer[word])}


def play(library: Library, world: World, wanted: Wanted, vector, picks: float, seed: int) -> list[float]:
    """The share of right photos in the first 20 of the hidden half, at the start and after each round.

    ``picks`` is how many of the right photos in sight the user picks. A hint comes after two rounds.
    """
    dice, words, answers, done, shares = np.random.default_rng(seed), [wanted.topic], [], set(), []
    hidden = dice.random(world.size) < 0.5
    rows = wanted.photos
    row_of = {photo: row for row, photo in enumerate(library.ids.tolist())}
    for step in range(ROUNDS + 1):
        if step == 2 and wanted.hint:
            rows = wanted.both
            words.append(wanted.hint)
        right = np.isin(np.arange(world.size), rows)
        sentences, weights = one_sentence(words)
        clue = Clue([vector(sentence) for sentence in sentences], answers=answers, weights=weights)
        order = np.array([row_of[photo] for photo in library.rank(clue)])
        order = order[~np.isin(order, wanted.unsure)]
        shares.append(right[order[hidden[order]][:SHOWN]].sum() / min(SHOWN, max(1, (right & hidden).sum())))
        close = world.meaning @ world.meaning[rows].mean(axis=0)
        looked = [row for row in order[~hidden[order]] if row not in done][:LOOKED_AT]
        good, bad = [row for row in looked if right[row]], [row for row in looked if not right[row]]
        picked = [row for row in good if dice.random() < picks] + [row for row in bad if dice.random() < 0.02]
        # Without a right one in sight the user takes the one that comes closest.
        picked = picked or [max(looked, key=lambda row: close[row])]
        unwanted = [row for row in sorted(bad, key=lambda row: close[row])[:2] if dice.random() < 0.5 and row not in picked]
        answers += [Answer(int(library.ids[row]), "right") for row in picked] + [Answer(int(library.ids[row]), "not") for row in unwanted]
        done.update(picked, unwanted)
    return shares


def sessions(library: Library, world: World, vector, check: bool) -> None:
    """Rounds of picking, for all kinds of clues."""
    print(f"right photos in the first {SHOWN} of those never shown, at the start and after each round")
    dice = np.random.default_rng(77 if check else 76)
    topics = {topic.topic: topic for topic in world.topics()}
    names = sorted(topics)
    np.random.default_rng(8).shuffle(names)
    topics = [topics[name] for name in (names[len(names) // 2:] if check else names[: len(names) // 2])]
    hinted = []
    for _ in range(20_000):
        one, other = (topics[at] for at in dice.integers(len(topics), size=2))
        both = np.intersect1d(one.photos, other.photos)
        if one.topic not in other.topic and other.topic not in one.topic and 10 <= len(both) <= 0.6 * len(one.photos):
            hinted.append(Wanted(one.topic, one.photos, one.unsure, other.topic, both))
        if len(hinted) == 100:
            break
    for title, sets in (("words for what is seen", topics), ("photos described alike", [world.alike(dice) for _ in range(60)]),
                        ("a hint after round 2, then only what fits both counts", hinted)):
        for picks in (0.25, 0.8):
            shares = np.array([play(library, world, wanted, vector, picks, seed) for seed, wanted in enumerate(sets)])
            print(f"{title}, {len(sets)} clues, picks {picks:.0%} of the right ones in sight: "
                  + " ".join(f"{share:.0%}" for share in shares.mean(axis=0)), flush=True)


def lettered(library: Library, world: World, vector, check: bool) -> None:
    """Names, which are often written in the picture, and ordinary words, which must not suffer from it."""
    dice = np.random.default_rng(1)
    ordinary = {str(word): world.words[str(word)] for word in dice.permutation(sorted(world.words))[:300]}
    for title, clues in (("names", world.names), ("ordinary words", ordinary)):
        clues = {word: rows for word, rows in clues.items() if (zlib.crc32(word.encode()) % 2 == 1) == check}
        for way in ("the look alone", "with letters"):
            shares = []
            for word, rows in clues.items():
                wanted = set(library.ids[rows].tolist())
                shown = library.rank(Clue([vector(word)], [word] if way == "with letters" else []))[:SHOWN]
                shares.append(len(wanted.intersection(shown)) / min(len(wanted), SHOWN))
            print(f"{len(clues)} {title}, {way}: {np.mean(shares):.1%} of the wanted in the first {SHOWN}")


def places(library: Library, world: World, vector, check: bool) -> None:
    """"X of a country", with the country known for a part of the photos, as in a real library."""
    dice, found = np.random.default_rng(6 if check else 5), {part: [] for part in (0.0, 0.35, 0.7)}
    home = {}
    for language, name in _COUNTRIES.items():
        _, (place,) = library.places.named(name, lambda _: True)
        home[language] = (place, next(area for area in place.areas if len(library.places.areas[area]) == 2))
    lands = np.array([home[language][1] if language in home else -1 for language in world.spoken])
    while len(found[0.0]) < 200:
        place, land = home[str(dice.choice(list(home)))]
        word = str(dice.choice(sorted(world.words)))
        rows = world.words[word]
        wanted = set(library.ids[rows[lands[rows] == land]].tolist())
        if len(wanted) < 3:
            continue
        there = set(library.ids[lands == land].tolist())
        for part, shares in found.items():
            known = dice.random(world.size) < part
            library.pretend(countries=np.where(known & (lands >= 0), lands, -1))
            clue = Clue([vector(word)], places=[(place, vector(place.name))]) if part else Clue([vector(place.name + word)])
            shown = library.rank(clue, 0)[:SHOWN]
            shares.append((len(wanted.intersection(shown)) / min(len(wanted), SHOWN), len(there.intersection(shown)) / SHOWN))
    for part, shares in found.items():
        print(f"place known for {part:.0%}: {np.mean([a for a, _ in shares]):.0%} of the wanted in the first {SHOWN},"
              f" {np.mean([b for _, b in shares]):.0%} of the first {SHOWN} are from there")


def recent(library: Library, world: World, vector, check: bool) -> None:
    """"Recent X": the photos lie in random days of photos alike; wanted are the last one to three days with X."""
    dice = np.random.default_rng(1)
    days, left = np.zeros(world.size, np.int64), np.ones(world.size, bool)
    while left.any():
        near = np.argsort(-(world.meaning @ world.meaning[dice.choice(np.flatnonzero(left))]))[:60]
        rows = near[left[near]][: dice.integers(1, 13)]
        days[rows], left[rows] = dice.integers(1, 3650), False
    library.pretend(days=days)
    words, found = sorted(world.words), {"not asked for": [], "asked for": []}
    dice.shuffle(words)
    half = len(words) // 2
    for word in words[half:] if check else words[:half]:
        rows = world.words[word]
        of_word = np.unique(days[rows])[::-1]
        if len(of_word) < 6:
            continue
        wanted = set(library.ids[rows[days[rows] >= of_word[dice.integers(3)]]].tolist())
        for title, newest in (("not asked for", False), ("asked for", True)):
            shown = library.rank(Clue([vector(word)], newest=newest), 0)[:SHOWN]
            found[title].append(len(wanted.intersection(shown)) / min(len(wanted), SHOWN))
    for title, shares in found.items():
        print(f"recent, {title}: {np.mean(shares):.0%} of the last times in the first {SHOWN}, {len(shares)} words")


def _unit(vectors: np.ndarray) -> np.ndarray:
    return vectors / np.maximum(np.linalg.norm(vectors, axis=1, keepdims=True), 1e-6)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("folder", type=Path)
    parser.add_argument("captions", type=Path)
    parser.add_argument("--check", action="store_true", help="the sets that nothing was tuned on")
    parser.add_argument("--only", choices=("picks", "names", "recent", "places"), help="one part; several can run beside each other")
    asked = parser.parse_args()
    model, library = models.Model(asked.folder / "model"), page.load(asked.folder, models.WIDTH)
    world = World(library, library.stems(), asked.captions)
    known: dict[str, np.ndarray] = {}

    def vector(word: str) -> np.ndarray:
        if word not in known:
            known[word] = model.sentence(word)
        return known[word]

    for part, play_it in (("names", lettered), ("recent", recent), ("places", places), ("picks", sessions)):
        if asked.only in (None, part):
            play_it(library, world, vector, asked.check)


if __name__ == "__main__":
    main()
