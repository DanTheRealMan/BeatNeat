"""``library.musicbrainz_recheck.*``: Check matched tracks against MusicBrainz as a run (0.8.61).

* :meth:`MusicBrainzRecheckRuns.start` (``library.musicbrainz_recheck.start``): an operation run
  with Pause, Stop and Continue, a percentage and an estimated time left. Its first segment
  freezes the scope's matched tracks and, among them, the ones whose match is old enough
  (``musicbrainz_recheck_age``) in the tempo-key batch snapshot tables (migration 0113, shared by
  the mood and tempo runs; no migration of its own). It then checks them in chunks of
  :data:`CHUNK_TRACKS`: each track's recording is read from MusicBrainz as it is now, compared,
  and every chunk's outcomes, proposals and check stamps are stored in one transaction. Pause and
  Stop end the run before the next track (a request in flight is cancelled and that track is
  checked again); Continue goes on with the first track not checked. MusicBrainz not answering
  pauses the run (``stop_reason`` ``musicbrainz_unavailable``) so Continue can go on later.
* :meth:`MusicBrainzRecheckRuns.status` (``library.musicbrainz_recheck.status``, read-only): the
  latest run (or ``run_id``): status, progress, controls, counts per outcome and a page of
  tracks; the setting and where MusicBrainz requests go (a mirror or musicbrainz.org, and the
  rate); and, unless ``include_library`` is false, how many Library tracks are matched and how
  many are due now (``unavailable_count`` and ``unavailable_due_count``: how many more, whose
  drive, share or folder could not be reached; ``gone_count``: whose file somebody deleted or
  moved, so nobody has to check it, ``db/left_out_files``), how many of the tracks the run
  did not compare are gone since (``gone_since``), how many of the
  run's proposals still wait in Review, which fields those change (tracks and one example a
  field) and the tracks whose recording MusicBrainz merged or removed and nobody researched
  since (0.9.9). Each item has the file's present path; a
  proposal's item says whether it still waits in Review (``waiting``).

Outcomes: ``proposed`` (a proposal waits in Review), ``unchanged``, ``offered_before`` (every
change found was offered before: a proposal waits or was rejected), ``no_match_data`` (no
MusicBrainz data of the match is stored: nothing is proposed, and the check records MusicBrainz's
data now for the next check), ``not_due`` (matched again or checked since the run started),
``in_review``, ``research_running``, ``unavailable``, ``source_changed`` (the file changed since
the run started), ``changed_since_read``, ``matched_again``, ``not_matched``,
``below_review_floor`` (changes found, but the match's release confidence is below what Review
shows), ``not_found`` (MusicBrainz no longer has the recording), ``recording_merged``
(MusicBrainz merged it into another recording) and ``invalid_answer``. Research of a track whose
recording was merged or removed finds its current recording.

Nothing here writes a file (see ``application/musicbrainz_recheck``).
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from sqlalchemy import (
    ColumnElement,
    Select,
    and_,
    column,
    func,
    literal_column,
    select,
    table,
    text,
)
from sqlalchemy.orm import Session

from beatneat.application.library_boundaries import available_mutation_roots
from beatneat.application.lookup_consent import pause_reason
from beatneat.application.musicbrainz_recheck import (
    MatchedTrack,
    due_in,
    facts_from_recording,
    matched_in,
    projected,
    propose,
    read_match,
    stamp_checked,
    waiting_reason,
)
from beatneat.application.provider_runtime import (
    MUSICBRAINZ_LOOKUPS_OFF,
    create_musicbrainz_recheck_gateway,
    musicbrainz_web_service,
)
from beatneat.automation.format_conversion_operations import ConversionScope
from beatneat.automation.tempo_key_batch import BatchControls, _inside, _scope_query
from beatneat.db.inventory_scope import library_files
from beatneat.db.left_out_files import left_out_scope, left_out_sql
from beatneat.db.models import InventoryRecordModel
from beatneat.db.operation_run_repository import retry_when_busy
from beatneat.db.repositories import RootRepository
from beatneat.db.review_repository import review_candidate_keys
from beatneat.db.tempo_key_batch_repository import BatchTrack, TempoKeyBatchRepository
from beatneat.domain.musicbrainz_recheck import (
    Comparison,
    MusicBrainzFacts,
    compare,
    minimum_age,
)
from beatneat.providers.http import ProviderHttpError, ProviderResponseError
from beatneat.providers.musicbrainz import RecordingIdentityChangedError

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService
    from beatneat.config import UserSettings
    from beatneat.providers.musicbrainz import MusicBrainzRecording

RECHECK_START: Final = "library.musicbrainz_recheck.start"
RECHECK_STATUS: Final = "library.musicbrainz_recheck.status"
MUSICBRAINZ_UNAVAILABLE: Final = "musicbrainz_unavailable"
# The run paused itself because this process may no longer write (a closing window, or the
# writer moved to another process); Continue goes on where the writer is now.
WRITER_UNAVAILABLE: Final = "writer_unavailable"
CHUNK_TRACKS: Final = 10
MAX_PAGE: Final = 256
# The outcomes whose comparison ran (or recorded a first baseline): the check is stamped.
_COMPARED: Final = frozenset(
    {"proposed", "unchanged", "offered_before", "below_review_floor", "no_match_data"}
)
# The outcomes that answered for the track as it is: nothing is left to check there.
_ANSWERED: Final = (_COMPARED - {"no_match_data"}) | {"not_found", "recording_merged"}
_REMAINING: Final = "remaining"
_TRACKS: Final = table(
    "tempo_key_batch_tracks", column("run_id"), column("inventory_id"), column("outcome")
)
# A checked track's Library record, and whether its proposal still waits in Review: the reads of
# a finished check join them (0.9.9).
_RECORD: Final = (
    "inventory_records AS record "
    "ON record.id = json_extract(track.measurement_document, '$.track_id')"
)
_PROPOSALS: Final = (
    "(track.outcome = 'proposed' OR (track.outcome = 'in_review' AND "
    "json_extract(track.measurement_document, '$.candidate_id') IS NOT NULL))"
)
_WAITING: Final = (
    # Only the constant proposal predicate above is interpolated, never a run or track value.
    f"({_PROPOSALS} AND record.review_state = 'required' "  # nosec B608
    "AND record.status != 'unavailable' AND record.current_identification_run_id IS "
    "json_extract(track.measurement_document, '$.identification_run_id') "
    "AND EXISTS (SELECT 1 FROM identification_candidates c WHERE "
    "c.id = json_extract(track.measurement_document, '$.candidate_id') AND "
    "c.inventory_record_id = record.id AND c.identification_run_id IS "
    "record.current_identification_run_id AND c.status = 'proposed'))"
)


class RecheckScope(ConversionScope):
    """Selected tracks, a folder tree, an album, or the Library (0.8.64: no longer a tempo and
    key scope, which gained ``unmeasured_only``)."""


# Builds what the check reads MusicBrainz through (``MusicBrainzGateway.recording``).
type GatewayFactory = Callable[["UserSettings"], Any]


@dataclass(slots=True)
class _Checked:
    track: BatchTrack
    outcome: str
    match: MatchedTrack | None = None
    comparison: Comparison | None = None
    # MusicBrainz now, raw, and the recording as read (stored with a proposal).
    now: MusicBrainzFacts | None = None
    recording: MusicBrainzRecording | None = None
    details: dict[str, Any] = field(default_factory=dict)

    def baseline(self) -> MusicBrainzFacts | None:
        """What the next check compares with."""

        if self.now is None:
            return None
        if self.comparison is None or self.match is None or self.match.then is None:
            return self.now
        return self.comparison.baseline(self.match.then, self.now)


def require_lookups(settings: UserSettings) -> None:
    if not settings.online_lookup_enabled or not settings.musicbrainz_enabled:
        raise ValueError(MUSICBRAINZ_LOOKUPS_OFF)


def destination(settings: UserSettings) -> dict[str, Any]:
    """Where the check's MusicBrainz requests go (never the mirror's address)."""

    service = musicbrainz_web_service(settings)
    return {
        "service": "mirror" if service.mirror is not None else "musicbrainz.org",
        "name": service.name,
        "requests_per_second": service.requests_per_second,
        "mirror_fallback": (
            settings.musicbrainz_mirror_fallback if service.mirror is not None else None
        ),
    }


class MusicBrainzRecheckRuns:
    """``library.musicbrainz_recheck.*`` over one service (see the module)."""

    def __init__(
        self,
        service: AutomationService,
        *,
        gateway_factory: GatewayFactory | None = None,
        now: Callable[[], datetime] | None = None,
    ) -> None:
        self.service = service
        self.sessions = service.session_factory
        self.store = TempoKeyBatchRepository(
            self.sessions, operation=RECHECK_START, label="MusicBrainz check"
        )
        self._gateway_factory: GatewayFactory = gateway_factory or (
            lambda settings: create_musicbrainz_recheck_gateway(self.sessions, settings)
        )
        self._now = now or (lambda: datetime.now(UTC))

    # -- start ---------------------------------------------------------------------------------

    def arguments_for_start(self, scope: RecheckScope) -> dict[str, object]:
        """The run's arguments: the scope and the match age it starts with."""

        settings = self.service._settings()
        require_lookups(settings)
        self._query(scope, settings)
        return {
            "scope": scope.model_dump(mode="json"),
            "_match_age": settings.musicbrainz_recheck_age,
        }

    def start(self, scope: RecheckScope, controls: BatchControls) -> dict[str, Any]:
        """Check the run's frozen tracks, chunk by chunk (see the module)."""

        if not self.service.derived_writes_allowed():
            raise ValueError("Checking matched tracks needs the Library writer to be available.")
        settings = self.service._settings()
        require_lookups(settings)
        age = str(controls.arguments.get("_match_age") or settings.musicbrainz_recheck_age)
        minimum = minimum_age(age)
        cutoff = None if minimum is None else self._now() - minimum
        # Only the first segment selects; Continue keeps the frozen tracks.
        query = self._query(scope, settings, check_selection=False)
        run_id = controls.run_id
        self.store.prepare(run_id, controls.resumed_from, matched_in(query), due_in(query, cutoff))
        counts = self.store.counts(run_id)
        due = counts.potential_count
        completed = counts.completed_count
        controls.position_progress(completed, due)
        stopped = controls.should_stop()
        unavailable: str | None = None
        writer_gone = False
        source: Any = None
        while not stopped and unavailable is None and completed < due:
            tracks = self.store.pending(run_id, after=completed, limit=CHUNK_TRACKS)
            if not tracks:
                raise ValueError("The check's list of tracks is incomplete. Start a new check.")
            checked: list[_Checked] = []
            for track in tracks:
                if controls.should_stop():
                    stopped = True
                    break
                if not self.service.derived_writes_allowed():
                    stopped = writer_gone = True
                    break
                if source is None:
                    source = self._gateway_factory(settings)
                try:
                    checked.append(
                        self._check(track, source, cutoff, controls.should_stop, settings)
                    )
                except ProviderHttpError as error:
                    if controls.should_stop():
                        stopped = True
                    elif error.failure_kind == "not_sent":
                        unavailable = pause_reason(error)
                    else:
                        unavailable = MUSICBRAINZ_UNAVAILABLE
                    break
                controls.position_progress(completed + len(checked), due, str(track.path))
            if not self._save(run_id, checked):
                # The writer went (a closing window): nothing of this chunk is stored; Continue
                # checks its tracks again.
                stopped = writer_gone = True
                break
            completed += len(checked)
            stopped = stopped or controls.should_stop()
        result: dict[str, Any] = {
            **self.summary(run_id),
            "match_age": age,
            "stopped": stopped,
            "media_changed": False,
        }
        if unavailable is not None:
            result.update(paused=True, stop_reason=unavailable)
        elif writer_gone and not controls.should_stop():
            # No Pause or Stop was asked: the run pauses itself, so it ends paused, not
            # completed, and Continue goes on (``runs.SELF_PAUSE_REASONS``).
            result.update(paused=True, stop_reason=WRITER_UNAVAILABLE)
        return result

    def _check(
        self,
        track: BatchTrack,
        source: Any,
        cutoff: datetime | None,
        should_stop: Callable[[], bool],
        settings: UserSettings,
    ) -> _Checked:
        if not track.current_inventory or track.inventory_id is None:
            return _Checked(track, "source_changed")
        with self.sessions() as session:
            match = read_match(session, track.inventory_id)
        if match is None:
            return _Checked(track, "not_matched")
        reason = waiting_reason(match)
        if reason is not None:
            return _Checked(track, reason, match)
        if not match.due(cutoff):
            return _Checked(track, "not_due", match)
        try:
            recording = source.recording(match.recording_id, is_cancelled=should_stop)
        except ProviderHttpError as error:
            if error.status == 404:
                return _Checked(track, "not_found", match)
            raise
        except RecordingIdentityChangedError:
            return _Checked(track, "recording_merged", match)
        except ProviderResponseError:
            return _Checked(track, "invalid_answer", match)
        now = facts_from_recording(recording, match.release_id)
        details: dict[str, Any] = {} if now.release_listed else {"release_listed": False}
        if match.then is None:
            # No MusicBrainz data of the match: never a guess; this check is the baseline.
            return _Checked(track, "no_match_data", match, None, now, recording, details)
        comparison = compare(
            match.current,
            projected(match.then, settings),
            projected(now, settings),
            match.offered,
            match.own_fields,
        )
        outcome = (
            "changed"
            if comparison.changes
            else "offered_before"
            if comparison.offered_before
            else "unchanged"
        )
        return _Checked(track, outcome, match, comparison, now, recording, details)

    def _save(self, run_id: str, checked: Sequence[_Checked]) -> bool:
        """One chunk's outcomes, proposals and check stamps, in one transaction; False (nothing
        stored) once this process may no longer write (``derived_writes_allowed``: a closing
        desktop refuses it before it releases its writer lease)."""

        if not checked:
            return True
        stamp = self._now()

        def save() -> bool:
            if not self.service.derived_writes_allowed():
                return False
            with self.sessions.begin() as session:
                # Review can withhold a low-scoring or previously rejected edition.
                # Bind the proposal it actually shows, including for a legacy match.
                pending = tuple(
                    item.match.inventory_id
                    for item in checked
                    if item.outcome == "in_review"
                    and item.match
                    and item.match.review_state == "required"
                )
                visible = (
                    {
                        row.record_id: row.candidate_id
                        for row in session.execute(review_candidate_keys(pending))
                        if row.candidate_status == "proposed"
                    }
                    if pending
                    else {}
                )
                for item in checked:
                    outcome = item.outcome
                    document: dict[str, Any] = {
                        "path": str(item.track.path),
                        "track_id": item.track.inventory_id,
                        "checked_at": stamp.isoformat(),
                        **item.details,
                    }
                    match, comparison = item.match, item.comparison
                    if outcome == "in_review" and match and match.inventory_id in visible:
                        document["identification_run_id"] = match.pending_run_id
                        document["candidate_id"] = visible[match.inventory_id]
                    if match is not None:
                        document.update(
                            matched_on=match.matched_at.date().isoformat(),
                            recording_id=match.recording_id,
                            release_id=match.release_id,
                            compared_with=match.then_source,
                        )
                    if comparison is not None and comparison.changes:
                        document["changes"] = [change.document() for change in comparison.changes]
                    if comparison is not None and comparison.offered_before:
                        document["offered_before"] = [
                            change.document() for change in comparison.offered_before
                        ]
                    offered = dict(match.offered) if match is not None else {}
                    if outcome == "changed" and match is not None and comparison is not None:
                        stored = propose(
                            session,
                            match,
                            comparison.changes,
                            now=stamp,
                            operation_run_id=run_id,
                            recording=item.recording,
                        )
                        outcome = str(stored.pop("outcome"))
                        document.update(stored)
                        if outcome == "proposed":
                            offered = comparison.offered(offered)
                    baseline = item.baseline()
                    if outcome in _COMPARED and match is not None and baseline is not None:
                        stamp_checked(
                            session,
                            match.candidate_id,
                            outcome,
                            stamp,
                            baseline=baseline,
                            offered=offered,
                        )
                    document["outcome"] = outcome
                    session.execute(
                        text(
                            "UPDATE tempo_key_batch_tracks SET outcome = :outcome, "
                            "measurement_document = :document, has_suggestion = 0 "
                            "WHERE run_id = :run AND ordinal = :ordinal AND outcome IS NULL"
                        ),
                        {
                            "run": run_id,
                            "ordinal": item.track.ordinal,
                            "outcome": outcome,
                            "document": json.dumps(document, ensure_ascii=False),
                        },
                    )
            return True

        return retry_when_busy(save)

    # -- status --------------------------------------------------------------------------------

    def summary(self, run_id: str) -> dict[str, Any]:
        """The run's counts: matched and due tracks, checked, and one count per outcome."""

        counts = self.store.counts(run_id)
        with self.sessions() as session:
            rows = session.execute(
                text(
                    "SELECT outcome, count(*) FROM tempo_key_batch_tracks "
                    "WHERE run_id = :run AND outcome IS NOT NULL GROUP BY outcome"
                ),
                {"run": run_id},
            ).all()
        outcomes = {str(outcome): int(count) for outcome, count in rows}
        return {
            "matched_count": counts.total,
            "due_count": counts.potential_count,
            "not_due_count": counts.total - counts.potential_count,
            "checked_count": counts.completed_count,
            "remaining_count": counts.potential_count - counts.completed_count,
            "proposed_count": outcomes.get("proposed", 0),
            "unchanged_count": outcomes.get("unchanged", 0),
            "outcomes": dict(sorted(outcomes.items())),
        }

    def status(
        self,
        run_id: str | None = None,
        *,
        offset: int = 0,
        limit: int = 50,
        proposed_only: bool = False,
        include_library: bool = True,
    ) -> dict[str, Any]:
        """``library.musicbrainz_recheck.status`` (read-only; see the module). The Library's
        matched and due counts read every approval: ``include_library`` False leaves them out
        (``library`` is None), for a client that follows a running check."""

        if isinstance(offset, bool) or int(offset) < 0:
            raise ValueError("offset is 0 or more.")
        if isinstance(limit, bool) or not 1 <= int(limit) <= MAX_PAGE:
            raise ValueError(f"limit is 1-{MAX_PAGE}.")
        settings = self.service._settings()
        document: dict[str, Any] = {
            "read_only": True,
            "match_age": settings.musicbrainz_recheck_age,
            "lookups_enabled": settings.online_lookup_enabled and settings.musicbrainz_enabled,
            "destination": destination(settings),
            "library": self._library_counts(settings) if include_library else None,
        }
        if run_id is None:
            runs = self.service.list_operation_runs(operation=RECHECK_START, limit=1)["runs"]
            run_id = str(runs[0]["run_id"]) if runs else None
        if run_id is None:
            return {**document, "run_id": None, "status": None, "items": [], "total": 0}
        run = self.service.get_operation_run(run_id, items_limit=1)
        if run.get("operation") != RECHECK_START:
            raise ValueError("No check of matched tracks has this run ID.")
        try:
            summary: dict[str, Any] | None = self.summary(run_id)
        except ValueError:
            summary = None  # queued: nothing frozen yet
        items, total = self._page(run_id, int(offset), int(limit), proposed_only)
        waiting, earlier = self._waiting_counts(run_id) if include_library else (None, None)
        return {
            **document,
            "run_id": run_id,
            "status": run.get("status"),
            "stop_reason": run.get("stop_reason"),
            "finished_at": run.get("finished_at"),
            "progress": run.get("progress"),
            "controls": run.get("controls"),
            "counts": summary,
            "gone_since": self._gone_since(run_id) if include_library else None,
            "waiting_count": waiting,
            "earlier_waiting_count": earlier,
            "changed_fields": self._changed_fields(run_id) if include_library else None,
            "replaced_recordings": (
                self._replaced_recordings(run_id, run.get("submitted_at"))
                if include_library
                else None
            ),
            "items": items,
            "total": total,
            "offset": int(offset),
            "limit": int(limit),
            "proposed_only": proposed_only,
        }

    def _page(
        self, run_id: str, offset: int, limit: int, proposed_only: bool
    ) -> tuple[list[dict[str, Any]], int]:
        """One page of the checked tracks: each stored document with the file's present path, and
        whether a proposal still waits in Review (0.9.9)."""

        where = "track.run_id = :run AND track.outcome IS NOT NULL" + (
            f" AND {_PROPOSALS}" if proposed_only else ""
        )
        with self.sessions() as session:
            total = int(
                session.scalar(
                    text(f"SELECT count(*) FROM tempo_key_batch_tracks AS track WHERE {where}"),  # nosec B608
                    {"run": run_id},
                )
                or 0
            )
            rows = session.execute(
                text(
                    "SELECT track.measurement_document AS document, record.path AS path, "  # nosec B608
                    f"coalesce({_WAITING}, 0) AS waiting FROM tempo_key_batch_tracks AS track "
                    f"LEFT JOIN {_RECORD} WHERE {where} "
                    "ORDER BY track.ordinal LIMIT :limit OFFSET :offset"
                ),
                {"run": run_id, "limit": limit, "offset": offset},
            ).all()
        items = []
        for row in rows:
            item = json.loads(row.document)
            item["path"] = row.path or item["path"]
            if item.get("outcome") in {"proposed", "in_review"}:
                item["waiting"] = bool(row.waiting)
            items.append(item)
        return items, total

    def _gone_since(self, run_id: str) -> dict[str, int]:
        """The tracks the run did not compare whose file somebody deleted or moved since, by
        outcome (``remaining``: the run did not reach them). They are not due any more, so no
        later check could answer for them: they are not left open (0.9.9,
        ``db/left_out_files``)."""

        outcome = func.coalesce(_TRACKS.c.outcome, literal_column(f"'{_REMAINING}'"))
        with self.sessions() as session:
            rows = session.execute(
                select(outcome, func.count())
                .join_from(
                    _TRACKS,
                    InventoryRecordModel,
                    InventoryRecordModel.id == _TRACKS.c.inventory_id,
                )
                .where(
                    _TRACKS.c.run_id == run_id,
                    outcome.not_in(sorted(_ANSWERED)),
                    left_out_sql(session).gone,
                )
                .group_by(outcome)
            ).all()
        return {str(name): int(count) for name, count in rows}

    def _waiting_counts(self, run_id: str) -> tuple[int, int]:
        """How many of the run's proposals Review still offers: nobody decided them, no later
        research replaced them and their file is there (0.9.9)."""

        with self.sessions() as session:
            waiting, earlier = session.execute(
                text(
                    "SELECT count(*), count(CASE WHEN track.outcome = 'in_review' THEN 1 END) "
                    "FROM tempo_key_batch_tracks AS track "  # nosec B608
                    f"JOIN {_RECORD} WHERE track.run_id = :run AND {_WAITING}"
                ),
                {"run": run_id},
            ).one()
        return int(waiting), int(earlier)

    def _changed_fields(self, run_id: str) -> list[dict[str, Any]]:
        """What the proposals that still wait change: tracks per field and the first one as an
        example, the field with the most tracks first (0.9.9)."""

        with self.sessions() as session:
            rows = session.execute(
                text(
                    "SELECT json_extract(change.value, '$.field') AS field, count(*) AS tracks, "  # nosec B608
                    "min(track.ordinal) AS ordinal FROM tempo_key_batch_tracks AS track "
                    f"JOIN {_RECORD}, json_each(track.measurement_document, '$.changes') AS change "
                    f"WHERE track.run_id = :run AND {_WAITING} "
                    "GROUP BY field ORDER BY tracks DESC, field"
                ),
                {"run": run_id},
            ).all()
            examples = {
                row.ordinal: (row.path, json.loads(row.document))
                for row in session.execute(
                    text(
                        "SELECT track.ordinal AS ordinal, record.path AS path, "  # nosec B608
                        "track.measurement_document AS document "
                        f"FROM tempo_key_batch_tracks AS track JOIN {_RECORD} "
                        "WHERE track.run_id = :run AND track.ordinal IN "
                        "(SELECT value FROM json_each(:ordinals))"
                    ),
                    {"run": run_id, "ordinals": json.dumps([row.ordinal for row in rows])},
                )
            }
        fields = []
        for name, tracks, ordinal in rows:
            path, document = examples[ordinal]
            change = next(item for item in document["changes"] if item["field"] == name)
            fields.append(
                {
                    "field": name,
                    "tracks": int(tracks),
                    "example": {
                        "path": path,
                        "current": change["current"],
                        "proposed": change["proposed"],
                    },
                }
            )
        return fields

    def _replaced_recordings(self, run_id: str, submitted_at: object) -> dict[str, Any]:
        """The run's tracks whose recording MusicBrainz merged into another or removed and that
        nobody researched since: how many, and the first :data:`MAX_PAGE` paths (research finds
        their current recording; 0.9.9). A check stored before 0.9.9 has no time per track:
        there, research after the check was asked for counts."""

        source = (
            f"FROM tempo_key_batch_tracks AS track JOIN {_RECORD} "  # nosec B608
            "WHERE track.run_id = :run "
            "AND track.outcome IN ('recording_merged', 'not_found') "
            "AND record.status != 'unavailable' AND record.review_state != 'required' "
            "AND NOT EXISTS (SELECT 1 FROM identification_runs AS research "
            "WHERE research.inventory_record_id = record.id AND julianday(research.created_at) > "
            "julianday(coalesce(json_extract(track.measurement_document, '$.checked_at'), "
            ":submitted)))"
        )
        values = {
            "run": run_id,
            "submitted": submitted_at if isinstance(submitted_at, str) else None,
        }
        with self.sessions() as session:
            count = session.scalar(text(f"SELECT count(*) {source}"), values)  # nosec B608
            paths = session.scalars(
                text(f"SELECT record.path {source} ORDER BY track.ordinal LIMIT :limit"),  # nosec B608
                {**values, "limit": MAX_PAGE},
            ).all()
        return {"count": int(count or 0), "paths": [str(path) for path in paths]}

    def _library_counts(self, settings: UserSettings) -> dict[str, int]:
        """The matched and the due tracks a check can reach, and the ones it leaves out: those
        nothing is known of, and apart from them the files that are gone."""

        minimum = minimum_age(settings.musicbrainz_recheck_age)
        cutoff = None if minimum is None else self._now() - minimum
        with self.sessions() as session:
            listed = RootRepository(session).list_roots()
        roots = available_mutation_roots(listed, settings)
        every = tuple(dict.fromkeys((*roots, *(root.path.absolute() for root in listed))))
        library = RecheckScope.model_validate({"library": True})
        with self.sessions() as session:
            query = _scope_query(library, every, left_out_scope(session), not_found_too=True)
        # The tracks of ``_scope_query(library, roots)``: the ones a check starts with.
        there = InventoryRecordModel.status.not_in(("unavailable", "missing"))
        reached = and_(there, _inside(roots))
        with self.sessions() as session:
            gone = left_out_sql(session).gone
            matched, deleted, unavailable = _reached(session, matched_in(query), reached, gone)
            due, _deleted, unavailable_due = _reached(session, due_in(query, cutoff), reached, gone)
        return {
            "matched_count": matched,
            "due_count": due,
            "unavailable_count": unavailable,
            "unavailable_due_count": unavailable_due,
            "gone_count": deleted,
        }

    def _query(
        self, scope: RecheckScope, settings: UserSettings, *, check_selection: bool = True
    ) -> Select[int]:
        with self.sessions() as session:
            library = library_files(session)
        return _scope_query(scope, self._roots(settings), library, check_selection=check_selection)

    def _roots(self, settings: UserSettings) -> tuple[Path, ...]:
        with self.sessions() as session:
            return available_mutation_roots(RootRepository(session).list_roots(), settings)


def _reached(
    session: Session,
    tracks: Select[int],
    reached: ColumnElement[bool],
    gone: ColumnElement[bool],
) -> tuple[int, int, int]:
    """How many of ``tracks`` a check reaches, how many files are gone, and the others: the ones
    nothing is known of."""

    total, inside, deleted = map(
        int,
        session.execute(
            tracks.with_only_columns(
                func.count(), func.count().filter(reached), func.count().filter(gone)
            )
        ).one(),
    )
    return inside, deleted, total - inside - deleted


def result_counts(result: Mapping[str, Any]) -> tuple[int, int, int]:
    """(checked, proposed, remaining) of a run's result, for the desktop's sentence."""

    return (
        int(result.get("checked_count") or 0),
        int(result.get("proposed_count") or 0),
        int(result.get("remaining_count") or 0),
    )


__all__ = [
    "CHUNK_TRACKS",
    "MUSICBRAINZ_UNAVAILABLE",
    "RECHECK_START",
    "RECHECK_STATUS",
    "MusicBrainzRecheckRuns",
    "RecheckScope",
    "destination",
    "require_lookups",
    "result_counts",
]
