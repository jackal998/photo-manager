"""Named, switchable auto-select rules (PR-4a, PRD v2 §6 / §11 item 4).

Each rule id names one decision the engine makes about a duplicate row.
The owner can turn a rule off; the default set is the PRD's answer for
the owner's library. This module is pure data: it imports nothing from
``scanner`` so the scan, the route layer and the dialog share one shape.

Scope of the toggles (see ``docs/audits/auto-select-prd-2026-11/pr4-design.md``):

* B5 (burst) and B7 (screenshot) act at classify time in every mode.
* B3 and B4 only narrow the aggressive delete set.
* B6 is the one rule that adds a delete: a Live video follows its photo
  (see :mod:`core.services.live_photo`). With B6 off the set is v1's.

That a photo which is merely similar is never marked is no rule here: nothing can turn it
off (``auto_select._delete_blocker``). It was one, as B8.

``RULES_VERSION`` is written to the scan log so a later reader can tell
which rule set produced a scan.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping

# v3: B6 pairs by identifier and folder, not by file name.
# v4: B3 also covers the scanner's own "original" when the file that stays is the
# same picture (auto_select.identical_to_keeper).
# v5: a copy is marked only when a file with the same picture data stays
# (auto_select.doubt_unproven_copies).
# v6: two copies that equal each other and no file that stays: the better one stays and
# proves the other. What follows a JPEG picture counts one way (scanner.picture_digest).
# v7: a similar photo is never marked, whatever the settings say (B8 is no switch any more).
RULES_VERSION = "v7"
RULE_IDS: tuple[str, ...] = ("B3", "B4", "B5", "B6", "B7")
# Still sent by a page from before, and still in settings files. Accepted, and read by nobody.
RETIRED_RULE_IDS: tuple[str, ...] = ("B8",)


@dataclass(frozen=True)
class RuleToggles:
    """One on/off flag per rule id.

    ``b6`` is last and defaults to False, so a call that predates B6 keeps
    the legacy behaviour: an omitted flag can never add a delete.
    """

    b3: bool
    b4: bool
    b5: bool
    b7: bool
    b6: bool = False

    def to_dict(self) -> dict[str, bool]:
        """Return the uppercase-id mapping the API and settings file use."""
        return {
            "B3": self.b3,
            "B4": self.b4,
            "B5": self.b5,
            "B6": self.b6,
            "B7": self.b7,
        }

    @classmethod
    def from_mapping(cls, mapping: Mapping[str, object], base: "RuleToggles") -> "RuleToggles":
        """Merge a partial mapping over ``base``.

        Only strict booleans for known ids are honoured; anything else
        keeps the base value. Use this on validated input.
        """
        values = base.to_dict()
        for rule_id in RULE_IDS:
            candidate = mapping.get(rule_id)
            if isinstance(candidate, bool):
                values[rule_id] = candidate
        return cls(**{key.lower(): value for key, value in values.items()})


# PRD defaults for the owner's library. B7 is OFF since GROUPING "16" (owner
# ruling 2026-11-09 on blind round 2: matching screenshots of one app are one
# group, judged like photos). With B7 on, two PNGs group only as byte-identical
# or pixel-identical copies (GROUPING "12"); a non-identical PNG match is a hint.
DEFAULT_RULES = RuleToggles(b3=True, b4=True, b5=True, b7=False, b6=True)

# The rules before they had switches. ``best_copy_plan`` passes this explicitly.
LEGACY_RULES = RuleToggles(b3=True, b4=True, b5=True, b7=True, b6=False)


def resolve_rule_toggles(value: object) -> RuleToggles:
    """Resolve a stored value to toggles, reading it defensively.

    A non-mapping gives ``DEFAULT_RULES``. Per known id, only a strict
    bool wins; anything else takes the default. Unknown ids are ignored,
    so a bad settings file never breaks a scan.
    """
    if not isinstance(value, Mapping):
        return DEFAULT_RULES
    return RuleToggles.from_mapping(value, DEFAULT_RULES)


def describe_rules(rules: RuleToggles) -> str:
    """One scan-log line naming the rule version and each rule's state."""
    states = ", ".join(
        f"{rule_id} {'on' if flag else 'off'}" for rule_id, flag in rules.to_dict().items()
    )
    return f"Rules {RULES_VERSION}: {states}."


def validate_rule_toggles(value: object) -> None:
    """Raise ``ValueError`` unless ``value`` is a valid partial rule object.

    Used on write (PATCH and POST). A partial object is accepted.
    ``isinstance(v, bool)`` is strict, so ``1`` and ``"true"`` are refused.
    """
    if not isinstance(value, Mapping):
        raise ValueError("auto-select rules must be an object")
    for rule_id, flag in value.items():
        if rule_id not in RULE_IDS + RETIRED_RULE_IDS:
            raise ValueError(f"unknown auto-select rule id: {rule_id!r}")
        if not isinstance(flag, bool):
            raise ValueError(f"auto-select rule {rule_id} must be true or false")
