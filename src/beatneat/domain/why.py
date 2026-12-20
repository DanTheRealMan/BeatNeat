"""The structured "why" of a Review proposal (0.8.x, part W).

Every candidate a provider proposes carries one sentence, ``query_summary``: the engine's own
technical account, assembled from fragments ("... v1" rule phrases, "... policy v1" capability
stamps, "(original-album verification v18)", "Human review remains required."). Review used to
show it as one paragraph. ``WhyDocument`` is the same account as structure, so Review can show it
in sections (the "Why this proposal" area) and the API, MCP and CLI can read it:

* ``facts`` and ``verdict``: what is proposed (song, artist, album, date) and one or two plain
  sentences answering "why this?", with the names marked bold;
* ``song_match`` and ``album_choice``: the two meters (how sure the song match is, how settled
  the album choice is);
* ``steps``: one step per decided value, in order of precedence (song, album, date, names,
  track ...): the value, the deciding rule (a stable id and its plain name), who won over whom
  (``precedence``: kept and overruled sources), the sources it overruled and the checks it passed;
* ``sources``: every source used with its verdict (agrees, disagrees, used, none, leads,
  compared);
* ``rules_checked``: the rules that ran but changed nothing, grouped;
* ``review``: why Review is required (each reason in plain words), or that it is not;
* ``notes``: anything the mapping did not recognise, in plain words with codes and versions
  removed ("Other notes");
* ``versions``: the engine and rule versions, which the panel hides and the evidence drawer and
  "Copy as text" show.

``origin`` says where a document came from: ``recorded`` when the engine stored it beside the
sentence as it proposed the candidate (``identification_candidates.why_json``, migration 0087),
``mapped`` when it was read from an older candidate's sentence. Everything a person reads is plain
language: no rule code ("(ruling df)", "(cl)"), no bare version ("v1"), no snake_case
identifier. Rule ids are stable identifiers for programs and never shown.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Final, Literal

WHY_SCHEMA: Final = 1

WhyOrigin = Literal["recorded", "mapped"]
SourceVerdict = Literal["agrees", "disagrees", "used", "none", "leads", "compared"]
SOURCE_VERDICTS: Final[tuple[str, ...]] = (
    "agrees",
    "disagrees",
    "used",
    "none",
    "leads",
    "compared",
)
# The fields a step decides, in order of precedence: the song's identity first, then where it
# belongs, when, under which names and at which position.
STEP_FIELDS: Final[tuple[str, ...]] = (
    "source",
    "song",
    "album",
    "date",
    "names",
    "track",
    "genre",
)
STEP_LABELS: Final[Mapping[str, str]] = {
    "source": "Source",
    "song": "Song",
    "album": "Album",
    "date": "Date",
    "names": "Names",
    "track": "Track",
    "genre": "Genre",
}
# The groups of "Rules checked" (rules that ran but changed nothing), in display order.
RULE_GROUP_LABELS: Final[Mapping[str, str]] = {
    "identity": "Identifying the song",
    "album": "Choosing the album",
    "date": "Dates",
    "names": "Names and credits",
    "track": "Track position",
    "sources": "Sources",
    "engine": "Engine",
}


@dataclass(frozen=True, slots=True)
class WhyRuleRef:
    """A rule by its stable id (for programs) and its plain name (for people)."""

    id: str
    name: str
    group: str = "album"


@dataclass(frozen=True, slots=True)
class WhyPrecedence:
    """One chip of a step's precedence: a source that was kept or overruled."""

    label: str
    kept: bool


@dataclass(frozen=True, slots=True)
class WhyStep:
    """One decided value: what it is, which rule decided it, over whom, and its checks."""

    field: str
    value: str
    decided_by: WhyRuleRef
    detail: str | None = None
    detail_is_path: bool = False
    changed: bool = False
    precedence: tuple[WhyPrecedence, ...] = ()
    checks: tuple[WhyRuleRef, ...] = ()

    @property
    def label(self) -> str:
        return STEP_LABELS.get(self.field, self.field.title())

    @property
    def overruled(self) -> tuple[str, ...]:
        """The sources this value won over (the struck-through chips)."""

        return tuple(chip.label for chip in self.precedence if not chip.kept)


@dataclass(frozen=True, slots=True)
class WhySource:
    """One source of evidence and its verdict on the proposal."""

    id: str
    name: str
    detail: str
    verdict: SourceVerdict
    # Presentation hints from the winning detail only. None marks supplied text, even when
    # a note or a file name happens to read exactly like a built-in description.
    detail_kind: str | None = field(
        default="", kw_only=True, compare=False, repr=False, metadata={"serialize": False}
    )
    detail_value: str = field(
        default="", kw_only=True, compare=False, repr=False, metadata={"serialize": False}
    )

    @property
    def disagrees(self) -> bool:
        return self.verdict == "disagrees"


@dataclass(frozen=True, slots=True)
class WhyReviewReason:
    """One reason the proposal waits for a person, in plain words."""

    text: str
    rule: WhyRuleRef | None = None
    listen: bool = False
    # The recorded basename for the reader's sentence. Never recover it by parsing prose.
    file_name: str | None = field(
        default=None, repr=False, compare=False, kw_only=True, metadata={"serialize": False}
    )


@dataclass(frozen=True, slots=True)
class WhyReview:
    """Whether Review is required, and why (no reason: the engine gave none beyond the rule
    that every proposal is reviewed)."""

    required: bool = True
    reasons: tuple[WhyReviewReason, ...] = ()

    @property
    def listen(self) -> bool:
        return any(reason.listen for reason in self.reasons)


@dataclass(frozen=True, slots=True)
class WhyMeter:
    """One meter: its label, the value shown, how full the bar is (0-100) and a word."""

    label: str
    value: str
    percent: int
    word: str


@dataclass(frozen=True, slots=True)
class WhyRuleGroup:
    """Rules of one group that ran but changed nothing."""

    group: str
    rules: tuple[WhyRuleRef, ...]

    @property
    def label(self) -> str:
        return RULE_GROUP_LABELS.get(self.group, self.group.title())


@dataclass(frozen=True, slots=True)
class WhyVersion:
    """One engine or rule version (shown only in the evidence drawer and Copy as text)."""

    name: str
    version: str


@dataclass(frozen=True, slots=True)
class WhySegment:
    """A piece of the verdict sentence; ``bold`` marks a name (song, album, date)."""

    text: str
    bold: bool = False


@dataclass(frozen=True, slots=True)
class WhyConfidence:
    """Display inputs for one explanation, kept out of the saved Why and API documents."""

    text: str
    name: str
    percent: int
    supports: tuple[str, ...]
    contradicts: tuple[str, ...]
    reason: str
    threshold: int
    before: int | None


@dataclass(frozen=True, slots=True)
class WhyWording:
    """Inputs retained while rendering a current record, outside the stored and API formats."""

    sentences: tuple[str, ...]
    catalogs: str | None
    edition: str | None
    disc: int | None
    discs: int | None
    track: int | None
    tracks: int | None
    file_date: str | None
    written: str | None
    supplied: date | None
    fields: int
    cleared: int


@dataclass(frozen=True, slots=True)
class WhyDocument:
    """The structured why of one proposal (see the module docstring)."""

    kind: str
    provider: str
    verdict: tuple[WhySegment, ...]
    song_match: WhyMeter
    album_choice: WhyMeter
    origin: WhyOrigin = "mapped"
    schema: int = WHY_SCHEMA
    facts: Mapping[str, str] = field(default_factory=dict)
    steps: tuple[WhyStep, ...] = ()
    sources: tuple[WhySource, ...] = ()
    rules_checked: tuple[WhyRuleGroup, ...] = ()
    review: WhyReview = field(default_factory=WhyReview)
    notes: tuple[str, ...] = ()
    versions: tuple[WhyVersion, ...] = ()
    # 0.8.37 part AC2: the evidence confidence in plain words, one sentence per field (its
    # value, the independent kinds of evidence behind it, why it is or is not confident).
    confidence: tuple[str, ...] = ()
    confidence_details: tuple[WhyConfidence, ...] = field(
        default=(), repr=False, compare=False, metadata={"serialize": False}
    )
    wording: WhyWording | None = field(
        default=None, repr=False, compare=False, metadata={"serialize": False}
    )

    @property
    def verdict_text(self) -> str:
        return "".join(segment.text for segment in self.verdict)

    @property
    def disagreeing_sources(self) -> int:
        return sum(1 for source in self.sources if source.disagrees)

    @property
    def rules_checked_count(self) -> int:
        return sum(len(group.rules) for group in self.rules_checked)

    @property
    def mapped_fully(self) -> bool:
        """Every fragment of the engine's sentence was recognised (no "Other notes")."""

        return not self.notes

    def with_origin(self, origin: WhyOrigin) -> WhyDocument:
        return WhyDocument(
            kind=self.kind,
            provider=self.provider,
            verdict=self.verdict,
            song_match=self.song_match,
            album_choice=self.album_choice,
            origin=origin,
            schema=self.schema,
            facts=self.facts,
            steps=self.steps,
            sources=self.sources,
            rules_checked=self.rules_checked,
            review=self.review,
            notes=self.notes,
            versions=self.versions,
            # 0.8.37 (part AC2): the evidence confidence stays with the document.
            confidence=self.confidence,
            confidence_details=self.confidence_details,
            wording=self.wording,
        )

    # -- JSON -------------------------------------------------------------------------------

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "origin": self.origin,
            "kind": self.kind,
            "provider": self.provider,
            "facts": dict(self.facts),
            "verdict": [{"text": s.text, "bold": s.bold} for s in self.verdict],
            "verdict_text": self.verdict_text,
            "meters": {
                "song_match": _meter_dict(self.song_match),
                "album_choice": _meter_dict(self.album_choice),
            },
            "steps": [
                {
                    "field": step.field,
                    "label": step.label,
                    "value": step.value,
                    "detail": step.detail,
                    "detail_is_path": step.detail_is_path,
                    "changed": step.changed,
                    "decided_by": _rule_dict(step.decided_by),
                    "precedence": [
                        {"label": chip.label, "kept": chip.kept} for chip in step.precedence
                    ],
                    "overruled": list(step.overruled),
                    "checks": [_rule_dict(check) for check in step.checks],
                }
                for step in self.steps
            ],
            "sources": [
                {
                    "id": source.id,
                    "name": source.name,
                    "detail": source.detail,
                    "verdict": source.verdict,
                }
                for source in self.sources
            ],
            "rules_checked": [
                {
                    "group": group.group,
                    "label": group.label,
                    "rules": [_rule_dict(rule) for rule in group.rules],
                }
                for group in self.rules_checked
            ],
            "review": {
                "required": self.review.required,
                "listen": self.review.listen,
                "reasons": [
                    {
                        "text": reason.text,
                        "listen": reason.listen,
                        "rule": None if reason.rule is None else _rule_dict(reason.rule),
                    }
                    for reason in self.review.reasons
                ],
            },
            "notes": list(self.notes),
            "versions": [{"name": v.name, "version": v.version} for v in self.versions],
        }

    def to_json(self, *, compact: bool = False) -> str:
        """The document as JSON; ``compact`` (what the database stores) leaves out what
        ``from_dict`` derives again (labels, the verdict's text, the overruled list) and empty
        parts."""

        data = self.to_dict()
        if compact:
            data = _compact(data)
        return json.dumps(data, ensure_ascii=False, separators=(",", ":"))

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> WhyDocument:
        """Rebuild a document; raises ``ValueError`` when it is malformed."""

        try:
            if int(data["schema"]) != WHY_SCHEMA:
                raise ValueError("Unsupported why document schema.")
            meters = data["meters"]
            origin = str(data.get("origin", "recorded"))
            if origin not in {"recorded", "mapped"}:
                raise ValueError("Unknown why document origin.")
            return cls(
                schema=WHY_SCHEMA,
                origin="recorded" if origin == "recorded" else "mapped",
                kind=str(data["kind"]),
                provider=str(data["provider"]),
                facts={str(k): str(v) for k, v in dict(data.get("facts", {})).items()},
                verdict=tuple(
                    WhySegment(str(item["text"]), bool(item.get("bold", False)))
                    for item in data["verdict"]
                ),
                song_match=_meter(meters["song_match"]),
                album_choice=_meter(meters["album_choice"]),
                steps=tuple(
                    WhyStep(
                        field=str(item["field"]),
                        value=str(item["value"]),
                        decided_by=_rule(item["decided_by"]),
                        detail=None if item.get("detail") is None else str(item["detail"]),
                        detail_is_path=bool(item.get("detail_is_path", False)),
                        changed=bool(item.get("changed", False)),
                        precedence=tuple(
                            WhyPrecedence(str(chip["label"]), bool(chip.get("kept", False)))
                            for chip in item.get("precedence", ())
                        ),
                        checks=tuple(_rule(check) for check in item.get("checks", ())),
                    )
                    for item in data.get("steps", ())
                ),
                sources=tuple(
                    WhySource(
                        id=str(item["id"]),
                        name=str(item["name"]),
                        detail=str(item.get("detail", "")),
                        verdict=_verdict(item["verdict"]),
                    )
                    for item in data.get("sources", ())
                ),
                rules_checked=tuple(
                    WhyRuleGroup(
                        group=str(item["group"]),
                        rules=tuple(_rule(rule) for rule in item.get("rules", ())),
                    )
                    for item in data.get("rules_checked", ())
                ),
                review=WhyReview(
                    required=bool(data.get("review", {}).get("required", True)),
                    reasons=tuple(
                        WhyReviewReason(
                            text=str(item["text"]),
                            listen=bool(item.get("listen", False)),
                            rule=None if item.get("rule") is None else _rule(item["rule"]),
                        )
                        for item in data.get("review", {}).get("reasons", ())
                    ),
                ),
                notes=tuple(str(note) for note in data.get("notes", ())),
                versions=tuple(
                    WhyVersion(str(item["name"]), str(item["version"]))
                    for item in data.get("versions", ())
                ),
            )
        except (KeyError, TypeError, AttributeError) as exc:
            raise ValueError("Malformed why document.") from exc

    @classmethod
    def from_json(cls, text: str) -> WhyDocument:
        try:
            data = json.loads(text)
        except (TypeError, json.JSONDecodeError) as exc:
            raise ValueError("Malformed why document.") from exc
        if not isinstance(data, dict):
            raise ValueError("Malformed why document.")
        return cls.from_dict(data)


_DERIVED_KEYS: Final = frozenset({"verdict_text", "label", "overruled", "listen_any"})


def _compact(value: Any, key: str | None = None) -> Any:
    """``value`` without derived keys, empty lists, empty strings, nulls or false flags."""

    if isinstance(value, dict):
        result: dict[str, Any] = {}
        for item_key, item in value.items():
            if (item_key in _DERIVED_KEYS and item_key != "label") or (
                item_key == "label" and key in {"steps", "rules_checked"}
            ):
                continue
            compacted = _compact(item, item_key)
            if compacted in (None, "", [], {}, False) and item_key not in {
                "required",
                "percent",
                "schema",
                "text",
                "value",
                "word",
            }:
                continue
            result[item_key] = compacted
        return result
    if isinstance(value, list):
        return [_compact(item, key) for item in value]
    return value


def _meter_dict(meter: WhyMeter) -> dict[str, Any]:
    return {
        "label": meter.label,
        "value": meter.value,
        "percent": meter.percent,
        "word": meter.word,
    }


def _meter(data: Mapping[str, Any]) -> WhyMeter:
    percent = int(data["percent"])
    return WhyMeter(
        label=str(data["label"]),
        value=str(data["value"]),
        percent=max(0, min(100, percent)),
        word=str(data.get("word", "")),
    )


def _rule_dict(rule: WhyRuleRef) -> dict[str, str]:
    return {"id": rule.id, "name": rule.name, "group": rule.group}


def _rule(data: Mapping[str, Any]) -> WhyRuleRef:
    return WhyRuleRef(
        id=str(data["id"]), name=str(data["name"]), group=str(data.get("group", "album"))
    )


def _verdict(value: object) -> SourceVerdict:
    text = str(value)
    if text == "agrees":
        return "agrees"
    if text == "disagrees":
        return "disagrees"
    if text == "used":
        return "used"
    if text == "none":
        return "none"
    if text == "leads":
        return "leads"
    if text == "compared":
        return "compared"
    raise ValueError("Unknown source verdict.")


# -- plain words -----------------------------------------------------------------------------

# A lettered rule code in running text ("(cl)", "(ruling df)", "ruling bw"), a bare version
# ("v1", "v18"), and the engine's internal identifiers ("identity_conflict_fingerprint",
# "library.stale_frames.rewrite").
# A ruling code is one letter, or two whose first is a to d ("v", "cf", "dt"); "ruling on" is
# ordinary text. The forms: "(ruling df)", "(ruling at: the year …)", "per ruling dh", "by
# ruling bw", "ruling (aq):".
_CODE: Final = r"\(?[a-d]?[a-z]\)?(?![A-Za-z])"
_RULING_CODE: Final = re.compile(rf"\s*\(\s*ruling\s+{_CODE}\s*\)")
_RULING_OPENING: Final = re.compile(rf"\(\s*ruling\s+{_CODE}\s*[:;,]\s*")
_RULING_MENTION: Final = re.compile(
    rf"(?:\b(?:per|by|under|see|owner)\s+)?\bruling\s+{_CODE}\s*[:;,]?\s*"
)
_LETTER_CODE: Final = re.compile(r"(?<![A-Za-z(])\([a-d]?[a-z]\)\s*")
_BARE_VERSION: Final = re.compile(r"\s*\bv\d+\b")
_DOTTED_IDENTIFIER: Final = re.compile(r"\b[a-z][a-z0-9]*(?:\.[a-z][a-z0-9_]*)+\b")
_SNAKE_IDENTIFIER: Final = re.compile(r"\b[a-z][a-z0-9]*(?:_[a-z0-9]+)+\b")
_LEADING_IDENTIFIER: Final = re.compile(r"^\s*[a-z][a-z0-9]*(?:_[a-z0-9]+)+\s*:\s*")
_UUID: Final = re.compile(
    r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.IGNORECASE
)
_SPACES: Final = re.compile(r"\s+")
_EMPTY_PARENS: Final = re.compile(r"\(\s*[;,]?\s*\)")
_DANGLING_SEPARATOR: Final = re.compile(r"[;,]\s*\)")


def plain_words(text: str) -> str:
    """``text`` without rule codes, bare versions or internal identifiers, tidied.

    "identity_conflict_fingerprint: the AcoustID top match names another act's recording than the
    tags; hold for a listen v1" becomes "The AcoustID top match names another act's recording than
    the tags; hold for a listen".
    """

    value = _LEADING_IDENTIFIER.sub("", text)
    value = _RULING_CODE.sub("", value)
    value = _RULING_OPENING.sub("(", value)
    value = _RULING_MENTION.sub("", value)
    value = _LETTER_CODE.sub("", value)
    value = _BARE_VERSION.sub("", value)
    value = _UUID.sub("", value)
    value = _DOTTED_IDENTIFIER.sub("", value)
    value = _SNAKE_IDENTIFIER.sub(lambda match: match.group(0).replace("_", " "), value)
    value = _DANGLING_SEPARATOR.sub(")", value)
    value = _EMPTY_PARENS.sub("", value)
    value = _SPACES.sub(" ", value).strip(" ;,:")
    value = value.replace(" ,", ",").replace(" ;", ";").replace("( ", "(").replace(" )", ")")
    if value and value[0].islower():
        value = value[0].upper() + value[1:]
    return value


# What a person must never read (the guard Review's tests run over everything it renders).
FORBIDDEN_DISPLAY_PATTERNS: Final[tuple[tuple[str, re.Pattern[str]], ...]] = (
    ("rule code", re.compile(rf"\bruling\s+{_CODE}")),
    ("rule code", re.compile(r"(?<![A-Za-z(])\([a-d]?[a-z]\)")),
    ("bare version", re.compile(r"\bv\d+\b")),
    ("identifier", re.compile(r"\b[a-z][a-z0-9]*(?:_[a-z0-9]+)+\b")),
)


def forbidden_display_tokens(text: str) -> list[str]:
    """The rule codes, bare versions and snake_case identifiers in ``text`` ("kind: token")."""

    found: list[str] = []
    for kind, pattern in FORBIDDEN_DISPLAY_PATTERNS:
        found.extend(f"{kind}: {match.group(0)}" for match in pattern.finditer(text))
    return found


def display_texts(document: WhyDocument) -> Iterable[str]:
    """Every string of ``document`` the panel can show (the guard checks them all).

    Versions are not among them: the panel hides them (the evidence drawer shows them in words).
    A step's path detail is the user's own data and is left out of the identifier check.
    """

    yield document.verdict_text
    for meter in (document.song_match, document.album_choice):
        yield from (meter.label, meter.value, meter.word)
    for step in document.steps:
        yield step.label
        yield step.value
        if step.detail and not step.detail_is_path:
            yield step.detail
        yield step.decided_by.name
        yield from (chip.label for chip in step.precedence)
        yield from (check.name for check in step.checks)
    for source in document.sources:
        yield from (source.name, source.detail, source.verdict)
    for group in document.rules_checked:
        yield group.label
        yield from (rule.name for rule in group.rules)
    for reason in document.review.reasons:
        yield reason.text
    yield from document.notes


__all__ = [
    "FORBIDDEN_DISPLAY_PATTERNS",
    "RULE_GROUP_LABELS",
    "SOURCE_VERDICTS",
    "STEP_FIELDS",
    "STEP_LABELS",
    "WHY_SCHEMA",
    "SourceVerdict",
    "WhyDocument",
    "WhyMeter",
    "WhyOrigin",
    "WhyPrecedence",
    "WhyReview",
    "WhyReviewReason",
    "WhyRuleGroup",
    "WhyRuleRef",
    "WhySegment",
    "WhySource",
    "WhyStep",
    "WhyVersion",
    "display_texts",
    "forbidden_display_tokens",
    "plain_words",
]
