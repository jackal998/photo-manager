"""Static probe: every t('web.…') call-site key in the frontend exists in en.yml.

A typo like ``t('web.toolbar.scann', 'Scan')`` silently renders the English
fallback forever — and renders English even in a zh_TW session, because the
typo'd key is in neither catalog. No runtime test catches it (the UI still
"works" in English), so the i18n is silently broken for that string with zero
signal (peer review A4).

This regex probe collects every ``web.*`` key referenced via ``t(...)`` /
``translate(...)`` in ``frontend/src`` and asserts each resolves in the English
catalog, so a typo fails CI instead of shipping a silently-untranslated string.
It runs in the layer-1 pytest suite (no Node/Playwright needed).

The second probe goes the other way: every key of the catalog is read somewhere.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import yaml

_REPO = Path(__file__).resolve().parents[1]
_FRONTEND_SRC = _REPO / "frontend" / "src"
_EN_YML = _REPO / "translations" / "en.yml"

# Matches t('web.x.y', ...) / translate('web.x.y', ...) — and the double-quote
# and multi-line-call variants — capturing the first string argument. \s* spans
# the newline + indentation in wrapped calls (re.DOTALL not needed: \s matches \n).
_CALLSITE_RE = re.compile(r"""\b(?:t|translate)\(\s*['"](web\.[A-Za-z0-9_.]+)['"]""")


def _flatten(data: Any, prefix: str = "") -> dict[str, str]:
    out: dict[str, str] = {}
    if not isinstance(data, dict):
        return out
    for raw_key, value in data.items():
        full = f"{prefix}.{raw_key}" if prefix else str(raw_key)
        if isinstance(value, dict):
            out.update(_flatten(value, full))
        else:
            out[full] = "" if value is None else str(value)
    return out


def _en_web_keys() -> set[str]:
    raw = yaml.safe_load(_EN_YML.read_text(encoding="utf-8")) or {}
    if isinstance(raw, dict):
        raw.pop("_meta", None)
    return {k for k in _flatten(raw) if k.startswith("web.")}


def _callsite_keys() -> dict[str, list[str]]:
    """Map each referenced web.* key -> the source files that reference it."""
    found: dict[str, list[str]] = {}
    for path in _FRONTEND_SRC.rglob("*.ts*"):
        name = path.name
        if name.endswith(".test.ts") or name.endswith(".test.tsx"):
            continue
        text = path.read_text(encoding="utf-8")
        for key in _CALLSITE_RE.findall(text):
            found.setdefault(key, []).append(str(path.relative_to(_REPO)))
    return found


def test_every_web_callsite_key_exists_in_en_catalog() -> None:
    catalog = _en_web_keys()
    callsites = _callsite_keys()
    # If this fires, the regex or the frontend path drifted — the probe would
    # otherwise pass vacuously and stop guarding anything.
    assert callsites, "probe found no t('web.…') call-sites — regex or path drift"
    missing = {k: v for k, v in callsites.items() if k not in catalog}
    assert not missing, (
        "t('web.…') keys referenced in the frontend but absent from "
        f"translations/en.yml (typo or missing catalog entry): {missing}"
    )

# ---------------------------------------------------------------------------
# The other way round: every key of the catalog is read somewhere.
# ---------------------------------------------------------------------------

# A comment, or a quoted text, in which the marks of a comment mean nothing.
_COMMENT_RE = re.compile(
    r"""(?P<text>(["'`])(?:\\.|(?!\2)[^\\\n])*\2)|/\*[\s\S]*?\*/|(?<!:)//[^\n]*"""
)
# The name in `{"web.x.y": "text"}`: the tables of English texts repeat the catalog,
# and that reads nothing.
_TABLE_NAME_RE = re.compile(r"""(?<=[{,])(\s*)(["'])web\.[\w.]+\2:""")
_QUOTED_RE = re.compile(r"""(["'`])([\w.]+)\1""")
_NAME_RE = re.compile(r"\b(\w+)\??:")
# `web.x.${part}_y`, and the same as a Python f-string.
_BUILT_RE = re.compile(r"""(?:`|\bf["'])([\w.]+(?:[\w.]|\$?\{[^{}`]*\})*)["'`]""")
_HOLE_RE = re.compile(r"\$?\{[^{}`]*\}")


def _without_comments(text: str) -> str:
    return _COMMENT_RE.sub(lambda found: found["text"] or " ", text)


def _production_sources() -> list[str]:
    texts = [
        _without_comments(path.read_text(encoding="utf-8"))
        for path in _FRONTEND_SRC.rglob("*.ts*")
        if ".test." not in path.name
    ]
    for folder in ("app", "core", "infrastructure", "scanner"):
        # A backtick in Python is only in comments.
        texts += [
            path.read_text(encoding="utf-8").replace("`", " ")
            for path in (_REPO / folder).rglob("*.py")
        ]
    return texts


class _Read:
    """What the sources can ask for: whole keys, and keys put together from parts."""

    def __init__(self, sources: list[str]) -> None:
        sources = [_TABLE_NAME_RE.sub(" ", text) for text in sources]
        self._words = {word for text in sources for _, word in _QUOTED_RE.findall(text)}
        self._words |= {name for text in sources for name in _NAME_RE.findall(text)}
        self._built = {
            tuple(_HOLE_RE.split(built))
            for text in sources
            for built in _BUILT_RE.findall(text)
            if _HOLE_RE.search(built)
        }

    def has(self, key: str) -> bool:
        return key in self._words or any(self._fits(parts, key) for parts in self._built)

    def _fits(self, parts: tuple[str, ...], key: str) -> bool:
        """The fixed parts are in the key, and what is between them is read as well: without
        that, one `web.decide.${key}` would cover whatever is below web.decide."""
        if not key.startswith(parts[0]):
            return False
        rest = key[len(parts[0]):]
        if len(parts) == 1:
            return rest == ""
        return any(
            self._fits(parts[1:], rest[len(hole):]) and (hole == "" or self.has(hole))
            for hole in (rest[:end] for end in range(len(rest) + 1))
        )


def test_the_ways_to_name_a_key_are_understood() -> None:
    """Real failure mode: a key that is in use looks unread, and somebody deletes it."""
    sources = [
        """<input accept="image/*" /> t("web.after.star"); /* t("web.in.comment") */
        const root = "//nas/x"; t("web.after.slashes"); // t("web.in.comment")
        t(one?"web.either":"web.or"); t(a ? "web.first" : b ? "web.second" : "web.third");
        t(`web.built.${kind}_text`); const kind = is ? "this" : "that";
        const ENGLISH = {"web.only.english": "x", "web.only.too": "y"};""",
    ]
    read = _Read([_without_comments(text) for text in sources])
    used = ["web.after.star", "web.after.slashes", "web.either", "web.or", "web.first",
            "web.second", "web.third", "web.built.this_text", "web.built.that_text"]
    assert [key for key in used if not read.has(key)] == []
    unread = ["web.in.comment", "web.only.english", "web.only.too", "web.built.other_text"]
    assert [key for key in unread if read.has(key)] == []


def test_every_key_of_the_catalog_is_read_somewhere() -> None:
    """Real failure mode: a screen goes, its texts stay, and they are translated and
    reviewed for nobody (some 290 texts of the desktop app stayed that way)."""
    read = _Read(_production_sources())
    raw = yaml.safe_load(_EN_YML.read_text(encoding="utf-8"))
    raw.pop("_meta")
    unread = [key for key in _flatten(raw) if not read.has(key)]
    assert not unread, (
        f"nothing seems to read these keys of translations/en.yml: {unread}\n"
        "Understood are a whole key in quotes and a key built in one template, such as "
        "`web.x.${part}_y`, whose parts stand in quotes or as a name somewhere. Search for the "
        "key before you remove it. If it is in use, do not remove it: write it in one of these "
        "ways, or teach this test the new one."
    )
