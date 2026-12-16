"""What a plugin's check, source and report send back besides proposals, checked strictly.

Plugin API 1.0 (plugins that propose, phase 4). Each output is read strictly, like a proposal
(``domain/plugin_proposals``): unknown entries, wrong types and values past their limits refuse
that output, the refusal is counted and journaled with the host's own words, and nothing of it
is shown.

* A **finding** (a check's): one track of the batch, ``attention`` or ``info``, a summary of at
  most 200 characters and an optional detail of at most 2,000, optionally naming the field it is
  about. At most five a track.
* A piece of **evidence** (a source's): one track, the field it is about (a field Review
  shows), whether it supports or conflicts with what the track holds, a weight from 0 to 1 that
  is shown and never scored, a summary of at most 300 characters and an optional link on a host
  the plugin declares and was granted. A source that could not find out sends none: a failure is
  "no evidence", never a conflict.
* A **report page** (a report's ``finish``): a title, at most 30 columns, rows of plain cells
  (text of at most 500 characters, whole or decimal numbers, or nothing) and up to 20 summary
  lines; ``more`` asks the host to call ``finish`` again for the next page. The host holds a
  report to 100,000 rows and 20 MB in all.
* A contribution's **options** (``validate_options``): only the options its manifest declares,
  each of its type and within its range, choices or length; the others take their defaults.

Everything here is pure.
"""

from __future__ import annotations

import math
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final, Literal

from beatneat.domain.plugin_manifest import (
    PROPOSABLE_FIELDS,
    PluginContribution,
    PluginManifestError,
    shown_text,
)
from beatneat.domain.plugin_proposals import PluginProposalRefused

MAX_FINDINGS_PER_TRACK: Final = 5
MAX_FINDING_SUMMARY: Final = 200
MAX_FINDING_DETAIL: Final = 2_000
MAX_EVIDENCE_SUMMARY: Final = 300
MAX_EVIDENCE_PER_TRACK: Final = 10
MAX_REPORT_COLUMNS: Final = 30
MAX_REPORT_ROWS: Final = 100_000
MAX_REPORT_BYTES: Final = 20 * 1024 * 1024
MAX_REPORT_CELL: Final = 500
MAX_REPORT_SUMMARY_LINES: Final = 20
MAX_REPORT_TITLE: Final = 80
MAX_COLUMN_NAME: Final = 60
MAX_URL_LENGTH: Final = 2_000
FindingLevel = Literal["attention", "info"]
Cell = str | int | float | None


@dataclass(frozen=True, slots=True)
class PluginFinding:
    """One checked finding for one track of a batch."""

    track: str
    level: FindingLevel
    summary: str
    detail: str | None = None
    field: str | None = None

    def document(self) -> dict[str, Any]:
        return {
            "track": self.track,
            "level": self.level,
            "summary": self.summary,
            **({"detail": self.detail} if self.detail else {}),
            **({"field": self.field} if self.field else {}),
        }


@dataclass(frozen=True, slots=True)
class PluginSourceEvidence:
    """One checked piece of a source's evidence for one track: shown, never scored."""

    track: str
    field: str
    supports: bool
    weight: float
    summary: str
    url: str | None = None

    def document(self) -> dict[str, Any]:
        return {
            "track": self.track,
            "field": self.field,
            "supports": self.supports,
            "weight": self.weight,
            "summary": self.summary,
            **({"url": self.url} if self.url else {}),
        }


@dataclass(frozen=True, slots=True)
class ReportPage:
    """One checked page of a report."""

    title: str
    columns: tuple[str, ...]
    rows: tuple[tuple[Cell, ...], ...]
    summary: tuple[str, ...]
    more: bool


def _only(document: Mapping[str, Any], allowed: set[str], what: str) -> None:
    if any(key not in allowed for key in document):
        raise PluginProposalRefused(f"{what} holds entries this version does not read.")


def _text(value: object, what: str, limit: int) -> str:
    try:
        return shown_text(value, what, limit)
    except PluginManifestError as exc:
        raise PluginProposalRefused(str(exc)) from exc


def _track(document: Mapping[str, Any], tracks: Collection[str], what: str) -> str:
    track = document.get("track")
    if not isinstance(track, str) or track not in tracks:
        raise PluginProposalRefused(f"{what} names a track this batch did not send.")
    return track


def _field(value: object, what: str, *, required: bool) -> str | None:
    if value is None and not required:
        return None
    if not isinstance(value, str) or value not in PROPOSABLE_FIELDS:
        raise PluginProposalRefused(f"{what} names a field Review does not show.")
    return value


def finding_from_document(document: object, *, tracks: Collection[str]) -> PluginFinding:
    """A finding, read strictly, for one of the batch's ``tracks`` (run references)."""

    if not isinstance(document, Mapping):
        raise PluginProposalRefused("A finding is an object.")
    _only(document, {"track", "level", "summary", "detail", "field"}, "A finding")
    track = _track(document, tracks, "A finding")
    level = document.get("level")
    if level not in ("attention", "info"):
        raise PluginProposalRefused("A finding's level is attention or info.")
    detail = document.get("detail")
    return PluginFinding(
        track=track,
        level="attention" if level == "attention" else "info",
        summary=_text(document.get("summary"), "A finding's summary", MAX_FINDING_SUMMARY),
        detail=None if detail is None else _text(detail, "A finding's detail", MAX_FINDING_DETAIL),
        field=_field(document.get("field"), "A finding", required=False),
    )


def evidence_from_document(
    document: object, *, tracks: Collection[str], hosts: Collection[str]
) -> PluginSourceEvidence:
    """A source's evidence, read strictly; a link only on one of ``hosts``."""

    from urllib.parse import urlsplit

    if not isinstance(document, Mapping):
        raise PluginProposalRefused("An evidence item is an object.")
    _only(document, {"track", "field", "supports", "weight", "summary", "url"}, "An evidence item")
    track = _track(document, tracks, "An evidence item")
    field = _field(document.get("field"), "An evidence item", required=True)
    supports = document.get("supports")
    if not isinstance(supports, bool):
        raise PluginProposalRefused("An evidence item says whether it supports, true or false.")
    weight = document.get("weight")
    if (
        isinstance(weight, bool)
        or not isinstance(weight, int | float)
        or not math.isfinite(float(weight))
        or not 0.0 <= float(weight) <= 1.0
    ):
        raise PluginProposalRefused("An evidence item's weight is a number from 0 to 1.")
    url = document.get("url")
    if url is not None:
        if not isinstance(url, str) or len(url) > MAX_URL_LENGTH or " " in url:
            raise PluginProposalRefused("An evidence link is too long or holds spaces.")
        parts = urlsplit(url)
        host = (parts.hostname or "").casefold()
        if parts.scheme != "https" or not host or parts.username or parts.port:
            raise PluginProposalRefused("An evidence link is an https:// address without a port.")
        if host not in {item.casefold() for item in hosts}:
            raise PluginProposalRefused("An evidence link names a host the plugin may not reach.")
    return PluginSourceEvidence(
        track=track,
        field=str(field),
        supports=supports,
        weight=float(weight),
        summary=_text(document.get("summary"), "An evidence summary", MAX_EVIDENCE_SUMMARY),
        url=url,
    )


def _cell(value: object) -> Cell:
    if value is None or (isinstance(value, int) and not isinstance(value, bool)):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise PluginProposalRefused("A report cell is a finite number.")
        return value
    if isinstance(value, str):
        if len(value) > MAX_REPORT_CELL:
            raise PluginProposalRefused("A report cell holds at most 500 characters.")
        if any(ord(character) < 32 and character not in "\t" for character in value):
            raise PluginProposalRefused("A report cell holds control characters.")
        return value
    raise PluginProposalRefused("A report cell is text, a number or nothing.")


def report_page_from_document(document: object) -> ReportPage:
    """One report page, read strictly."""

    if not isinstance(document, Mapping):
        raise PluginProposalRefused("A report is an object.")
    _only(document, {"title", "columns", "rows", "summary", "more"}, "A report")
    columns = document.get("columns")
    if not isinstance(columns, list) or not 1 <= len(columns) <= MAX_REPORT_COLUMNS:
        raise PluginProposalRefused("A report has between 1 and 30 columns.")
    names = tuple(_text(name, "A report column", MAX_COLUMN_NAME) for name in columns)
    rows = document.get("rows", [])
    if not isinstance(rows, list) or len(rows) > MAX_REPORT_ROWS:
        raise PluginProposalRefused("A report's rows are a list.")
    checked: list[tuple[Cell, ...]] = []
    for row in rows:
        if not isinstance(row, list) or len(row) != len(names):
            raise PluginProposalRefused("Each report row has one cell per column.")
        checked.append(tuple(_cell(value) for value in row))
    summary = document.get("summary", [])
    if not isinstance(summary, list) or len(summary) > MAX_REPORT_SUMMARY_LINES:
        raise PluginProposalRefused("A report has at most 20 summary lines.")
    more = document.get("more", False)
    if not isinstance(more, bool):
        raise PluginProposalRefused("A report's more is true or false.")
    return ReportPage(
        title=_text(document.get("title"), "A report's title", MAX_REPORT_TITLE),
        columns=names,
        rows=tuple(checked),
        summary=tuple(_text(line, "A report's summary line", 200) for line in summary),
        more=more,
    )


def validate_options(
    contribution: PluginContribution, given: Mapping[str, Any] | None
) -> dict[str, Any]:
    """The contribution's options: each declared one, of its type and within its limits, the
    rest at their defaults; an undeclared option or a wrong value refuses them all."""

    values = dict(given or {})
    declared = {option.key: option for option in contribution.options}
    unknown = sorted(key for key in values if key not in declared)
    if unknown:
        raise PluginManifestError(f"This contribution has no option {', '.join(unknown)}.")
    chosen: dict[str, Any] = {}
    for key, option in declared.items():
        value = values.get(key, option.default)
        if option.type == "boolean":
            if not isinstance(value, bool):
                raise PluginManifestError(f"{option.name} is on or off.")
        elif option.type == "integer":
            low = option.minimum if option.minimum is not None else -(10**9)
            high = option.maximum if option.maximum is not None else 10**9
            if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
                raise PluginManifestError(f"{option.name} is a whole number from {low} to {high}.")
        elif option.type == "choice":
            if value not in option.choices:
                raise PluginManifestError(f"{option.name} is one of its choices.")
        else:
            limit = option.max_length or 200
            if not isinstance(value, str) or len(value) > limit:
                raise PluginManifestError(f"{option.name} is text of at most {limit} characters.")
        chosen[key] = value
    return chosen


def per_track_limited[T: (PluginFinding, PluginSourceEvidence)](
    items: Sequence[T], limit: int
) -> tuple[tuple[T, ...], int]:
    """At most ``limit`` items per track (in the order sent), and how many were left out."""

    kept: list[T] = []
    counts: dict[str, int] = {}
    left = 0
    for item in items:
        counts[item.track] = counts.get(item.track, 0) + 1
        if counts[item.track] > limit:
            left += 1
            continue
        kept.append(item)
    return tuple(kept), left


__all__ = [
    "MAX_EVIDENCE_PER_TRACK",
    "MAX_FINDINGS_PER_TRACK",
    "MAX_REPORT_BYTES",
    "MAX_REPORT_COLUMNS",
    "MAX_REPORT_ROWS",
    "Cell",
    "PluginFinding",
    "PluginSourceEvidence",
    "ReportPage",
    "evidence_from_document",
    "finding_from_document",
    "per_track_limited",
    "report_page_from_document",
    "validate_options",
]
