"""Makes the small list of places that ships with the program from the files of GeoNames.

    python -m scripts.build_places FOLDER

FOLDER holds cities500.zip, alternateNamesV2.zip, admin1CodesASCII.txt, admin2Codes.txt and countryInfo.txt
of https://download.geonames.org/export/dump/ (CC BY 4.0, www.geonames.org). Needed once for each
new version of the list, never on the computer of a user.
"""
from __future__ import annotations

from collections import Counter, defaultdict
import io
from pathlib import Path
import re
import sys
import zipfile

import numpy as np

from infrastructure.places import DATA, KINDS_OF_AREA, key_of, plain

# Languages people search in here, the names on the spot in Latin letters, and Japanese for its signs.
_CHINESE_OLD, _CHINESE_NEW = {"zh-hant", "zh-tw", "zh-hk", "zh-mo"}, {"zh-hans", "zh-cn", "zh-sg"}
_KEPT = _CHINESE_OLD | _CHINESE_NEW | {"zh", "ja", "en"}
# Here names are written in Chinese signs at home, so the old and the new writing differ in the signs alone.
_AT_HOME = {"CN", "TW", "HK", "MO", "JP"}
_HAN = re.compile(r"[\u4e00-\u9fff]{2,}")
_HALF = re.compile(r"(?:North|South|East|West) (.+)")
_KINDS_OF_AREA = "縣县県市省州府都道區区鄉乡郷鎮镇町村郡盟旗"


def main() -> int:
    folder = Path(sys.argv[1])
    area_of, areas, names = {}, [], defaultdict(set)

    def add(number: int, code: str, name: str) -> None:
        if number and number not in area_of:
            area_of[number] = len(areas)
            areas.append(code)
        if number:
            names[number].add(name)

    for line in _lines(folder / "countryInfo.txt"):
        if not line.startswith("#") and (part := line.split("\t"))[16]:
            add(int(part[16]), part[0], part[4])
    for file in ("admin1CodesASCII.txt", "admin2Codes.txt"):
        for line in _lines(folder / file):
            code, name, _, number = line.split("\t")
            add(int(number), code, name)
    towns = []
    with zipfile.ZipFile(folder / "cities500.zip") as packed, packed.open("cities500.txt") as raw:
        for line in io.TextIOWrapper(raw, "utf-8"):
            part = line.rstrip("\n").split("\t")
            admin1 = f"{part[8]}.{part[10]}"
            towns.append([int(part[0]), round(float(part[4]) * 1000), round(float(part[5]) * 1000), part[8], admin1,
                          f"{admin1}.{part[11]}", int(part[14] or 0), part[1]])
    town_of = {town[0]: at for at, town in enumerate(towns)}
    for town in towns:
        names[town[0]].add(town[7])

    ways, twins = defaultdict(set), defaultdict(lambda: (set(), set()))
    land = {number: areas[at][:2] for number, at in area_of.items()} | {town[0]: town[3] for town in towns}
    with zipfile.ZipFile(folder / "alternateNamesV2.zip") as packed, packed.open("alternateNamesV2.txt") as raw:
        for line in io.TextIOWrapper(raw, "utf-8"):
            part = line.rstrip("\n").split("\t")
            number, language = int(part[1]), part[2].lower()
            if language in _KEPT and (number in area_of or number in town_of):
                names[number].add(part[3])
                if language != "en" and _HAN.fullmatch(part[3]):
                    ways[number].add(part[3])
                    if land[number] in _AT_HOME and language in _CHINESE_OLD | _CHINESE_NEW:
                        twins[number][language in _CHINESE_NEW].add(part[3])
    # Two countries that are halves of one: who types Korea means either.
    halves = defaultdict(set)
    for number in (number for number, at in area_of.items() if len(areas[at]) == 2):
        for name in names[number]:
            if half := _HALF.fullmatch(name):
                halves[half[1]].add(number)
    for whole, parts in halves.items():
        if len(parts) > 1:
            print(f"{whole}: {len(parts)} countries")
            for number in parts:
                names[number].add(whole)
    same = _same_signs(ways, twins)
    lead = {sign: group[0] for group in same for sign in group}
    kinds = plain(KINDS_OF_AREA, lead)
    pairs = set()
    for number, written in names.items():
        owners = [area_of[number]] if number in area_of else []
        owners += [-1 - town_of[number]] if number in town_of else []
        for name in written:
            key = plain(name, lead)
            # People say 花蓮 and mean 花蓮縣.
            short = [key[:-1]] if len(key) > 2 and key[-1] in kinds else []
            pairs |= {(key_of(one), owner) for one in (key, *short) for owner in owners}
    keys, owners = (np.array(column) for column in zip(*sorted(pairs)))
    code_of = {code: at for at, code in enumerate(areas)}
    np.savez_compressed(
        DATA, source="GeoNames, www.geonames.org, CC BY 4.0, shortened", same="\n".join(same),
        keys=np.diff(keys, prepend=0).astype(np.uint32), owners=owners.astype(np.int32),
        land=np.array([code_of.get(code.split(".")[0], -1) for code in areas], np.int32),
        lat=np.array([town[1] for town in towns], np.int32), lon=np.array([town[2] for town in towns], np.int32),
        codes=np.array([[code_of.get(code, -1) for code in town[3:6]] for town in towns], np.int32),
        people=np.array([town[6] for town in towns], np.int32))
    print(f"{len(areas):,} areas, {len(towns):,} towns, {len(keys):,} names, {len(same)} groups of signs, {DATA.stat().st_size / 1e6:.1f} MB")
    return 0


def _lines(path: Path) -> list[str]:
    return [line for line in path.read_text(encoding="utf-8").split("\n") if line]


def _same_signs(ways: dict[int, set[str]], twins: dict[int, tuple[set[str], set[str]]]) -> list[str]:
    """Signs that are one sign written in several ways (灣 湾), told by places that are written in both."""
    pairs: dict[str, Counter] = defaultdict(Counter)
    for written in ways.values():
        for one in written:
            for other in written:
                if len(one) == len(other) and 2 * sum(a != b for a, b in zip(one, other)) <= len(one):
                    for at, (a, b) in enumerate(zip(one, other)):
                        # The last sign is often the kind of area, and that differs for other reasons.
                        if at < len(one) - 1 or a not in _KINDS_OF_AREA:
                            pairs[a][b] += one != other
    sure: dict[str, Counter] = defaultdict(Counter)
    for old, new in twins.values():
        for one in old:
            for other in new:
                if len(one) == len(other):
                    for a, b in zip(one, other):
                        sure[a][b] += 1
    first: dict[str, str] = {}

    def lead(sign: str) -> str:
        while first.get(sign, sign) != sign:
            sign = first[sign]
        return sign

    for a, others in pairs.items():
        for b, count in others.items():
            if a < b and count >= 2 and count >= 0.25 * max(others[a], pairs[b][b]):
                first[lead(b)] = lead(a)
    for a, others in sure.items():
        b, count = others.most_common(1)[0]
        if a != b and count > 0.5 * sum(others.values()):
            first[lead(b)] = lead(a)
    groups = defaultdict(set)
    for sign in list(first):
        groups[lead(sign)] |= {sign, lead(sign)}
    return sorted("".join(sorted(group)) for group in groups.values())


if __name__ == "__main__":
    sys.exit(main())
