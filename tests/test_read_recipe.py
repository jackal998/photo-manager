"""What an earlier scan read is good only while a file is still read in the same way.

The real mistake: somebody improves how a photo is read or how two are compared, and on the
owner's computer nothing changes, because the old answers are used. No other test can see
that, for each of them starts without a memory.
"""
from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from infrastructure.read_files import SAME_PIXELS, SIMILARITY, SMALL_COPIES, ReadFile, ReadFiles
from scanner import read_recipe
from scanner.hasher import HASH_RECIPE_VERSION
from scanner.movie_notes import MOVIE_NOTES_RECIPE
from scanner.same_pixels import SAME_PIXELS_RECIPE
from scanner.similarity import SIMILARITY_RECIPE
from scanner.small_copy import SMALL_COPY_RECIPE

SCANNER = Path(read_recipe.__file__).parent
READS = (
    "exif", "facts", "grey_store", "hasher", "heif", "media", "media_extract", "movie_digest",
    "picture_digest", "thumb_store", "thumbnail", "written",
)
COMPARES = ("camera_moved", "similarity")

# (recipe, the code it stands for)
READ_BY = ("8", "c7d7516e30e53072")
COMPARED_BY = (1, "197d4bc6ae93c0d3")
MOVIE_NOTES_BY = (1, "aef65baf83a91491")
SMALL_COPY_BY = (1, "162e76a34f27efbd")
SAME_PIXELS_BY = (1, "00446ddddd19f19d")


def _code(names: tuple[str, ...]) -> str:
    """Without comments and empty lines."""
    lines = [
        line.strip()
        for name in names for line in (SCANNER / f"{name}.py").read_text(encoding="utf-8").splitlines()
    ]
    text = "\n".join(line for line in lines if line and not line.startswith("#"))
    return hashlib.sha256(text.encode()).hexdigest()[:16]


@pytest.mark.parametrize("constant, now, pinned", [
    ("HASH_RECIPE_VERSION (scanner/hasher.py)", (HASH_RECIPE_VERSION, _code(READS)), READ_BY),
    ("SIMILARITY_RECIPE (scanner/similarity.py)", (SIMILARITY_RECIPE, _code(COMPARES)), COMPARED_BY),
    ("MOVIE_NOTES_RECIPE (scanner/movie_notes.py)", (MOVIE_NOTES_RECIPE, _code(("movie_notes",))), MOVIE_NOTES_BY),
    ("SMALL_COPY_RECIPE (scanner/small_copy.py)", (SMALL_COPY_RECIPE, _code(("small_copy",))), SMALL_COPY_BY),
    ("SAME_PIXELS_RECIPE (scanner/same_pixels.py)", (SAME_PIXELS_RECIPE, _code(("picture_digest", "same_pixels"))),
     SAME_PIXELS_BY),
], ids=["reading", "comparing", "notes of videos", "smaller copies", "same pixels"])
def test_code_that_changes_an_answer_comes_with_a_new_recipe(constant, now, pinned):
    assert now == pinned, (
        f"This code has changed. If any file can give another answer now, count up {constant}: the next scan "
        f"then does that work again. If none can, leave it. Then write {now} here."
    )


@pytest.mark.parametrize("table", [SIMILARITY, SMALL_COPIES, SAME_PIXELS])
def test_numbers_of_another_way_to_compare_are_not_used(tmp_path, monkeypatch, table):
    monkeypatch.setenv("PHOTO_MANAGER_DATA_DIR", str(tmp_path))
    memory = ReadFiles(read_recipe.read_recipe())
    memory.keep_numbers({("a", "b"): 88}, 1, table)
    assert memory.numbers(1, table) == {("a", "b"): 88}
    assert memory.numbers(2, table) == {}


def test_another_way_to_find_smaller_copies_leaves_the_percentages_alone(tmp_path, monkeypatch):
    monkeypatch.setenv("PHOTO_MANAGER_DATA_DIR", str(tmp_path))
    memory = ReadFiles(read_recipe.read_recipe())
    memory.keep_numbers({("a", "b"): 88}, 1, SIMILARITY)
    memory.keep_numbers({("a", "b"): 1}, 2, SMALL_COPIES)
    assert memory.numbers(1, SIMILARITY) == {("a", "b"): 88}


@pytest.mark.parametrize("name, value", [
    ("PIL.__version__", "99.0"), ("pillow_heif.libheif_version", lambda: "99.0"), ("HASH_RECIPE_VERSION", "99"),
])
def test_an_update_of_a_decoder_forgets_what_the_old_one_read(tmp_path, monkeypatch, name, value):
    monkeypatch.setenv("PHOTO_MANAGER_DATA_DIR", str(tmp_path))
    before = ReadFiles(read_recipe.read_recipe())
    assert before.keep([ReadFile("a.jpg", "stamp", "jpeg", "{}", "{}", None, None)])
    assert len(list(before.find({"a.jpg": "stamp"}))) == 1

    monkeypatch.setattr(f"scanner.read_recipe.{name}", value)

    assert list(ReadFiles(read_recipe.read_recipe()).find({"a.jpg": "stamp"})) == []
