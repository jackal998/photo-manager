"""What a scan learned about a file, as text and back, without losing anything."""
from __future__ import annotations

import dataclasses
from datetime import datetime
from pathlib import Path

from scanner.facts import Fingerprint

# In the ``metadata`` of a dataclass field that says nothing about what is in the file.
NO_FACT = {"is_fact": False}


class FactCodec:
    """Turns values into what JSON can hold. ``classes`` are the dataclasses to expect."""

    def __init__(self, *classes: type) -> None:
        self._classes = {c.__name__: c for c in classes}

    def fields(self) -> dict[str, list[str]]:
        """Text that was written with other fields must not be read: a field added since
        would silently be empty."""
        return {name: _facts_of(c) for name, c in self._classes.items()}

    def plain(self, value: object) -> object:
        """``value`` as JSON can hold it; everything but text, numbers and lists is named."""
        if value is None or isinstance(value, (bool, int, float, str)):
            return value
        if isinstance(value, list):
            return [self.plain(v) for v in value]
        if isinstance(value, datetime):
            return {"datetime": value.isoformat()}
        if isinstance(value, Path):
            return {"path": str(value)}
        if isinstance(value, bytes):
            return {"bytes": value.hex()}
        if isinstance(value, Fingerprint):
            return {"fingerprint": [self.plain(v) for v in value]}
        if isinstance(value, tuple):
            return {"tuple": [self.plain(v) for v in value]}
        if isinstance(value, (set, frozenset)):
            return {type(value).__name__: [self.plain(v) for v in sorted(value, key=repr)]}
        if isinstance(value, dict):
            return {"dict": [[self.plain(k), self.plain(v)] for k, v in value.items()]}
        if type(value) in self._classes.values():
            return {type(value).__name__: {n: self.plain(getattr(value, n)) for n in _facts_of(type(value))}}
        raise TypeError(f"a fact of type {type(value).__name__} cannot be kept")

    def real(self, value: object) -> object:
        """The opposite of :meth:`plain`."""
        if isinstance(value, list):
            return [self.real(v) for v in value]
        if not isinstance(value, dict):
            return value
        ((kind, content),) = value.items()
        if kind in self._classes:
            return self._classes[kind](**{name: self.real(v) for name, v in content.items()})
        if kind == "fingerprint":
            return Fingerprint(*map(self.real, content))
        if kind == "dict":
            return {self.real(key): self.real(value) for key, value in content}
        if kind in _MANY:
            return _MANY[kind](map(self.real, content))
        return _ONE[kind](content)


_ONE = {"datetime": datetime.fromisoformat, "path": Path, "bytes": bytes.fromhex}
_MANY = {"tuple": tuple, "set": set, "frozenset": frozenset}


def _facts_of(a_class: type) -> list[str]:
    return [f.name for f in dataclasses.fields(a_class) if f.metadata.get("is_fact", True)]
