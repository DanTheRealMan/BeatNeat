"""Field write policies (0.8.37 part RP).

A collector who curates some fields (a genre, a composer, the year of a personal compilation) sets
a standing policy per managed field once, instead of choosing Keep current on every proposal. The
policies (settings ``field_policy_<field>``) are:

* **propose** (*Propose changes*, the default and today's behaviour): research proposes a new
  value and every route writes it as before;
* **fill_if_empty** (*Fill only if empty*): a value is written only where the file has none (a junk
  genre such as "BadMusic" counts as none, ruling dm); a value the file has is kept;
* **strong_evidence_only** (*Strong evidence only*): a value is changed only with strong evidence:
  a certain recording match (``domain/pipeline.ConfidenceBand.CERTAIN``) for the identity fields
  (title, artist, composer) and, for the release fields (album, date, genre, producer, publisher),
  a certain release match too; a reviewer's own value is strong evidence;
* **never_change** (*Never change*): the file's value is kept, whatever is proposed.

:func:`decide` applies them to one proposal: each field whose value would change and whose policy
forbids the change is **kept** (Review says "kept by your field policy"). Two rules keep an album
whole:

* an album the policy keeps keeps its date too (the proposal's date belongs to the album it
  proposed): the date is kept *with the album*;
* an album change whose date the policy keeps is a **hold**: the track waits for Review, never a
  half-written album (the new album with the old album's date and original-date frames).

``FieldPolicies.reviewer_values`` (``field_policy_reviewer_values``) says whether a value the
reviewer typed is exempt (the default) or covered too. Pure functions; no I/O.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any, Final, Literal

type Policy = Literal["propose", "fill_if_empty", "strong_evidence_only", "never_change"]

FIELDS: Final[tuple[str, ...]] = (
    "title",
    "artist",
    "album",
    "date",
    "genre",
    "composer",
    "producer",
    "publisher",
)
POLICIES: Final[tuple[Policy, ...]] = (
    "propose",
    "fill_if_empty",
    "strong_evidence_only",
    "never_change",
)
IDENTITY_FIELDS: Final = frozenset({"title", "artist", "composer"})
RELEASE_FIELDS: Final = frozenset({"album", "date", "genre", "producer", "publisher"})
FIELD_LABELS: Final[Mapping[str, str]] = {
    "title": "Title",
    "artist": "Artist",
    "album": "Album",
    "date": "Date",
    "genre": "Genre",
    "composer": "Composer",
    "producer": "Producer",
    "publisher": "Publisher",
}
POLICY_LABELS: Final[Mapping[str, str]] = {
    "propose": "Propose changes",
    "fill_if_empty": "Fill only if empty",
    "strong_evidence_only": "Strong evidence only",
    "never_change": "Never change",
}
# What Review, the plans and the refusals say about a kept field.
KEPT_TEXT: Final = "kept by your field policy"
# The confidence a strong match needs (``domain/pipeline``'s CERTAIN bands).
CERTAIN_RECORDING_SCORE: Final = 0.95
CERTAIN_RELEASE_SCORE: Final = 0.48
SETTING_PREFIX: Final = "field_policy_"
HOLD_REASON: Final = "field_policy_hold"


def setting_key(name: str) -> str:
    """The setting that holds one field's policy ("field_policy_date")."""

    return f"{SETTING_PREFIX}{name}"


def _display(value: str | None) -> str:
    return " ".join((value or "").split()).casefold()


def _plain_differs(current: str | None, proposed: str | None) -> bool:
    return _display(current) != _display(proposed)


def allows_analyzed_field_write(
    policy: Policy, *, current: str | None, proposed: str | None, strong: bool
) -> bool:
    """Decide one measured BPM or initial key from the analyzer's confidence decision."""

    if not _display(proposed) or not _plain_differs(current, proposed):
        return False
    if policy == "fill_if_empty":
        return not _display(current)
    if policy == "strong_evidence_only":
        return strong is True
    return policy == "propose"


@dataclass(frozen=True, slots=True)
class FieldPolicies:
    """Every field's policy and whether reviewer values are covered."""

    policies: Mapping[str, str] = field(default_factory=dict)
    reviewer_values: Literal["exempt", "apply"] = "exempt"

    @classmethod
    def from_settings(cls, settings: Any) -> FieldPolicies:
        values = {
            name: str(getattr(settings, setting_key(name), "propose") or "propose")
            for name in FIELDS
        }
        reviewer = getattr(settings, "field_policy_reviewer_values", "exempt")
        return cls(values, "apply" if reviewer == "apply" else "exempt")

    def policy(self, name: str) -> str:
        value = self.policies.get(name, "propose")
        return value if value in POLICIES else "propose"

    @property
    def active(self) -> bool:
        """Some field has a policy other than Propose changes."""

        return any(self.policy(name) != "propose" for name in FIELDS)

    def covers(self, *, reviewer: bool) -> bool:
        """Whether the policies apply to a proposal (a reviewer's own values under ``exempt``
        are not covered)."""

        return self.active and not (reviewer and self.reviewer_values == "exempt")


@dataclass(frozen=True, slots=True)
class Evidence:
    """How strong a proposal's evidence is: its recording and release confidence, and whether
    the values are the reviewer's own."""

    recording_score: float | None = None
    release_score: float | None = None
    reviewer: bool = False

    def strong(self, name: str) -> bool:
        if self.reviewer:
            return True
        recording = self.recording_score is not None and (
            self.recording_score >= CERTAIN_RECORDING_SCORE
        )
        if name in IDENTITY_FIELDS:
            return recording
        return (
            recording
            and self.release_score is not None
            and self.release_score >= CERTAIN_RELEASE_SCORE
        )


@dataclass(frozen=True, slots=True)
class Kept:
    """One field the policy keeps at the file's value."""

    name: str
    policy: str
    current: str | None
    proposed: str | None
    # "policy" (the field's own policy) or "album" (kept with the album the policy keeps).
    because: Literal["policy", "album"] = "policy"

    @property
    def text(self) -> str:
        """ "Date kept by your field policy (Never change)"."""

        label = FIELD_LABELS.get(self.name, self.name.capitalize())
        if self.because == "album":
            return f"{label} {KEPT_TEXT} (kept with the album)"
        return f"{label} {KEPT_TEXT} ({POLICY_LABELS.get(self.policy, self.policy)})"

    def document(self) -> dict[str, Any]:
        return {
            "field": self.name,
            "policy": self.policy,
            "current": self.current,
            "proposed": self.proposed,
            "because": self.because,
            "text": self.text,
        }


@dataclass(frozen=True, slots=True)
class PolicyDecision:
    """What the policies do to one proposal: the fields kept, and a hold (plain words) when the
    proposal cannot be written without breaking an album."""

    kept: tuple[Kept, ...] = ()
    hold: str | None = None

    @property
    def kept_fields(self) -> frozenset[str]:
        return frozenset(item.name for item in self.kept)

    @property
    def summary(self) -> str:
        parts = [item.text for item in self.kept]
        if self.hold:
            parts.append(self.hold)
        return "; ".join(parts)

    def document(self) -> dict[str, Any]:
        return {
            "kept": [item.document() for item in self.kept],
            "hold": self.hold,
            "hold_reason": HOLD_REASON if self.hold else None,
        }


NO_DECISION: Final = PolicyDecision()


def _empty(name: str, value: str | None, is_junk_genre: Callable[[str], bool] | None) -> bool:
    if value is None or not value.strip():
        return True
    return bool(name == "genre" and is_junk_genre is not None and is_junk_genre(value))


def hold_text(policy: str) -> str:
    """Why an album change waits when the date is kept."""

    return (
        f"Held: your field policy keeps the date ({POLICY_LABELS.get(policy, policy)}) and the "
        "proposal moves the track to another album, so it waits for Review instead of a "
        "half-written album"
    )


def decide(
    policies: FieldPolicies,
    current: Mapping[str, str | None],
    proposed: Mapping[str, str | None],
    evidence: Evidence,
    *,
    differs: Callable[[str | None, str | None], bool] = _plain_differs,
    is_junk_genre: Callable[[str], bool] | None = None,
    display_only: Callable[[str | None, str | None], bool] = lambda before, after: (
        (before or "").casefold() == (after or "").casefold()
    ),
    companions: bool = True,
) -> PolicyDecision:
    """The policies applied to one proposal (see the module). ``current`` and ``proposed`` map
    field names to the file's value and the value the proposal would write (the effective value:
    a field the proposal leaves alone carries the current one). ``companions`` False leaves out
    the date kept with a kept album (an Apply checks each written field on its own)."""

    if not policies.covers(reviewer=evidence.reviewer):
        return NO_DECISION
    kept: list[Kept] = []
    for name in FIELDS:
        policy = policies.policy(name)
        if policy == "propose" or name not in proposed:
            continue
        before, after = current.get(name), proposed.get(name)
        if not differs(before, after):
            continue
        if policy == "never_change":
            keep = True
        elif policy == "fill_if_empty":
            keep = not _empty(name, before, is_junk_genre)
        else:
            keep = not evidence.strong(name)
        if keep:
            kept.append(Kept(name, policy, before, after))
    names = {item.name for item in kept}
    album_changes = (
        "album" in proposed
        and differs(current.get("album"), proposed.get("album"))
        and not display_only(current.get("album"), proposed.get("album"))
    )
    if (
        companions
        and "album" in names
        and "date" not in names
        and "date" in proposed
        and differs(current.get("date"), proposed.get("date"))
    ):
        kept.append(
            Kept(
                "date",
                policies.policy("album"),
                current.get("date"),
                proposed.get("date"),
                "album",
            )
        )
        names.add("date")
    hold = (
        hold_text(policies.policy("date"))
        if "date" in names and album_changes and "album" not in names
        else None
    )
    return PolicyDecision(tuple(kept), hold)


def kept_values(
    decision: PolicyDecision, values: Mapping[str, str | None]
) -> dict[str, str | None]:
    """``values`` with each kept field set back to the file's value."""

    result = dict(values)
    for item in decision.kept:
        result[item.name] = item.current
    return result


__all__ = [
    "CERTAIN_RECORDING_SCORE",
    "CERTAIN_RELEASE_SCORE",
    "FIELDS",
    "FIELD_LABELS",
    "HOLD_REASON",
    "IDENTITY_FIELDS",
    "KEPT_TEXT",
    "NO_DECISION",
    "POLICIES",
    "POLICY_LABELS",
    "RELEASE_FIELDS",
    "Evidence",
    "FieldPolicies",
    "Kept",
    "PolicyDecision",
    "decide",
    "hold_text",
    "kept_values",
    "setting_key",
]
