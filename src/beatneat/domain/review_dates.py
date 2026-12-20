"""The release date a researched proposal would write."""

import re
from collections.abc import Iterable
from datetime import date, datetime
from functools import lru_cache
from typing import Literal, NamedTuple

from beatneat.domain.curation_rules_0796 import date_parts

RELEASE_DATE_EVIDENCE_KIND = "original_release_date"
RELEASE_DATE_EVIDENCE_PREFIX = "Original release dated "
FINER_FILE_DATE_NOTE = "Kept the file's more precise date."
type ReviewDateDefault = Literal["proposed", "file"]
DEFAULT_REVIEW_DATE_CHOICE: ReviewDateDefault = "proposed"
_DATE = re.compile(r"([1-9][0-9]{3})(?:-([0-9]{2})(?:-([0-9]{2}))?)?(.*)")


@lru_cache(maxsize=4096)
def _canonical_date(value: str | None) -> tuple[int, ...] | None:
    """Read ISO precision, including tag timestamps and zero placeholders."""
    match = _DATE.fullmatch(value or "")
    if match is None or value is None:
        return None
    year, month, day, suffix = match.groups()
    if month is not None and not 0 <= int(month) <= 12:
        return None
    if day not in {None, "00"}:
        if month in {None, "00"}:
            return None
        try:
            date(int(year), int(month), int(day))
        except ValueError:
            return None
    if suffix:
        if day in {None, "00"} or suffix[0] not in {"T", " "}:
            return None
        try:
            datetime.fromisoformat(value)
        except ValueError:
            return None
    return date_parts(value)


def conflicting_same_year_dates(
    current: str | None, evidence_dates: Iterable[str | None]
) -> tuple[str, ...]:
    """Distinct other dates that disagree with the file at a shared precision."""
    own = _canonical_date(current)
    if own is None:
        return ()
    conflicts = set()
    for evidence in evidence_dates:
        parts = _canonical_date(evidence)
        if evidence is not None and parts is not None and own[0] == parts[0]:
            shared = min(len(own), len(parts))
            if own[:shared] != parts[:shared]:
                conflicts.add(evidence)
    return tuple(sorted(conflicts))


def review_date_choices(
    current: str | None,
    proposed: str | None,
    evidence_dates: Iterable[str | None] = (),
) -> tuple[str, ...]:
    """Offer the file date first when the proposed year has conflicting evidence."""
    own, source = _canonical_date(current), _canonical_date(proposed)
    if current is None or own is None or source is None or own[0] != source[0]:
        return ()
    conflicts = conflicting_same_year_dates(current, (proposed, *evidence_dates))
    return (current, *conflicts) if conflicts else ()


class ManualReviewDate(NamedTuple):
    proposed: str | None
    choices: tuple[str, ...] = ()


def _dates_agree(left: tuple[int, ...], right: tuple[int, ...]) -> bool:
    shared = min(len(left), len(right))
    return left[:shared] == right[:shared]


@lru_cache(maxsize=8192)
def manual_review_date(
    current: str | None,
    proposed: str | None,
    evidence_dates: tuple[str | None, ...] = (),
) -> ManualReviewDate:
    """Show the most precise agreeing evidence and retain any finer, agreeing file date."""
    if proposed is None:
        return ManualReviewDate(current)
    own, primary = _canonical_date(current), _canonical_date(proposed)
    if primary is None:
        return ManualReviewDate(proposed)
    refined = primary
    if evidence_dates and len(primary) < 3:
        agreeing = {
            value: parts
            for value in evidence_dates
            if value is not None
            and (parts := _canonical_date(value)) is not None
            and _dates_agree(primary, parts)
        }
        # When the evidence branches into different dates, only use a supported precision
        # on which the dates still agree.
        for value, parts in sorted(agreeing.items(), key=lambda entry: (-len(entry[1]), entry[0])):
            if len(parts) > len(primary) and all(
                _dates_agree(parts, other) for other in agreeing.values()
            ):
                proposed, refined = value, parts
                break
    if current is None or own is None:
        return ManualReviewDate(proposed)
    conflicts = conflicting_same_year_dates(current, evidence_dates) if evidence_dates else ()
    if not _dates_agree(own, refined):
        return ManualReviewDate(
            proposed, (current, proposed, *(value for value in conflicts if value != proposed))
        )
    if own[: len(refined)] == refined:
        return ManualReviewDate(current)
    if conflicts and current != proposed:
        return ManualReviewDate(proposed, (current, proposed, *conflicts))
    return ManualReviewDate(proposed)


def default_review_date_choice() -> ReviewDateDefault:
    return DEFAULT_REVIEW_DATE_CHOICE


def review_date_confirmation(count: int) -> str:
    if not count:
        return ""
    source = "the file's date" if default_review_date_choice() == "file" else "the proposed date"
    changes = "1 proposal has" if count == 1 else f"{count:,} proposals have"
    return f"{changes} a different date. Approval uses {source}."


def default_manual_review_date(
    current: str | None, compared: ManualReviewDate
) -> tuple[str | None, bool]:
    """Return the date and whether the starting choice explicitly keeps the file's date."""
    keep = bool(compared.choices) and default_review_date_choice() == "file"
    return (current if keep else compared.proposed), keep


def review_date_evidence_needed(proposed: str | None) -> bool:
    """An original date with reduced precision can be refined from its evidence."""
    parts = _canonical_date(proposed)
    return parts is not None and len(parts) < 3


def keep_finer_date(
    current: str | None,
    proposed: str | None,
    evidence_dates: Iterable[str | None] = (),
) -> str | None:
    """Keep file precision and leave a same-year conflict to the reviewer."""
    if current is None or proposed is None:
        return proposed
    own, source = _canonical_date(current), _canonical_date(proposed)
    if own is None or source is None:
        return proposed
    if review_date_choices(current, proposed, evidence_dates):
        return current
    if own[: len(source)] == source and (
        len(own) > len(source)
        or current.endswith("-00")
        or (len(current) > 10 and len(proposed) <= 10)
    ):
        return current
    return proposed


def legacy_approved_date(current: str | None, approved: str | None) -> str | None:
    """Keep a fuller file date when an older approval recorded only its year."""
    if approved is not None and _DATE.fullmatch(approved) and len(approved) == 4:
        return keep_finer_date(current, approved)
    return approved


LEGACY_YEAR_REAPPROVAL = (
    "Approved before 0.8.65 with the year only; approve again to keep the file's fuller date."
)


def release_date_evidence_values(
    evidence: Iterable[tuple[str, str]],
) -> tuple[str, ...]:
    """Read the typed original-date evidence without guessing dates from prose."""
    values: set[str] = set()
    for kind, summary in evidence:
        if kind == RELEASE_DATE_EVIDENCE_KIND and summary.startswith(RELEASE_DATE_EVIDENCE_PREFIX):
            value = summary.removeprefix(RELEASE_DATE_EVIDENCE_PREFIX).removesuffix(".")
            if _canonical_date(value) is not None:
                values.add(value)
    return tuple(sorted(values))
