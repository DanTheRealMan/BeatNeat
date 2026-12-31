"""How much of the Library the saved facts of each tool cover (0.9.9).

The Library check-up counts what earlier checks saved: damage, fingerprints, identifications. A
file without such a fact has no finding, and that is no all-clear. Two numbers say so, per tool:

* ``unread``: the tool can't answer for the file. The last scan could not get at it, its check
  failed, or the saved verdict comes from an older version of the check.
* ``never``: the file is there and no check has looked at it yet.

The checks and repairs of the sound (0.9.10) also take the files that the last scan could not read:
these are often the damaged ones. For them only a file out of reach is unread without a verdict.

Only results of the quick check-up need these numbers. A tool's own check, on its page or in the
deep check, saves what it could not read itself.

One read of the inventory counts them all, and a second one, by index, the formats of the files
that no check gets at. No file is opened.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from typing import Any, Final, NamedTuple

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session
from sqlalchemy.sql.elements import ColumnElement

from beatneat.application.cover_facts import (
    FACTS_EXCLUDED_STATUSES,
    FACTS_TABLE,
    UNREADABLE_STATUSES,
    current_join_condition,
    library_scope,
)
from beatneat.audio.media import MP4_MEDIA_SUFFIXES
from beatneat.db.audit_currency_sql import outdated_audit_expression
from beatneat.db.inventory_scope import library_files
from beatneat.db.left_out_files import UNUSABLE_STATES, left_out_scope, left_out_sql
from beatneat.db.models import InventoryRecordModel
from beatneat.domain.audit_currency import AUDIT_VERSION
from beatneat.domain.pipeline import FingerprintState, IdentificationState, MetadataState


class Unchecked(NamedTuple):
    """How many files of the Library a tool's saved facts say nothing about."""

    unread: int = 0
    never: int = 0


# The files that some checks are about, by the end of the name.
_FORMATS: Final[Mapping[str, Sequence[str]]] = {
    "mp3": (".mp3",),
    "flac": (".flac",),
    "repairs": (".mp3", ".flac", *sorted(MP4_MEDIA_SUFFIXES)),
    "to_convert": (".wav", ".wave", ".shn"),
}
# Those that a repair of the sound fits: MP3, FLAC, and any file that Repair files takes.
_REPAIRED: Final = ("mp3", "flac", "repairs")
_NO_FINGERPRINT: Final = (
    FingerprintState.FAILED.value,
    FingerprintState.BLOCKED.value,
    FingerprintState.TOO_SHORT.value,
)
_IDENTIFIED: Final = (
    IdentificationState.IDENTIFIED.value,
    IdentificationState.AMBIGUOUS.value,
    IdentificationState.UNRESOLVED.value,
)
_NOT_IDENTIFIED: Final = (IdentificationState.FAILED.value, IdentificationState.BLOCKED.value)
_NOT_CHECKED: Final = "not_checked"


def _left_out(session: Session) -> tuple[ColumnElement[bool], ...]:
    """The files of the Library that no check gets at: the last scan could not reach or read
    them. One that a person deleted or moved is gone, and nothing is open about it."""

    return (left_out_sql(session).unread, *left_out_scope(session))


def _out_of_reach(session: Session) -> tuple[ColumnElement[bool], ...]:
    """Those of them that the scan could not reach: the checks of the sound can't either."""

    return (left_out_sql(session).unreachable, *left_out_scope(session))


def _heard(session: Session) -> list[ColumnElement[bool]]:
    """The files that the checks of the sound open: also those that the scan could not read, but
    none that it could not reach, which :func:`_out_of_reach` counts (0.9.10)."""

    return [*library_files(session), InventoryRecordModel.status != "missing"]


def _old_verdict() -> ColumnElement[bool]:
    """A verdict from an older version of the audit. Most files have today's version: they are
    left out before the long rule."""

    record = InventoryRecordModel
    return and_(
        or_(
            func.coalesce(record.audio_integrity_version, "") != AUDIT_VERSION,
            record.fingerprint_failure_kind.is_not(None),
        ),
        outdated_audit_expression(),
    )


def _not_fully_checked() -> ColumnElement[bool]:
    """The rows that one of the counts can be about. Most files of a Library have been through
    every check, and the counts pass over them."""

    record = InventoryRecordModel
    checked = {
        record.status: "ok",
        record.metadata_state: MetadataState.READ.value,
        record.fingerprint_state: FingerprintState.READY.value,
        record.identification_state: IdentificationState.IDENTIFIED.value,
        record.audio_integrity_version: AUDIT_VERSION,
    }
    return or_(
        *(column.is_distinct_from(state) for column, state in checked.items()),
        record.audio_integrity_state == _NOT_CHECKED,
        record.fingerprint_failure_kind.is_not(None),
    )


def unchecked_columns(session: Session) -> dict[str, ColumnElement[Any]]:
    """The counts by name, as aggregates for a query that reads the inventory anyway.
    :func:`count_formats` adds those of single formats."""

    return _columns(
        and_(*library_scope(session)),
        and_(*_left_out(session)),
        and_(*_heard(session)),
        and_(*_out_of_reach(session)),
    )


def _columns(
    scope: ColumnElement[bool],
    left: ColumnElement[bool],
    files: ColumnElement[bool],
    away: ColumnElement[bool],
) -> dict[str, ColumnElement[Any]]:
    """``scope``: the Library's files; ``left``: the files that no check gets at. ``files`` and
    ``away``: the same for the checks of the sound, which take what the scan could not read.

    SQLite tests the conditions of a FILTER in their order: the row's own state first, so the
    saved folders are compared only for the rows that matter to the count."""

    record = InventoryRecordModel
    fingerprint, identified = record.fingerprint_state, record.identification_state
    ready, known = FingerprintState.READY.value, IdentificationState.IDENTIFIED.value

    def count(*conditions: ColumnElement[bool]) -> ColumnElement[int]:
        return func.count(record.id).filter(*conditions)

    return {
        "tracks": count(scope),
        "left": count(left),
        "tags": count(record.metadata_state != MetadataState.READ.value, scope),
        "fingerprint_never": count(
            fingerprint != ready, fingerprint.not_in(_NO_FINGERPRINT), scope
        ),
        "fingerprint_unread": count(fingerprint != ready, fingerprint.in_(_NO_FINGERPRINT), scope),
        "identified_never": count(
            identified != known,
            identified.not_in(_IDENTIFIED),
            identified.not_in(_NOT_IDENTIFIED),
            scope,
        ),
        "identified_unread": count(identified != known, identified.in_(_NOT_IDENTIFIED), scope),
        "unresolved": count(identified == IdentificationState.UNRESOLVED.value, scope),
        "away": count(away),
        "audio_never": count(record.audio_integrity_state == _NOT_CHECKED, files),
        **{
            f"audio_never_{kind}": count(
                record.audio_integrity_state == _NOT_CHECKED, _named(_FORMATS[kind]), files
            )
            for kind in _REPAIRED
        },
        "audio_old": count(_old_verdict(), files),
        # Wrong file endings asks the same verdicts, of the files that it opens itself.
        "endings_never": count(record.audio_integrity_state == _NOT_CHECKED, scope),
        "endings_old": count(_old_verdict(), scope),
    }


def _named(suffixes: Sequence[str]) -> ColumnElement[bool]:
    name = func.lower(InventoryRecordModel.filename)
    return or_(*(name.like(f"%{suffix}") for suffix in suffixes))


def count_formats(session: Session, counts: dict[str, int]) -> None:
    """Add the formats of the files that no check gets at and of those with an old verdict.
    Each is read only where the Library has such files."""

    record = InventoryRecordModel
    wanted: dict[str, tuple[ColumnElement[bool], ...]] = {
        # The states first: they find the rows through the index on ``status``.
        "left": (record.status.in_(UNUSABLE_STATES), *_left_out(session)),
        "away": (record.status.in_(UNUSABLE_STATES), *_out_of_reach(session)),
        "audio_old": (_old_verdict(), *_heard(session)),
    }
    for name, conditions in wanted.items():
        parts = {
            f"{name}_{kind}": func.count(record.id).filter(_named(suffixes))
            for kind, suffixes in _FORMATS.items()
        }
        if not counts[name]:
            counts |= dict.fromkeys(parts, 0)
            continue
        row = session.execute(select(*parts.values()).where(*conditions)).one()
        counts |= {part: int(value) for part, value in zip(parts, row, strict=True)}


def read_unchecked_counts(session: Session, *, tracks: int | None = None) -> dict[str, int]:
    """All counts, read on their own, but ``covers_never``: the check-up knows how many tracks
    have no cover facts. ``tracks``: the size of the Library, when the caller knows it."""

    record = InventoryRecordModel
    if tracks is None:
        query = select(func.count(record.id)).where(*library_scope(session))
        tracks = int(session.scalar(query) or 0)
    # Every row is compared with the saved folders once, not once for each number.
    files, rule = record.status.not_in(("unavailable", "missing")), left_out_sql(session)
    scope = record.status.not_in(("unavailable", *FACTS_EXCLUDED_STATUSES))
    columns = _columns(scope, rule.unread, files, rule.unreachable)
    del columns["tracks"]
    counted = select(*columns.values()).where(_not_fully_checked(), *left_out_scope(session))
    row = session.execute(counted).one()
    counts = {name: int(value or 0) for name, value in zip(columns, row, strict=True)}
    counts["tracks"] = tracks
    count_formats(session, counts)
    counts["covers_unread"] = _unread_covers(session)
    return counts


def _unread_covers(session: Session) -> int:
    """The tracks whose tag or picture could not be read when their cover was looked at."""

    record, facts = InventoryRecordModel, FACTS_TABLE.c
    unreadable = facts.status.in_(UNREADABLE_STATUSES)
    if session.scalar(select(facts.inventory_record_id).where(unreadable).limit(1)) is None:
        return 0
    return int(
        session.scalar(
            select(func.count(record.id))
            .select_from(FACTS_TABLE)
            .join(record, current_join_condition(record))
            .where(unreadable, *library_scope(session))
        )
        or 0
    )


def unchecked_by_tool(counts: Mapping[str, int]) -> dict[str, Unchecked]:
    """Each tool's numbers from the counts."""

    left = counts["left"]
    covers = left + counts["covers_unread"]

    def audio(kind: str = "") -> Unchecked:
        return Unchecked(
            counts[f"away{kind}"] + counts[f"audio_old{kind}"], counts[f"audio_never{kind}"]
        )

    def tools(names: Iterable[str], unchecked: Unchecked) -> dict[str, Unchecked]:
        return dict.fromkeys(names, unchecked)

    return {
        "integrity": audio(),
        "content_mismatch": Unchecked(left + counts["endings_old"], counts["endings_never"]),
        **tools(("final_frames", "duration_header"), audio("_mp3")),
        "flac_rebuild": audio("_flac"),
        "repair_files": audio("_repairs"),
        "look_alikes": Unchecked(left + counts["fingerprint_unread"], counts["fingerprint_never"]),
        "research": Unchecked(left + counts["identified_unread"], counts["identified_never"]),
        "lossless": Unchecked(counts["left_to_convert"]),
        "genres": Unchecked(left + counts["tags"]),
        # Read cover facts counts the covers nobody read as its findings.
        "cover_facts": Unchecked(covers),
        "cover_only": Unchecked(covers, counts.get("covers_never", 0)),
    }


def library_is_empty(counts: Mapping[str, int]) -> bool:
    """No file to check, and none that a check could not get at."""

    return not (counts["tracks"] or counts["left"])


__all__ = [
    "Unchecked",
    "count_formats",
    "library_is_empty",
    "read_unchecked_counts",
    "unchecked_by_tool",
    "unchecked_columns",
]
