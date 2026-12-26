"""Do two files that look the same come from two presses of the shutter?

A date alone cannot say so. Tools shift it to another time zone, services write the
moment of saving into it, and people correct it. All of that moves whole seconds. The
part below a second stands in a field of its own, which a camera fills and a copy
keeps as it is or loses. So two such parts of one camera that differ are two shots,
and equal ones prove nothing. In doubt the answer is no: a true copy is never called
another shot because of a wrong date.
"""
from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from scanner.dedup import HashResult


# No camera writes more. A longer field is damaged, and int() refuses very long text.
_MAX_DIGITS = 20


def is_other_shot(a: HashResult, b: HashResult) -> bool:
    """True when both files name one camera and a capture time, and the times differ
    below a second. The same bytes, or the same fingerprint of everything but metadata,
    prove one shot whatever the times say."""
    if a.sha256 == b.sha256 or a.exif_date is None or b.exif_date is None:
        return False
    if not a.camera or a.camera != b.camera:
        return False
    if a.picture_digest and b.picture_digest and a.picture_digest.content == b.picture_digest.content:
        return False
    return differ_below_a_second(a.subsec, b.subsec)


def differ_below_a_second(one: str | None, other: str | None) -> bool:
    """False for two spellings of one sub-second part: rounded or cut to fewer digits,
    without its zeros, or lost. Only zeros count as lost."""
    if not one or not other or not (one + other).isdecimal():
        return False
    if max(len(one), len(other)) > _MAX_DIGITS:
        return False
    bare = one.strip("0"), other.strip("0")
    if not all(bare) or bare[0] == bare[1]:
        return False
    digits = max(len(one), len(other))
    gap = abs(int(one.ljust(digits, "0")) - int(other.ljust(digits, "0")))
    return gap > 10 ** (digits - min(len(one), len(other)))
