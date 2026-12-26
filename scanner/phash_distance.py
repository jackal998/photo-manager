"""Pure pHash Hamming-distance helper.

Extracted so the tree renderer can recompute distances at render time
(#253) without importing scanner internals like ``scanner.dedup``.
Scanner-side near-duplicate classification still uses its own inline
``imagehash.hex_to_hash`` calls — sharing this helper would force
``dedup`` to import a sibling for one call.
"""
from __future__ import annotations


def hamming_distance(phash_a: str | None, phash_b: str | None) -> int | None:
    """Return pHash Hamming distance between two hex strings.

    Returns ``None`` when either input is missing/empty, when a hex string
    is malformed, or when the two are not of one size. ``None`` signals "fall
    back to whatever the caller stored elsewhere" rather than raising — the
    renderer must never crash on a bad row.

    The bits are counted here and not by imagehash: two arrays per call were a
    sixth of the time in which a list of 25,000 files opens.
    """
    if not phash_a or not phash_b or len(phash_a) != len(phash_b):
        return None
    try:
        return (int(phash_a, 16) ^ int(phash_b, 16)).bit_count()
    except ValueError:
        return None
