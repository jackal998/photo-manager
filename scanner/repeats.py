"""One file on the disk, one row in the list.

A file can be reached twice: two sources overlap, one source is written once as a
mapped drive and once as its network path, or a folder holds a junction to another
folder. Listed twice it would be its own exact copy, and one of the two rows would
be marked for delete: the only file there is.

Paths cannot settle this. Only the system knows which file a path leads to, and the
hash pass has already asked it while each file was open. A server may give each of its
shares a volume number of its own, so the volume does not count: two files with equal
bytes, file number and moment of creation are one.

The several names of one file (hard links) are one row too. As rows of their own each
would be the copy of the others, and seen by two paths all of them could be marked:
then no name is left, and the file is gone. Removing one of them frees no space.
"""
from __future__ import annotations

import os
from collections import defaultdict

from scanner.dedup import HashResult


def without_repeats(results: list[HashResult]) -> list[HashResult]:
    """``results`` with every file once, the first path to it wins.

    Only files with equal bytes are compared, so two files are never taken for one
    because a file system repeats its numbers."""
    alike: dict[str, list[int]] = defaultdict(list)
    for at, result in enumerate(results):
        alike[result.sha256].append(at)
    repeated: set[int] = set()
    for places in alike.values():
        if len(places) < 2:
            continue
        seen: set[object] = set()
        for at in places:
            identity = _identity(results[at])
            if identity in seen:
                repeated.add(at)
            seen.add(identity)
    return [result for at, result in enumerate(results) if at not in repeated]


def _identity(result: HashResult) -> object:
    """What is equal for two paths to one file, and for nothing else.

    Where the system gives no number, the name and the moment of creation decide: a
    copy left out of the list is not lost, a file listed twice can be."""
    path = result.record.path
    number, created = result.record.file_id or (0, 0)
    if number:
        return number, created
    return created or os.path.realpath(path), path.name.casefold()
