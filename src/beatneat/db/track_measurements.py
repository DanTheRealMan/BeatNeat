"""Each track's current tempo and key or mood measurement outcome (0.8.64, migration 0170).

A batch measurement (``automation/tempo_key_batch``, ``automation/mood_batch``) records here, in
the transaction that saves its checkpoint, what it found for each track: ``measured`` with the
measured BPM and opening key (tempo and key), or why it measured nothing (``held_by_policy``,
``insufficient_signal``, ``too_short_or_unknown``...). A row exists only while the inventory
record still has the size and modification time it was measured at (database triggers), so it is
always current. The schedule selects open work (:func:`unmeasured`),
Home counts measured and unresolved tracks (:func:`progress`), and the
Genre explorer and the mood playlist rules read the measured tempo and key
(:func:`measured_tempo_key`).

The decoder evidence is independent of those values. A complete rejection or abstention
postpones another unattended attempt on the same file and rule, while an interruption stays
open. A person can still try again. The run's checkpoints and both projections use one
transaction, with a path, size and modification-time check before either projection changes.

Nothing here reads a media file, and nothing here is a write authority.
"""

from __future__ import annotations

import json
import os
from collections.abc import Iterable, Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final, Literal

from sqlalchemy import ColumnElement, and_, case, exists, false, func, literal, or_, select, text
from sqlalchemy.orm import Session

from beatneat.audio.formats import SUPPORTED_MEDIA_SUFFIXES
from beatneat.audio.measurement_windows import DECODER_RULE, DecoderWindow
from beatneat.audio.musical_tags import musical_tag_write_format
from beatneat.db.inventory_scope import (
    MISSING_FROM_SCAN_REASON,
    UNREACHABLE_AT_SCAN_REASON,
    normalize_path,
)
from beatneat.db.left_out_files import left_out_scope
from beatneat.db.models import (
    InventoryRecordModel,
    MeasurementDecoderEvidenceModel,
    TrackMeasurementModel,
    TrackMoodObservationModel,
)

type MeasurementKind = Literal["tempo_key", "mood"]

TEMPO_KEY: Final = "tempo_key"
TEMPO_KEY_ALGORITHM_VERSION: Final = 2
MOOD: Final = "mood"
KINDS: Final[tuple[MeasurementKind, ...]] = ("tempo_key", "mood")
# These do not replace a measurement. The separate decoder evidence decides whether to retry.
RETRY_OUTCOMES: Final = frozenset(
    {
        "source_changed",
        "read_failed",
        "cancelled",
        "decode_failed",
        "tag_read_failed",
        "unavailable",
    }
)
_MAX_OUTCOME: Final = 32
_MAX_KEY: Final = 16


@dataclass(frozen=True, slots=True)
class MeasurementOutcome:
    """What one measurement found for one track, bound to the bytes it read."""

    track_id: int
    size_bytes: int
    modified_time_ns: int
    outcome: str
    bpm: float | None = None
    initial_key: str | None = None
    has_suggestion: bool = False
    # The file the run read (the batch's path): recorded only while the inventory record still
    # has it (None: not checked).
    path: Path | None = None
    algorithm_version: int = 1
    windows_measured: int | None = None
    bpm_windows_agreeing: int | None = None
    key_windows_agreeing: int | None = None
    decoder_windows: tuple[DecoderWindow, ...] = ()
    failure_kind: str | None = None
    returned_after_scan: bool = False

    @property
    def absent_at_scan(self) -> dict[str, str | None]:
        """Permit only the precise scan absence rechecked by a frozen batch: the parameters of
        its two reasons."""
        returned = self.returned_after_scan and self.path is not None
        return {
            "missing": MISSING_FROM_SCAN_REASON if returned else None,
            "unreachable": UNREACHABLE_AT_SCAN_REASON if returned else None,
        }


@dataclass(frozen=True, slots=True)
class MeasurementProgress:
    """How much of the Library has a current measurement of every kind asked for."""

    total: int
    measured: int
    blocked: int = 0
    reasons: tuple[tuple[str, int], ...] = ()

    @property
    def remaining(self) -> int:
        return max(0, self.total - self.measured - self.blocked)


def recordable(outcome: str) -> bool:
    """Whether an outcome is recorded (it says something about the file's current bytes)."""

    return (
        bool(outcome)
        and outcome not in RETRY_OUTCOMES
        and len(outcome) <= _MAX_OUTCOME
        and all(character == "_" or "a" <= character <= "z" for character in outcome)
    )


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _unresolved(kind: MeasurementKind, item: MeasurementOutcome) -> str | None:
    """Only an actual, uninterrupted decode can settle a failure or abstention."""
    places = item.decoder_windows
    if any(place.timed_out or place.interrupted for place in places):
        return "interrupted"
    if item.outcome == "decode_failed" and places:
        return "no_audio" if item.failure_kind == "no_audio" else "decode_failed"
    if item.outcome in RETRY_OUTCOMES:
        return "interrupted"
    if places:
        if item.outcome in {"insufficient_signal", "abstained"}:
            return item.outcome
        if kind == TEMPO_KEY and item.outcome == "measured":
            if item.bpm is None:
                return "no_bpm"
            if item.initial_key is None:
                return "no_key"
    return None


class TrackMeasurements:
    """Record and read the current measurement outcomes (one session)."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def _decoder_evidence(
        self, kind: MeasurementKind, outcomes: Sequence[MeasurementOutcome]
    ) -> None:
        rows = []
        cleared = []
        for item in outcomes:
            reason = _unresolved(kind, item)
            identity = {
                "track": item.track_id,
                "kind": kind,
                "size": item.size_bytes,
                "modified": item.modified_time_ns,
                "path": None if item.path is None else normalize_path(item.path),
                **item.absent_at_scan,
            }
            if not item.decoder_windows and reason is None:
                cleared.append(identity)
                continue
            rows.append(
                {
                    **identity,
                    "rule": DECODER_RULE,
                    "windows": json.dumps(
                        [asdict(place) for place in item.decoder_windows],
                        separators=(",", ":"),
                        allow_nan=False,
                    ),
                    "stable": reason not in (None, "interrupted"),
                    "reason": reason,
                }
            )
        if rows:
            self._session.execute(
                text(
                    "INSERT INTO measurement_decoder_evidence "
                    "(track_id, kind, size_bytes, modified_time_ns, rule_version, windows_json, "
                    "stable_failure, failure_kind) "
                    "SELECT :track, :kind, :size, :modified, :rule, :windows, :stable, :reason "
                    "WHERE EXISTS (SELECT 1 FROM inventory_records WHERE id = :track "
                    "AND size_bytes = :size AND modified_time_ns = :modified "
                    "AND (:path IS NULL OR normalized_path = :path) "
                    "AND (status <> 'unavailable' OR error_message IN (:missing, :unreachable))) "
                    "ON CONFLICT (track_id, kind) DO UPDATE SET size_bytes = excluded.size_bytes, "
                    "modified_time_ns = excluded.modified_time_ns, rule_version = "
                    "excluded.rule_version, "
                    "windows_json = excluded.windows_json, stable_failure = "
                    "excluded.stable_failure, "
                    "failure_kind = excluded.failure_kind"
                ),
                rows,
            )
        if cleared:
            self._session.execute(
                text(
                    "DELETE FROM measurement_decoder_evidence WHERE track_id = :track "
                    "AND kind = :kind "
                    "AND EXISTS (SELECT 1 FROM inventory_records WHERE id = :track "
                    "AND size_bytes = :size AND modified_time_ns = :modified "
                    "AND (:path IS NULL OR normalized_path = :path) "
                    "AND (status <> 'unavailable' OR error_message IN (:missing, :unreachable)))"
                ),
                cleared,
            )

    def save(
        self, kind: MeasurementKind, outcomes: Iterable[MeasurementOutcome], *, run_id: str | None
    ) -> int:
        """Record each outcome while its inventory record still has the path (when given), size
        and modification time it was measured at. A conclusive decoder failure can mark
        an earlier value as unconfirmed. Returns the number of measurement rows changed."""

        if kind not in KINDS:
            raise ValueError("A measurement is tempo and key or mood.")
        outcomes = tuple(outcomes)
        self._decoder_evidence(kind, outcomes)
        rows = [
            {
                "track": item.track_id,
                "kind": kind,
                "size": item.size_bytes,
                "modified": item.modified_time_ns,
                "outcome": item.outcome,
                "bpm": _bpm(item) if kind == TEMPO_KEY else None,
                "key": _key(item) if kind == TEMPO_KEY else None,
                "suggestion": bool(item.has_suggestion) and item.outcome == "measured",
                "run": run_id if run_id and len(run_id) == 32 else None,
                "at": _now(),
                "algorithm": item.algorithm_version,
                "windows": item.windows_measured,
                "bpm_agreements": item.bpm_windows_agreeing,
                "key_agreements": item.key_windows_agreeing,
                "only_previous": item.outcome == "decode_failed",
                "path": None if item.path is None else normalize_path(item.path),
                **item.absent_at_scan,
            }
            for item in outcomes
            if (
                recordable(item.outcome)
                and not (
                    item.outcome == "insufficient_signal"
                    and _unresolved(kind, item) == "interrupted"
                )
            )
            or (
                kind == TEMPO_KEY
                and item.outcome == "decode_failed"
                and _unresolved(kind, item) in {"decode_failed", "no_audio"}
            )
        ]
        if not rows:
            return 0
        recorded = 0
        statement = text(
            "INSERT INTO track_measurements (track_id, kind, size_bytes, modified_time_ns, "
            "outcome, bpm, initial_key, has_suggestion, run_id, measured_at, algorithm_version, "
            "windows_measured, bpm_windows_agreeing, key_windows_agreeing) "
            "SELECT :track, :kind, :size, :modified, :outcome, :bpm, :key, :suggestion, :run, :at, "
            ":algorithm, :windows, :bpm_agreements, :key_agreements "
            "WHERE EXISTS (SELECT 1 FROM inventory_records WHERE id = :track "
            "AND size_bytes = :size AND modified_time_ns = :modified "
            "AND (:path IS NULL OR normalized_path = :path) "
            "AND (status <> 'unavailable' OR error_message IN (:missing, :unreachable))) "
            "AND (NOT :only_previous OR EXISTS (SELECT 1 FROM track_measurements "
            "WHERE track_id = :track AND kind = :kind AND (bpm IS NOT NULL OR "
            "initial_key IS NOT NULL "
            "OR retained_bpm IS NOT NULL OR retained_initial_key IS NOT NULL))) "
            "ON CONFLICT (track_id, kind) DO UPDATE SET size_bytes = excluded.size_bytes, "
            "modified_time_ns = excluded.modified_time_ns, outcome = excluded.outcome, "
            "retained_bpm = CASE WHEN excluded.bpm IS NULL THEN "
            "coalesce(track_measurements.bpm, track_measurements.retained_bpm) END, "
            "retained_initial_key = CASE WHEN excluded.initial_key IS NULL THEN "
            "coalesce(track_measurements.initial_key, "
            "track_measurements.retained_initial_key) END, "
            "bpm = excluded.bpm, initial_key = excluded.initial_key, "
            "has_suggestion = excluded.has_suggestion, run_id = excluded.run_id, "
            "measured_at = excluded.measured_at, algorithm_version = excluded.algorithm_version, "
            "windows_measured = excluded.windows_measured, "
            "bpm_windows_agreeing = excluded.bpm_windows_agreeing, "
            "key_windows_agreeing = excluded.key_windows_agreeing"
        )
        for row in rows:
            result = self._session.execute(statement, row)
            recorded += max(0, int(getattr(result, "rowcount", 0) or 0))
        return recorded

    def get(self, track_id: int, kind: MeasurementKind) -> TrackMeasurementModel | None:
        return self._session.get(TrackMeasurementModel, (track_id, kind))

    def tempo_for_path(self, path: Path) -> TrackMeasurementModel | None:
        """Find the saved measurement for the indexed, currently inventoried path."""

        track = InventoryRecordModel
        measured = TrackMeasurementModel
        return self._session.scalar(
            select(measured)
            .select_from(track)
            .join(measured, measured.track_id == track.id)
            .where(
                track.normalized_path == normalize_path(path),
                track.status != "unavailable",
                measured.kind == TEMPO_KEY,
                measured.size_bytes == track.size_bytes,
                measured.modified_time_ns == track.modified_time_ns,
            )
        )


def _bpm(item: MeasurementOutcome) -> float | None:
    if item.outcome != "measured" or item.bpm is None:
        return None
    value = float(item.bpm)
    return round(value, 2) if 0 < value <= 999 else None


def _key(item: MeasurementOutcome) -> str | None:
    if item.outcome != "measured" or item.initial_key is None:
        return None
    value = item.initial_key.strip()
    return value if 0 < len(value) <= _MAX_KEY else None


# ---- the predicates the scope, Home and the read layer share ------------------------------------
def has_current(
    track: Any, kind: MeasurementKind, *, current_tempo_rule: bool = False
) -> ColumnElement[bool]:
    """The track has a current measurement outcome of ``kind`` (a mood observation measured
    before 0.8.64 counts for mood too)."""

    model = TrackMeasurementModel
    recording = select(literal(1)).where(
        model.track_id == track.id,
        model.kind == kind,
        model.size_bytes == track.size_bytes,
        model.modified_time_ns == track.modified_time_ns,
    )
    if kind == TEMPO_KEY:
        recording = recording.where(model.outcome != "decode_failed")
        if current_tempo_rule:
            recording = recording.where(model.algorithm_version >= TEMPO_KEY_ALGORITHM_VERSION)
    recorded = exists(recording)
    if kind != MOOD:
        return recorded
    observed = TrackMoodObservationModel
    return or_(
        recorded,
        exists(
            select(literal(1)).where(
                observed.track_id == track.id,
                observed.size_bytes == track.size_bytes,
                observed.modified_time_ns == track.modified_time_ns,
            )
        ),
    )


def _measurement_state(
    track: Any, kind: MeasurementKind, *, current_tempo_rule: bool
) -> ColumnElement[str]:
    """Use the small unresolved index before considering a previous measured value."""
    model = MeasurementDecoderEvidenceModel
    reason = (
        select(
            case(
                (
                    and_(model.stable_failure, model.rule_version == DECODER_RULE),
                    model.failure_kind,
                ),
                else_=literal("open"),
            )
        )
        .where(
            model.track_id == track.id,
            model.kind == kind,
            model.size_bytes == track.size_bytes,
            model.modified_time_ns == track.modified_time_ns,
            model.failure_kind.is_not(None),
        )
        .scalar_subquery()
    )
    current = has_current(track, kind, current_tempo_rule=current_tempo_rule)
    return func.coalesce(reason, case((current, "measured"), else_="open"))


def unmeasured(
    track: Any,
    kinds: Sequence[MeasurementKind],
    *,
    current_tempo_rule: bool = False,
    unattended: bool = False,
) -> ColumnElement[bool]:
    """Only the schedule defers a complete rejection or abstention on unchanged input."""
    wanted = tuple(dict.fromkeys(kinds))
    if not wanted:
        return false()
    states = (
        _measurement_state(track, kind, current_tempo_rule=current_tempo_rule) for kind in wanted
    )
    return or_(*(state == "open" if unattended else state != "measured" for state in states))


def measured_tempo_key(
    track: Any, *, retained_only: bool = False
) -> tuple[ColumnElement[Any], ColumnElement[Any]]:
    """The track's current measured BPM and opening key (NULL without a measurement)."""

    model = TrackMeasurementModel

    def value(column: Any) -> ColumnElement[Any]:
        return (
            select(column)
            .where(
                model.track_id == track.id,
                model.kind == TEMPO_KEY,
                model.outcome.in_(("measured", "insufficient_signal", "decode_failed")),
                model.size_bytes == track.size_bytes,
                model.modified_time_ns == track.modified_time_ns,
            )
            .scalar_subquery()
        )

    if retained_only:
        return value(model.retained_bpm), value(model.retained_initial_key)
    return (
        value(func.coalesce(model.bpm, model.retained_bpm)),
        value(func.coalesce(model.initial_key, model.retained_initial_key)),
    )


# The formats the batch measurements measure (they can hold BPM, key and mood tags): the batch's
# candidates. A track in another format (WAV, WMA, APE and the like) is never measured, so the
# progress leaves it out.
MEASURABLE_SUFFIXES: Final = tuple(
    suffix
    for suffix in sorted(SUPPORTED_MEDIA_SUFFIXES)
    if musical_tag_write_format(Path(f"track{suffix}")) is not None
)


def library_tracks(session: Session, roots: Sequence[Path] | None = None) -> ColumnElement[bool]:
    """The Library's measurable tracks (the batch measurement's library candidates: available,
    not hidden, a format that can hold the tags, in the saved Library folders or in ``roots``)."""

    mine = left_out_scope(session) if roots is None else (tracks_under(roots),)
    return and_(InventoryRecordModel.status != "unavailable", measurable_format(), *mine)


def measurable_format() -> ColumnElement[bool]:
    """A track's file has a format that can hold the tags (:data:`MEASURABLE_SUFFIXES`)."""

    column = func.lower(InventoryRecordModel.filename)
    return or_(*(column.endswith(suffix, autoescape=True) for suffix in MEASURABLE_SUFFIXES))


def tracks_under(roots: Sequence[Path]) -> ColumnElement[bool]:
    """The tracks of these Library folders in every format, available or not, but not hidden."""

    model = InventoryRecordModel
    under = []
    for root in roots:
        prefix = normalize_path(root).rstrip("\\/") + os.sep
        limit = prefix[:-1] + chr(ord(os.sep) + 1)
        under.append(and_(model.normalized_path >= prefix, model.normalized_path < limit))
    return and_(~model.filename.startswith(".", autoescape=True), or_(*under) if under else false())


def progress(
    session: Session,
    roots: Sequence[Path] | None,
    kinds: Sequence[MeasurementKind],
    *,
    current_tempo_rule: bool = False,
) -> MeasurementProgress:
    """How many Library tracks there are and how many have a current measurement of every one
    of ``kinds`` (an index-only read of the inventory and the measurements). ``roots`` None: the
    saved Library folders."""

    wanted = tuple(dict.fromkeys(kinds))
    track = InventoryRecordModel
    mine = library_tracks(session, roots)
    if not wanted:
        total = session.scalar(select(func.count()).select_from(track).where(mine))
        return MeasurementProgress(int(total or 0), 0)
    states = [
        _measurement_state(track, kind, current_tempo_rule=current_tempo_rule) for kind in wanted
    ]
    counts = session.execute(
        select(*states, func.count()).select_from(track).where(mine).group_by(*states)
    )
    total = measured = blocked = 0
    reasons: dict[str, int] = {}
    for row in counts:
        outcomes = set(row[:-1])
        count = int(row[-1])
        total += count
        if "open" in outcomes:
            continue  # Another requested measurement can still run for this track.
        if outcomes == {"measured"}:
            measured += count
            continue
        blocked += count
        for reason in outcomes - {"measured"}:
            reasons[reason] = reasons.get(reason, 0) + count
    return MeasurementProgress(total, measured, blocked, tuple(sorted(reasons.items())))


__all__ = [
    "KINDS",
    "MEASURABLE_SUFFIXES",
    "MOOD",
    "RETRY_OUTCOMES",
    "TEMPO_KEY",
    "TEMPO_KEY_ALGORITHM_VERSION",
    "MeasurementKind",
    "MeasurementOutcome",
    "MeasurementProgress",
    "TrackMeasurements",
    "has_current",
    "library_tracks",
    "measured_tempo_key",
    "progress",
    "recordable",
    "tracks_under",
    "unmeasured",
]
