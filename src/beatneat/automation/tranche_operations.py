"""Resumable tranche jobs (0.7.82 part A): a reviewed tranche, end to end.

Until 0.7.82 a reviewed group of tracks took 17 operator steps, each an external script: one
approved the manual rows (with a values fallback and skip lists), one ran Full Auto in batches of
at most 250 (with a frozen-hash check), one verified the written files against Plex, one
re-hashed every file the decisions did not write and summarized the receipts on disk; finishing
deferred rows and cover retries took more scripts, and a status file held the state.

``library.tranche.execute`` takes one decisions document and runs it as a job the server keeps
(migration ``0071_tranche_jobs``; best submitted as an operation run, ``operations.runs.submit``):

1. ``freeze``: each item's file is resolved (a current or former path, through the path history)
   and hashed; a file that no longer has the hash the review saw (``sha256``) is skipped
   (``source_changed_since_review``) unless a recorded truncated-frame repair explains it;
2. ``pilot_record``: the pilot's decisions become durable reviewer decisions
   (``review.decisions.record``: candidate by MusicBrainz release id, values, keep, hold, and a
   stable cover pin as a cover decision), bound to the track (its inventory record follows renames)
   and never to a research run's candidate id;
3. ``pilot_write``: Full Auto writes the pilot in batches the tool plans (0.7.82 part B,
   ``library.full_auto.batches``: an album's tracks and a recording's copies are never split,
   standing refusals are skipped), the items' covers passed as ``artwork_choices``;
4. ``pilot_verify``: each pilot item is checked by the tool itself: the decision was carried out,
   the written file reads back the values written, the reviewed cover was embedded;
5. ``gate``: the job stops (``gate_failed``) when more pilot items fail than
   ``tranche_gate_max_failures`` (0 by default: any failure stops); ``continue_after_gate``
   accepts them and goes on; ``stop_after_pilot`` pauses after a passing gate for a visual check;
6. ``record`` and ``write``: the rest, in planned batches of ``full_auto_batch_size``;
7. ``plex``: part B's Plex check (``plex.check``) finds every written file in Plex by its exact
   path and, when Plex sync is automatic, the paced re-sync engine re-synchronizes the files that
   differ, then checks them again; folders Plex never listed are diagnosed
   (``plex.check.folder``);
8. ``finish``: an album change deferred because its cover could not be fetched is written again,
   and pending cover-only retries are run (``artwork.cover_retries``);
9. ``unwritten``: every file the decisions did not write is hashed and compared with its frozen
   hash (``unchanged``, ``changed``, ``missing``);
10. ``receipt``: one receipt for the whole job.

A finished step is never run again and an item that has its outcome is never written again,
so a job resumes where it stopped: after a pause or cancel, a drain, a gate, an error or a
restart (``library.tranche.execute`` with ``tranche_id``, or the same document again;
``operations.runs.resume`` does the same). ``library.tranche.get`` returns the job, its steps,
every item's result and the receipt; ``library.tranche.list`` the jobs.

Where a job stops (0.7.92: a group's rest can run 10+ hours, and a deploy must not wait for it):
between the tracks of a Full Auto batch (Full Auto checks before and after each track; a
track's write is complete or not started, and the tracks a stopped batch did not reach stay
``recorded``), between planned batches and batch previews, between the decisions of a record
step, between the files of the freeze, Plex and unwritten checks, and before the cover retries.
What was written before the stop keeps its outcome; the ``plex``, ``finish``, ``unwritten`` and
``receipt`` steps (and ``pilot_verify`` for the pilot) run after the resume over every item,
the ones written before the stop included. A drain's pause is resumed by the restarted API
server (``operation_runs_resume_after_restart``, ``runs.py``).

Storage outages (0.7.93: during a NAS outage a rest marked items failed and
``source_recovery_required`` that were all fine minutes later): a transient network error
(``domain/transient_errors``), or a file whose volume does not answer, never fails an item or
calls its source damaged. The job checks the volumes with backoff for
``source_outage_wait_seconds`` (``application/volume_reachability``); when they answer it reads
the affected files again (a rescan of rows a read failure marked, a new integrity audit of rows
it failed) and retries them; when they do not, it pauses at the item boundary with
``stop_reason`` ``source_unreachable`` (the items not finished stay ``recorded``), and as an
operation run it is resumed when the volumes answer (``operation_runs_resume_after_outage``) or
with ``operations.runs.resume``. A Full Auto refusal storage could explain
(``source_recovery_required``, a missing or inaccessible transaction source) is retried once
after such a re-check; refused again, it is kept as before.
"""

from __future__ import annotations

import hashlib
import json
import re
import threading
import time
import uuid
from collections import Counter
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from beatneat.application import title_repeats, tool_accuracy
from beatneat.application.audio_integrity import AudioIntegrityAuditService
from beatneat.application.metadata_comparison import metadata_values_differ
from beatneat.application.plex_check import DEFAULT_RESYNC_STATUSES
from beatneat.application.scan_service import ScanService
from beatneat.application.volume_reachability import (
    forget_volume_answers,
    unreachable_failure,
    volume_answers_cached,
    volume_root_finder,
    volume_roots,
    wait_for_volumes,
)
from beatneat.audio.media import inspect_media, read_media_embedded_front_cover
from beatneat.automation import ruling_dependencies
from beatneat.automation.plex_batch_memory import DEFERRED_PLEX_RECHECKS, DeferredRechecks
from beatneat.automation.reviewer_decision_operations import musicbrainz_release_or_none
from beatneat.automation.tranche_overlap import (
    AfterHashes,
    changed_by,
    changed_message,
    open_overlaps,
    overlap_warning,
)
from beatneat.db.inventory_path_history import resolve_inventory_path
from beatneat.db.models import IdentificationCandidateModel, InventoryRecordModel
from beatneat.db.repositories import InventoryRepository, normalize_path
from beatneat.db.reviewer_decision_repository import normalized_musicbrainz_id
from beatneat.db.tranche_repository import (
    DECISIONS,
    TrancheItemRow,
    TrancheJobRepository,
    TrancheJobRow,
    utc_now,
)
from beatneat.domain.metadata import normalize_position
from beatneat.domain.not_in_library import not_in_library
from beatneat.domain.scope import OperationScope
from beatneat.domain.transient_errors import is_transient_error, is_transient_message
from beatneat.media_reads import read_slot

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService

STEPS: Final = (
    "freeze",
    "pilot_record",
    "pilot_write",
    "pilot_verify",
    "gate",
    "record",
    "write",
    "plex",
    "finish",
    "unwritten",
    "receipt",
)
MAXIMUM_ITEMS: Final = 2_000
PLEX_CHECK_CHUNK: Final = 1_000
_WRITE_ROUNDS: Final = 2
# 0.7.93: the stop reason of a job paused by unreachable storage, how many
# times a step waits for its storage before it pauses, and how often an item is retried after a
# re-check (a transient error while its volume answers again; once for a refusal storage could
# explain).
SOURCE_UNREACHABLE: Final = "source_unreachable"
# 0.7.97 part A: a frames_only row whose write would change a value (skipped).
FRAMES_ONLY_OTHER_CHANGE: Final = "frames_only_other_change"
# 0.7.94 (part A, F8): the stop reason of a job paused at its plex step by a Plex outage (the
# server resumes it when Plex answers: operation_runs_resume_after_outage).
PLEX_UNREACHABLE: Final = "plex_unreachable"
# The audits the plex step reports (tranche_post_write_audits), each bounded.
_AUDIT_LIST: Final = 50


def _utc_now() -> datetime:
    """0.7.96 part C: the plex step's clock for its settle wait (tests replace it)."""

    return datetime.now(tz=UTC)


def _sleep(seconds: float) -> None:
    time.sleep(seconds)


_OUTAGE_ROUNDS: Final = 6
_TRANSIENT_RETRIES: Final = 3
_STORAGE_TEXT: Final = re.compile(
    r"no longer available|could not be accessed|could not be inspected|not safely readable|"
    r"temporarily unavailable|reconnect its storage",
    re.IGNORECASE,
)
_WRITING: Final = frozenset({"automatic", "candidate", "values"})
# 0.7.94 (part A, P1): the gate counts only real write failures by default; a gate_failed or a
# pilot_review job pauses its run, so operations.runs.resume continues it in place.
DEFAULT_GATE_COUNTS: Final = "write_failures"
DEFAULT_PILOT_AUTO_CONTINUE: Final = "never"
PILOT_REVIEW: Final = "pilot_review"
# 0.7.94 (part A, P2): the planning failures the finish step's retry round takes again.
_RETRY_OUTCOMES: Final = frozenset({"not_planned", "batch_preview_failed", "batch_changed"})
# Cover problems a cover-only retry can still fix (the tags were verified): a fetch or provider
# failure, a reviewed image that could not be read again at the write.
_ATTENTION_COVER_REASONS: Final = frozenset({"provider_error", "reviewed_choice_unavailable"})
_ITEM_KEYS: Final = frozenset(
    {
        "path",
        "decision",
        "note",
        "release_id",
        "recording_id",
        "candidate_id",
        "values",
        "locks",
        "cover",
        "sha256",
        "pilot",
        "label",
        # 0.7.96 part B: the fields a values row clears, and a frames-only row.
        "clear",
        "frames_only",
    }
)
_WRITTEN_OUTCOMES: Final = frozenset({"applied", "no_changes", "reviewer_decision_written"})
# 0.7.85: why Full Auto asked for attention on a track, from its item's own keys (a receipt
# listed written tracks as "full_auto_attention" without saying why). In order.
# The words of the Full Auto warning each cause wrote, when it wrote one.
_FULL_AUTO_ATTENTION_WARNINGS: Final[Mapping[str, tuple[str, ...]]] = {
    "artwork_stale": ("previous album's cover",),
    "artwork_retry": ("Artwork was not embedded", "Artwork committed only for part"),
    "artwork_projection_pending": ("Inventory projection",),
    "filename_collision": ("file name", "filename"),
    "release_position_review": ("track number", "position"),
}
_FULL_AUTO_ATTENTION_KEYS: Final[tuple[tuple[str, str], ...]] = (
    ("release_position_review_required", "release_position_review"),
    ("filename_collision", "filename_collision"),
    ("reviewer_values_not_written", "reviewer_values_not_written"),
    ("album_change_deferred", "album_change_deferred"),
    ("cover_retry_pending", "cover_retry_pending"),
    ("artwork_choice_not_applied", "artwork_choice_not_applied"),
    ("artwork_stale", "artwork_stale"),
    ("artwork_retry_required", "artwork_retry"),
    ("artwork_projection_pending_paths", "artwork_projection_pending"),
    ("plex_review_required", "plex_review_required"),
    ("recovery_capacity", "recovery_capacity_required"),
)
_FULL_AUTO_DETAIL: Final = (
    "outcome",
    # 0.7.96 part B: a write of only (cl) frames or cleared fields.
    "frames_only_write",
    "applied",
    "requires_attention",
    "candidate_id",
    "provider",
    "target_path",
    "metadata_operation_id",
    "filename_operation_id",
    "artwork_operation_ids",
    "artwork_embedded",
    "artwork_choice",
    "artwork_choice_already_embedded",
    # 0.7.87: the bytes Full Auto would have written, which the file's front cover already was.
    "artwork_choice_payload_sha256",
    "artwork_choice_not_applied",
    "artwork_choice_not_applied_reason",
    "artwork_embedded_on_hold",
    "artwork_on_hold_exclusion",
    # 0.7.92: how a reviewed cover answered its pin (perceptual_reencoded,
    # caa_rendition_fallback with the pinned URL, its failure and the URL used).
    "artwork_reviewed_cover_match",
    "artwork_reviewed_cover_evidence",
    # 0.7.91: rule (as)'s "current cover kept" reason. Without it in the
    # summary the verification never saw it and reported reviewed_cover_not_embedded for every
    # row whose reviewed cover was the same picture as the embedded one.
    "artwork_current_cover_kept",
    # 0.7.91: a held row's approved library copies with its fingerprint.
    "library_fingerprint_check",
    "album_deferred",
    "album_change_deferred",
    "cover_retry_pending",
    "locked_fields",
    "release_preserved",
    # 0.7.93 (F5): a preserved release dated from its original release publishes its date too.
    "date_reason",
    "reviewer_decision",
    "plex_sync_status",
    "plex_review_required",
    "error",
    "outcome_reason",
    # 0.7.96 part C: a batch that left its delayed Plex re-checks to its run's end.
    "plex_delayed_recheck_deferred",
    # 0.7.97 part A: a retained backup and the write's Undo; a reviewer's value
    # the write converged (manual_value_convergence = record_substitution).
    "backup_retained",
    "undo",
    "value_substituted",
    # 0.7.97 part A (P3-8, ruling dh): a numbered name instead of a skipped rename;
    # the file holding a skipped name (with its class and follow-up).
    "filename_numbered",
    "filename_collision",
    # 0.7.97 part A (P3-6): decided display-only spellings written or skipped.
    "display_equal_written",
    "display_equal_skipped",
)
_RUNNING: set[str] = set()
_RUNNING_LOCK = threading.Lock()
# 0.7.85: a new job's items without a confirmation (a null one included).
MISSING_CONFIRMATION: Final = (
    "A new tranche job needs a confirmation from a preview with the same items and name. "
    "Fix any problems listed by the preview, then preview again before confirming."
)


def _decoded_print(adapter: Any, record: Any) -> bool:
    """0.7.97 part A (P3-4): whether the fingerprint just stored for ``record``
    came from the error-tolerant decode (the adapter remembers its last decoded path)."""

    return str(record.path) in getattr(adapter, "decoded_paths", set())


def _frames_only_values(session: Any, item: Mapping[str, Any]) -> dict[str, Any]:
    """0.7.96 part B: a frames-only row's values: the file's own title, artist,
    album, album artist and date, so the write changes only the (cl) frames."""

    record = session.get(InventoryRecordModel, int(item["inventory_record_id"]))
    if record is None:
        raise ValueError("the track is not available; rescan it.")
    values = {
        "title": record.title,
        "artist": record.artist,
        "album": record.album,
        "album_artist": record.album_artist,
        "date": record.date,
    }
    if not values["title"] or not values["artist"] or not values["album"]:
        raise ValueError("a frames_only row needs the file's title, artist and album.")
    return {key: value for key, value in values.items() if value}


def _stale_frame_problems(path: Path, record: Mapping[str, Any]) -> list[str]:
    from beatneat.audio.album_frames import read_album_frames, stale_kinds

    frames = read_album_frames(path)
    if frames is None:
        return ["read_back_album_frames: the file's frames could not be read"]
    album_artist = record.get("album_artist")
    stale = stale_kinds(
        frames,
        date=None if record.get("date") is None else str(record.get("date")),
        album_artist=None if album_artist is None else str(album_artist),
    )
    return [f"read_back_album_frames: still stale ({', '.join(sorted(stale))})"] if stale else []


def _nothing_to_write(item: TrancheItemRow) -> bool:
    """0.7.87: a candidate or values decision Full Auto found nothing to write for (the file
    already had it: ``no_changes``, ``no_changes_plex_synchronized``,
    ``no_changes_plex_partially_synchronized``)."""

    return (
        item.decision in {"candidate", "values"}
        and item.state == "not_written"
        and (item.outcome or "").startswith("no_changes")
    )


_POSITION_PAIRS: Final = (("track_number", "track_total"), ("disc_number", "disc_total"))


def _whole(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _positions_read_back(
    values: Mapping[str, Any], record: Mapping[str, Any], locked: set[str]
) -> list[str]:
    """The track and disc numbers a values decision supplied that the file does not carry
    (0.7.96 part A), compared as a write normalizes them."""

    problems: list[str] = []
    for number, total in _POSITION_PAIRS:
        if number in locked or (values.get(number) is None and values.get(total) is None):
            continue
        decided = normalize_position(_whole(values.get(number)), _whole(values.get(total)))
        actual = normalize_position(_whole(record.get(number)), _whole(record.get(total)))
        for name, want, have in ((number, decided[0], actual[0]), (total, decided[1], actual[1])):
            if values.get(name) is not None and want != have:
                problems.append(f"read_back_{name}: the file has {have!r}, the decision {want!r}")
    return problems


def tranche_submit_problem(arguments: Mapping[str, Any]) -> str | None:
    """0.7.85: why ``operations.runs.submit`` refuses a ``library.tranche.execute`` run before it
    starts (a new job's items without a confirmation), or None."""

    if arguments.get("tranche_id") is not None or arguments.get("items") is None:
        return None
    confirmation = arguments.get("confirmation_id")
    if not isinstance(confirmation, str) or not confirmation.strip():
        return MISSING_CONFIRMATION
    return None


class _Stop(Exception):
    """The job stops here: paused (resumable) or at its gate."""

    def __init__(
        self, reason: str, *, status: str = "paused", summary: dict[str, Any] | None = None
    ) -> None:
        super().__init__(reason)
        self.reason = reason
        self.status = status
        self.summary = summary


@dataclass(slots=True)
class _Context:
    tranche_id: str
    settings: dict[str, Any]
    continue_after_gate: bool
    stop_after_pilot: bool
    progress: Callable[[int, int, str | None], None] | None
    is_cancelled: Callable[[], bool] | None
    # 0.7.93: the storage this run waited for (each wait), and why it paused (or None).
    outages: list[dict[str, Any]] | None = None
    unreachable: dict[str, Any] | None = None
    # 0.7.93: plan the writes with the standing refusals taken in again (retry_refused).
    retry_refused: bool = False
    # 0.7.94 (part A, F8): why the plex step paused (Plex did not answer), or None.
    plex_unreachable: dict[str, Any] | None = None
    # 0.7.94 (part A, F9): the timing documents of each step's planning and batches, merged
    # into the step's state when it ends.
    timings: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    # 0.7.97 part B (P3-9): each write step's batches' Plex sub-phases.
    batch_timings: dict[str, list[dict[str, Any]]] = field(default_factory=dict)

    def cancelled(self) -> bool:
        return self.is_cancelled is not None and bool(self.is_cancelled())

    def report(self, done: int, total: int, message: str) -> None:
        if self.progress is not None:
            self.progress(done, total, message)

    def note_timing(self, step: str, document: Mapping[str, Any] | None) -> None:
        if document:
            self.timings.setdefault(step, []).append(dict(document))

    def note_batches(self, step: str, batches: object) -> None:
        """0.7.97 part B (P3-9): a write's per-batch Plex sub-phases and provider
        waits, kept beside the step's summed timing."""

        if isinstance(batches, list) and batches:
            self.batch_timings.setdefault(step, []).extend(
                dict(item) for item in batches if isinstance(item, Mapping)
            )


class _NeverCancelled:
    """The cancellation signal of an integrity re-check (a few files, never stopped midway)."""

    def is_cancelled(self) -> bool:
        return False


@read_slot()
def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def _digest(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode()
    ).hexdigest()


class TrancheOperations:
    """``library.tranche.*`` over one service (see the module)."""

    def __init__(self, service: AutomationService) -> None:
        self._service = service

    # ---- settings --------------------------------------------------------------------------------
    def _bound_settings(self) -> dict[str, Any]:
        settings = self._service._settings()
        bound: dict[str, Any] = {
            "pilot_size": int(settings.tranche_pilot_size),
            "gate_max_failures": int(settings.tranche_gate_max_failures),
        }
        # 0.7.94 (part A, P1): what the gate counts and whether a clean pilot goes on by itself,
        # bound only when not the default (every other confirmation is unchanged).
        if settings.tranche_gate_counts != DEFAULT_GATE_COUNTS:
            bound["gate_counts"] = str(settings.tranche_gate_counts)
        if settings.tranche_pilot_auto_continue != DEFAULT_PILOT_AUTO_CONTINUE:
            bound["pilot_auto_continue"] = str(settings.tranche_pilot_auto_continue)
        return bound

    # ---- the decisions document ------------------------------------------------------------------
    def _normalized(
        self, items: object, *, name: str | None
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
        """Each item validated and resolved to its track; the problems found; and (0.7.97 part
        A, ruling dh) the values rows whose repeated titles were numbered."""

        if not isinstance(items, Sequence) or isinstance(items, str | bytes):
            raise ValueError("items must be a list of decision objects.")
        if not 1 <= len(items) <= MAXIMUM_ITEMS:
            raise ValueError(f"A tranche holds between 1 and {MAXIMUM_ITEMS:,} items.")
        reviewer = self._service._reviewer_decisions()
        normalized: list[dict[str, Any]] = []
        problems: list[dict[str, Any]] = []
        seen_records: dict[int, int] = {}
        with self._service.session_factory() as session:
            for index, raw in enumerate(items):
                item: dict[str, Any] = {"index": index}
                try:
                    if not isinstance(raw, Mapping):
                        raise ValueError("an item is an object with path and decision.")
                    # 0.7.96 part C (A5): depends_on, question, decided_by.
                    unknown = sorted(set(raw) - _ITEM_KEYS - ruling_dependencies.DEPENDENCY_KEYS)
                    if unknown:
                        raise ValueError(f"unknown field(s): {', '.join(unknown)}.")
                    path = raw.get("path")
                    if not isinstance(path, str) or not path.strip():
                        raise ValueError("path is required.")
                    item["path"] = path
                    decision = raw.get("decision")
                    if decision == "frames_only":
                        # 0.7.96 part B: a row kind of its own on every interface,
                        # stored as a values decision of the file's own values.
                        decision = "values"
                        raw = {**raw, "decision": "values", "frames_only": True}
                    if decision not in DECISIONS:
                        raise ValueError(
                            f"decision must be one of: {', '.join((*DECISIONS, 'frames_only'))}."
                        )
                    item["decision"] = decision
                    resolved = resolve_inventory_path(session, Path(path).expanduser().absolute())
                    if resolved is None:
                        raise ValueError(not_in_library(path))
                    record = session.get(InventoryRecordModel, resolved.inventory_record_id)
                    if record is None or record.status == "unavailable":
                        raise ValueError("the track is not available; rescan it.")
                    item["inventory_record_id"] = int(record.id)
                    item["current_path"] = str(record.path)
                    if int(record.id) in seen_records:
                        raise ValueError(f"the same track as item {seen_records[int(record.id)]}.")
                    seen_records[int(record.id)] = index
                    self._normalize_decision(session, reviewer, raw, item, name=name)
                    # 0.7.96 part C (A5): what the decision rests on (settings,
                    # rulings, open questions, a deciding copy; ruling codes the note cites).
                    dependencies = ruling_dependencies.normalize(
                        raw,
                        note=item.get("note"),
                        settings=self._service._settings(),
                        resolve=lambda deciding: self._resolve_track(session, deciding),
                    )
                    if dependencies:
                        item["depends_on"] = dependencies
                except ValueError as error:
                    problems.append(
                        {
                            "index": index,
                            "path": raw.get("path") if isinstance(raw, Mapping) else None,
                            "problem": str(error),
                        }
                    )
                normalized.append(item)
            numbered: list[dict[str, Any]] = []
            if self._service._settings().title_repeat_suffix == "numbered":
                # 0.7.97 part A, ruling (dh): a song title repeated inside one
                # album or show takes "(2)", "(3)" on its later copies, so the standard
                # "{artist} - {title}" names never collide (the album's other Library tracks
                # hold their titles).
                failed = {int(problem["index"]) for problem in problems}
                numbered = title_repeats.number_rows(
                    session,
                    [item for item in normalized if int(item["index"]) not in failed],
                )
        return normalized, problems, numbered

    @staticmethod
    def _resolve_track(session: Any, path: Path) -> tuple[int, str] | None:
        """A path's track (current or former path): its inventory record id and current path."""

        resolved = resolve_inventory_path(session, path)
        if resolved is None:
            return None
        record = session.get(InventoryRecordModel, resolved.inventory_record_id)
        return None if record is None else (int(record.id), str(record.path))

    def _normalize_decision(
        self,
        session: Any,
        reviewer: Any,
        raw: Mapping[str, Any],
        item: dict[str, Any],
        *,
        name: str | None,
    ) -> None:
        from beatneat.automation.reviewer_decision_operations import _locks

        decision = str(item["decision"])
        if raw.get("date_choice") is not None:
            raise ValueError("Approve the date you chose in Review before including the track.")
        note = raw.get("note")
        if note is not None and (not isinstance(note, str) or not " ".join(note.split())):
            raise ValueError("note must be a non-empty string.")
        note_was_default = note is None
        clean_note = (
            " ".join(str(note).split())
            if note is not None
            else f"Tranche {name or 'job'}: reviewed decision ({decision})."
        )
        if len(clean_note) > 500:
            raise ValueError("note must be at most 500 characters.")
        item["note"] = clean_note
        other_release: IdentificationCandidateModel | None = None
        for key in ("release_id", "recording_id"):
            if raw.get(key) is None:
                continue
            if key == "release_id" and decision == "candidate":
                found = musicbrainz_release_or_none(raw[key])
                if found is None:
                    # 0.7.85: a Discogs proof's "discogs-release-N" names one of the track's
                    # candidates, not a MusicBrainz release.
                    other_release = _candidate_by_release(
                        session, int(item["inventory_record_id"]), raw[key]
                    )
                    if other_release is None:
                        raise ValueError(
                            "release_id must be a MusicBrainz id (a UUID) or the release of one "
                            "of this track's research candidates (a Discogs proof's "
                            "discogs-release-N)."
                        )
                    continue
            item[key] = normalized_musicbrainz_id(raw[key], key)
        if raw.get("candidate_id") is not None:
            if decision != "candidate":
                raise ValueError("candidate_id is given with decision candidate only.")
            candidate = session.get(IdentificationCandidateModel, str(raw["candidate_id"]))
            if candidate is None or int(candidate.inventory_record_id) != int(
                item["inventory_record_id"]
            ):
                raise ValueError("candidate_id is not a candidate of this track.")
            if other_release is not None and other_release.id != candidate.id:
                raise ValueError("candidate_id and release_id name different releases.")
            release = musicbrainz_release_or_none(candidate.provider_release_id)
            if release is None:
                other_release = candidate
            else:
                if item.get("release_id") not in {None, release}:
                    raise ValueError("candidate_id and release_id name different releases.")
                # The durable decision names the release, never a research run's candidate id.
                item["release_id"] = release
                item.setdefault(
                    "recording_id",
                    None
                    if not candidate.provider_recording_id
                    else normalized_musicbrainz_id(candidate.provider_recording_id, "recording_id"),
                )
                if item.get("recording_id") is None:
                    item.pop("recording_id", None)
        if other_release is not None:
            if raw.get("values") is not None:
                raise ValueError("values are given with decision values only.")
            self._candidate_as_values(session, reviewer, raw, item, other_release, clean_note)
        else:
            if decision == "candidate" and item.get("release_id") is None:
                raise ValueError("a candidate decision names its release_id (or candidate_id).")
            if decision not in {"candidate", "values"}:
                for key in ("release_id", "recording_id", "locks", "values"):
                    if raw.get(key) is not None:
                        raise ValueError(f"{key} is given with decision candidate or values only.")
            locks = list(_locks(decision, raw.get("locks"))) if raw.get("locks") else []
            if locks:
                item["locks"] = locks
            if decision == "values":
                from beatneat.domain.cleared_fields import normalize_clear

                cleared = normalize_clear(raw.get("clear"))
                if raw.get("frames_only") is not None:
                    if raw["frames_only"] is not True:
                        raise ValueError("frames_only is true or absent.")
                    if raw.get("values") is not None or cleared:
                        raise ValueError("a frames_only row takes no values or clear.")
                    raw = {**raw, "values": _frames_only_values(session, item)}
                    item["frames_only"] = True
                    # The file name and folder are kept: only the (cl) frames change.
                    locks = sorted({*locks, "filename"})
                    item["locks"] = locks
                    if note_was_default:
                        item["note"] = clean_note = (
                            f"Tranche {name or 'job'}: rewrite the file's own values so only the "
                            "album frames change (original-date frames, compilation flag, Various "
                            "Artists album-artist sort)."
                        )
                if cleared and self._service._settings().reviewer_values_clear != "allow":
                    raise ValueError(
                        "Your Clearing fields in values rows setting refuses empty values."
                    )
                item["values"] = reviewer._validated_values(
                    raw.get("values"), locks, clean_note, clear=cleared
                )
                if cleared:
                    item["clear"] = list(cleared)
            elif raw.get("values") is not None:
                raise ValueError("values are given with decision values only.")
            elif raw.get("clear") is not None or raw.get("frames_only") is not None:
                raise ValueError("clear and frames_only are given with decision values only.")
        sha256 = raw.get("sha256")
        if sha256 is not None:
            if (
                not isinstance(sha256, str)
                or len(sha256.strip()) != 64
                or any(char not in "0123456789abcdef" for char in sha256.strip().lower())
            ):
                raise ValueError("sha256 is the file's 64-digit hexadecimal SHA-256.")
            item["sha256"] = sha256.strip().lower()
        if raw.get("pilot") is not None:
            if not isinstance(raw["pilot"], bool):
                raise ValueError("pilot is true or false.")
            item["pilot"] = raw["pilot"]
        label = raw.get("label")
        if label is not None:
            if not isinstance(label, str) or not 1 <= len(label) <= 100:
                raise ValueError("label is a string of at most 100 characters.")
            item["label"] = label
        cover = raw.get("cover")
        if cover is not None:
            from beatneat.automation.service import _normalized_full_auto_artwork_choices

            if not isinstance(cover, Mapping) or not cover:
                raise ValueError("cover is an artwork choice object.")
            current = Path(str(item["current_path"]))
            _normalized_full_auto_artwork_choices(
                {str(current): dict(cover)}, allowed_paths=[current]
            )
            item["cover"] = dict(cover)

    @staticmethod
    def _candidate_as_values(
        session: Any,
        reviewer: Any,
        raw: Mapping[str, Any],
        item: dict[str, Any],
        candidate: IdentificationCandidateModel,
        note: str,
    ) -> None:
        """0.7.85: a candidate decision whose candidate names no MusicBrainz release.

        A written twin (``written-twin``) or a Discogs proof (``discogs-release-proof``) is
        recorded as a values decision of the candidate's own values, with the candidate as its
        evidence (``reviewer_decision_operations.candidate_values_decision``); the item's
        ``decision`` becomes ``values`` and ``converted_from`` says it was a candidate.
        """

        from beatneat.automation.reviewer_decision_operations import (
            _locks,
            candidate_values_decision,
        )
        from beatneat.db.review_repository import IdentificationReviewRepository

        inventory = session.get(InventoryRecordModel, int(item["inventory_record_id"]))
        if inventory is None:
            raise ValueError("The track is no longer in the inventory.")
        dossier = IdentificationReviewRepository(session).get_dossier(candidate.id)
        requested = _locks("candidate", raw.get("locks")) if raw.get("locks") else ()
        values, evidence, locks = candidate_values_decision(
            candidate,
            requested,
            current_date=inventory.date,
            date_evidence=() if dossier is None else dossier.candidate.date_evidence,
        )
        item["decision"] = "values"
        item["converted_from"] = "candidate"
        item.pop("release_id", None)
        item.pop("recording_id", None)
        if locks:
            item["locks"] = list(locks)
        else:
            item.pop("locks", None)
        item["values"] = reviewer._validated_values(values, locks, note)
        item["evidence"] = evidence

    @staticmethod
    def _pilot_indices(items: Sequence[Mapping[str, Any]], size: int) -> set[int]:
        """The document's pilot items, else up to ``size`` items taken in turn from each
        decision kind (document order), so the pilot exercises every kind it holds."""

        explicit = {int(item["index"]) for item in items if item.get("pilot") is True}
        if explicit:
            return explicit
        if size <= 0:
            return set()
        queues: dict[str, list[int]] = {
            kind: [] for kind in ("candidate", "values", "automatic", "keep", "hold")
        }
        for item in items:
            if item.get("pilot") is False:
                continue
            queues[str(item["decision"])].append(int(item["index"]))
        chosen: list[int] = []
        while len(chosen) < size and any(queues.values()):
            for kind in queues:
                if queues[kind] and len(chosen) < size:
                    chosen.append(queues[kind].pop(0))
        return set(chosen)

    def _document_sha256(self, items: Sequence[Mapping[str, Any]], name: str | None) -> str:
        decided = [
            {
                key: value
                for key, value in item.items()
                if key not in {"current_path", "inventory_record_id"}
            }
            for item in items
        ]
        return _digest({"name": name, "items": decided})

    def preview(
        self,
        items: Sequence[Mapping[str, Any]],
        *,
        name: str | None = None,
        retry_refused: bool = False,
    ) -> dict[str, Any]:
        """``library.tranche.preview``: validate and resolve a decisions document (no write).

        0.7.93: ``retry_refused`` plans the job's Full Auto batches with the standing refusals
        taken in again (``library.full_auto.batches.preview`` ``retry_refused``; a retry tranche can
        find sources an outage refused still standing although they are readable and
        unchanged); it is bound into the confirmation and kept with the job. The
        preview lists the items with a standing refusal (``standing_refusals``)."""

        name = self._clean_name(name)
        normalized, problems, numbered = self._normalized(items, name=name)
        settings = self._bound_settings()
        if retry_refused:
            settings["retry_refused"] = True
        valid = [
            item
            for item in normalized
            if "current_path" in item and not any(p["index"] == item["index"] for p in problems)
        ]
        pilot = self._pilot_indices(valid, settings["pilot_size"])
        sources: list[dict[str, Any]] = []
        for item in valid:
            try:
                stat = Path(str(item["current_path"])).stat()
                sources.append(
                    {
                        "index": item["index"],
                        "path": item["current_path"],
                        "size_bytes": stat.st_size,
                        "modified_time_ns": stat.st_mtime_ns,
                    }
                )
            except OSError:
                problems.append(
                    {
                        "index": item["index"],
                        "path": item.get("path"),
                        "problem": "the file is not available.",
                    }
                )
        document_sha256 = self._document_sha256(normalized, name)
        confirmation_id = _digest(
            {"document": document_sha256, "settings": settings, "sources": sources}
        )
        decisions = Counter(str(item.get("decision")) for item in normalized)
        writing = [item for item in valid if item["decision"] in _WRITING or item.get("cover")]
        rest = [item for item in writing if item["index"] not in pilot]
        pilot_writing = [item for item in writing if item["index"] in pilot]
        with self._service.session_factory() as session:
            existing = TrancheJobRepository(session).find_by_document(document_sha256)
            # 0.7.96 part C (F6): other unfinished jobs naming the same tracks.
            overlaps = open_overlaps(
                session,
                valid,
                exclude_tranche_id=None if existing is None else existing.tranche_id,
            )
        standing = self._standing_refusals(writing, sources)
        return {
            "name": name,
            "count": len(normalized),
            "items": [
                {
                    key: item.get(key)
                    for key in (
                        "index",
                        "path",
                        "current_path",
                        "decision",
                        "release_id",
                        "label",
                        # 0.7.85: a candidate decision recorded as the candidate's own values.
                        "converted_from",
                        "evidence",
                        # 0.7.96 part B: cleared fields and frames-only rows.
                        "clear",
                        "frames_only",
                        "values",
                        "locks",
                        # 0.7.97 part A: a title numbered by ruling (dh).
                        "title_repeat",
                    )
                    if item.get(key) is not None
                }
                | {"pilot": item["index"] in pilot}
                for item in normalized
            ],
            "problems": problems,
            "decision_counts": dict(sorted(decisions.items())),
            "pilot": sorted(pilot),
            "pilot_count": len(pilot),
            "write_count": len(writing),
            "pilot_write_count": len(pilot_writing),
            "rest_write_count": len(rest),
            "batching": {
                "operation": "library.full_auto.batches",
                "full_auto_batch_size": int(self._service._settings().full_auto_batch_size),
                "note": (
                    "Each phase is planned when it is written: an album's tracks and a "
                    "recording's copies stay in one batch; standing refusals are skipped."
                ),
            },
            "settings": settings,
            # 0.7.93: the items Full Auto's planner would skip as standing refusals, and whether
            # this job takes them in again (retry_refused).
            "standing_refusals": standing,
            "standing_refusal_count": len(standing),
            "retry_refused": bool(retry_refused),
            "document_sha256": document_sha256,
            "existing_tranche": None if existing is None else existing.document(),
            # 0.7.97 part A, ruling (dh): the values rows whose repeated titles
            # were numbered (each row's values carry the numbered title).
            "title_repeats": numbered,
            "title_repeat_count": len(numbered),
            # 0.7.96 part C (F6): a warning, never a problem.
            "overlaps": overlaps,
            "overlap_count": sum(int(job["count"]) for job in overlaps),
            "overlap_warning": overlap_warning(overlaps),
            "confirmation_id": None if problems else confirmation_id,
            "steps": list(STEPS),
            "media_changed": False,
        }

    def _standing_refusals(
        self, writing: Sequence[Mapping[str, Any]], sources: Sequence[Mapping[str, Any]]
    ) -> list[dict[str, Any]]:
        """The writing items with a standing Full Auto refusal (their file unchanged since)."""

        from beatneat.automation.batched_operations import FULL_AUTO

        stats = {int(source["index"]): source for source in sources}
        identities: dict[str, str] = {}
        indices: dict[str, int] = {}
        for item in writing:
            source = stats.get(int(item["index"]))
            if source is None:
                continue
            key = normalize_path(Path(str(source["path"])))
            identities[key] = f"{source['size_bytes']}:{source['modified_time_ns']}"
            indices[key] = int(item["index"])
        if not identities:
            return []
        try:
            batched = self._service._batched()
            found = batched.memory.standing(
                FULL_AUTO, identities, max_age_days=batched._memory_days()
            )
        except Exception:  # advisory: the planner decides when the job writes
            return []
        return [
            {
                "index": indices[key],
                "path": key,
                "code": refusal.code,
                "message": refusal.message,
                "last_seen": refusal.last_seen,
            }
            for key, refusal in sorted(found.items(), key=lambda pair: indices[pair[0]])
        ]

    @staticmethod
    def _clean_name(name: str | None) -> str | None:
        if name is None:
            return None
        if not isinstance(name, str) or not 1 <= len(name.strip()) <= 200:
            raise ValueError("name is a string of 1 to 200 characters.")
        return name.strip()

    # ---- execute ---------------------------------------------------------------------------------
    def execute(
        self,
        items: Sequence[Mapping[str, Any]] | None = None,
        *,
        confirmation_id: str | None = None,
        tranche_id: str | None = None,
        name: str | None = None,
        continue_after_gate: bool = False,
        stop_after_pilot: bool = False,
        retry_refused: bool = False,
        progress: Callable[[int, int, str | None], None] | None = None,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> dict[str, Any]:
        """``library.tranche.execute``: create the job (or find it) and run it (see the module).

        0.7.93: ``retry_refused`` (also kept with a job its preview bound it to) plans the
        writes with the standing refusals taken in again."""

        if (items is None) == (tranche_id is None):
            raise ValueError(
                "Give either items (with the preview's confirmation_id) or tranche_id."
            )
        if tranche_id is not None:
            job = self._job(tranche_id)
        else:
            name = self._clean_name(name)
            if items is None:
                raise ValueError("items are required for a new tranche job.")
            preview = self.preview(items, name=name, retry_refused=retry_refused)
            existing = preview["existing_tranche"]
            if existing is not None:
                # The same document again: the job it created continues (or is reported).
                job = self._job(str(existing["tranche_id"]))
                if job.status == "completed":
                    return {**self.get(job.tranche_id), "already_completed": True}
            else:
                if preview["problems"]:
                    raise ValueError(
                        "The decisions document has problems; preview it and correct them: "
                        + "; ".join(
                            f"item {problem['index']}: {problem['problem']}"
                            for problem in preview["problems"][:5]
                        )
                    )
                if not confirmation_id:
                    # 0.7.85: a run submitted with the confirmation_id of an
                    # earlier preview that listed problems (null); say so, not "does not match".
                    raise ValueError(MISSING_CONFIRMATION)
                if confirmation_id != preview["confirmation_id"]:
                    raise ValueError(
                        "Tranche confirmation does not match the current document, files or "
                        "settings; preview again (this document's document_sha256 is "
                        f"{preview['document_sha256']}, its name {name!r})."
                    )
                job = self._create(items, name=name, preview=preview)
        context = _Context(
            tranche_id=job.tranche_id,
            settings=dict(job.settings),
            continue_after_gate=bool(continue_after_gate),
            stop_after_pilot=bool(stop_after_pilot),
            progress=progress,
            is_cancelled=is_cancelled,
            retry_refused=bool(retry_refused) or bool(job.settings.get("retry_refused")),
        )
        stopped = self._run(context)
        document = self.get(job.tranche_id)
        if stopped is not None:
            document["cancelled"] = stopped == "stopped"
            document["stopped"] = stopped
        if context.outages:
            document["outages"] = context.outages
        if stopped == SOURCE_UNREACHABLE:
            # 0.7.93: the job paused itself; an operation run is stored paused with this reason
            # and resumed when the volumes answer (operation_runs_resume_after_outage).
            document["paused"] = True
            document["stop_reason"] = SOURCE_UNREACHABLE
            document["unreachable"] = context.unreachable
        elif stopped == PLEX_UNREACHABLE:
            # 0.7.94 (part A, F8): paused at the plex step; resumed when Plex answers.
            document["paused"] = True
            document["stop_reason"] = PLEX_UNREACHABLE
            document["plex_unreachable"] = context.plex_unreachable
        elif stopped in {"gate", PILOT_REVIEW}:
            # 0.7.94 (part A, P1): a run stopped at its gate (or for the visual check after a
            # passing pilot) is stored paused, so operations.runs.resume continues the same job
            # in place: {"continue_after_gate": true} after a failed gate, nothing after a pilot
            # review. The confirmation bound the document, so no new preview is needed.
            # The job's stop_reason stays "gate" / "pilot_review"; the run's is gate_failed /
            # pilot_review (runs.self_paused).
            document["paused"] = True
        return document

    def _job(self, tranche_id: str) -> TrancheJobRow:
        if not isinstance(tranche_id, str) or len(tranche_id) != 32:
            raise ValueError("tranche_id must be a tranche job's 32-character id.")
        with self._service.session_factory() as session:
            job = TrancheJobRepository(session).get(tranche_id)
        if job is None:
            raise ValueError(f"Unknown tranche job: {tranche_id}")
        return job

    def _create(
        self, items: Sequence[Mapping[str, Any]], *, name: str | None, preview: Mapping[str, Any]
    ) -> TrancheJobRow:
        normalized, problems, _numbered = self._normalized(items, name=name)
        if problems:
            raise ValueError("The decisions document has problems; preview it again.")
        pilot = set(preview["pilot"])
        tranche_id = uuid.uuid4().hex
        rows = [{**item, "pilot": item["index"] in pilot} for item in normalized]
        with self._service.session_factory.begin() as session:
            TrancheJobRepository(session).insert(
                tranche_id=tranche_id,
                name=name,
                document_sha256=str(preview["document_sha256"]),
                settings=preview["settings"],
                steps={step: {"status": "pending"} for step in STEPS},
                items=rows,
            )
        return self._job(tranche_id)

    @contextmanager
    def _exclusive(self, tranche_id: str) -> Iterator[None]:
        with _RUNNING_LOCK:
            if tranche_id in _RUNNING:
                raise ValueError(f"Tranche job {tranche_id} is already running in this server.")
            _RUNNING.add(tranche_id)
        try:
            yield
        finally:
            with _RUNNING_LOCK:
                _RUNNING.discard(tranche_id)

    def _update_job(self, tranche_id: str, **fields: Any) -> None:
        with self._service.session_factory.begin() as session:
            TrancheJobRepository(session).update(tranche_id, **fields)

    def _update_item(self, tranche_id: str, index: int, **fields: Any) -> None:
        with self._service.session_factory.begin() as session:
            TrancheJobRepository(session).update_item(tranche_id, index, **fields)

    def _items(self, tranche_id: str) -> list[TrancheItemRow]:
        with self._service.session_factory() as session:
            return TrancheJobRepository(session).items(tranche_id)

    def _run(self, context: _Context) -> str | None:
        """Run the job's steps from where it stopped; the stop reason, or None when done."""

        with self._exclusive(context.tranche_id):
            job = self._job(context.tranche_id)
            if job.status == "completed":
                return None
            steps = dict(job.steps)
            self._update_job(
                context.tranche_id,
                status="running",
                stop_reason=None,
                error=None,
                finished_at=None,
            )
            for position, step in enumerate(STEPS):
                state = dict(steps.get(step) or {})
                if state.get("status") == "completed":
                    continue
                if context.cancelled():
                    return self._stop(context, steps, "stopped", status="paused")
                state.update(status="running", started_at=state.get("started_at") or utc_now())
                steps[step] = state
                self._update_job(context.tranche_id, step=step, steps=steps)
                context.report(position, len(STEPS), f"{step}")
                started = time.monotonic()
                try:
                    summary = getattr(self, f"_step_{step}")(context)
                except _Stop as stop:
                    state["status"] = "stopped" if stop.status != "gate_failed" else "gate_failed"
                    if stop.summary is not None:
                        state["summary"] = stop.summary
                    _merge_step_timing(state, context.timings.pop(step, None))
                    _merge_step_batches(state, context.batch_timings.pop(step, None))
                    _ensure_step_timing(state, time.monotonic() - started)
                    state["elapsed_seconds"] = round(
                        float(state.get("elapsed_seconds") or 0.0) + time.monotonic() - started, 3
                    )
                    steps[step] = state
                    return self._stop(context, steps, stop.reason, status=stop.status)
                except Exception as error:
                    state["status"] = "failed"
                    state["error"] = f"{type(error).__name__}: {error}"[:2000]
                    steps[step] = state
                    self._update_job(
                        context.tranche_id,
                        status="failed",
                        steps=steps,
                        stop_reason="error",
                        error={
                            "step": step,
                            "type": type(error).__name__,
                            "message": str(error)[:4000],
                        },
                        finished_at=utc_now(),
                    )
                    raise
                pause_after = (
                    summary.pop("pause_after", None) if isinstance(summary, dict) else None
                )
                _merge_step_timing(state, context.timings.pop(step, None))
                _merge_step_batches(state, context.batch_timings.pop(step, None))
                # 0.7.97 part B (P3-9): every step has a timing block.
                _ensure_step_timing(state, time.monotonic() - started)
                state.update(
                    status="completed",
                    finished_at=utc_now(),
                    elapsed_seconds=round(
                        float(state.get("elapsed_seconds") or 0.0) + time.monotonic() - started, 3
                    ),
                    summary=summary,
                )
                steps[step] = state
                following = STEPS[position + 1] if position + 1 < len(STEPS) else "receipt"
                if step == "receipt":
                    self._update_job(
                        context.tranche_id,
                        status="completed",
                        step="receipt",
                        steps=steps,
                        receipt=summary,
                        finished_at=utc_now(),
                    )
                    context.report(len(STEPS), len(STEPS), "completed")
                    return None
                self._update_job(context.tranche_id, step=following, steps=steps)
                if pause_after is not None:
                    return self._stop(context, steps, str(pause_after), status="paused")
        return None

    def _stop(self, context: _Context, steps: dict[str, Any], reason: str, *, status: str) -> str:
        self._update_job(context.tranche_id, status=status, steps=steps, stop_reason=reason)
        return reason

    # ---- storage outages (0.7.93) ----------------------------------------------------------------
    def _outage_wait_seconds(self) -> float:
        return float(self._service._settings().source_outage_wait_seconds)

    def _recovery_root(self) -> Path | None:
        backup = self._service._settings().backup_directory
        return None if not backup else Path(str(backup))

    def _await_storage(
        self,
        context: _Context,
        paths: Sequence[Path],
        *,
        error: object,
        step: str,
        pause: bool = False,
    ) -> None:
        """A transient storage error (or a file whose volume does not answer): wait for the
        volumes of ``paths`` (and the recovery folder's) with backoff over
        ``source_outage_wait_seconds``. Returns when they answer (the caller reads the files
        again and retries); raises ``_Stop`` ``source_unreachable`` (paused at the item
        boundary) when they do not, or at once with ``pause``."""

        recovery = self._recovery_root()
        roots = volume_roots([*paths, *([recovery] if recovery is not None else [])])
        forget_volume_answers()
        waited = wait_for_volumes(
            roots,
            wait_seconds=0.0 if pause else self._outage_wait_seconds(),
            is_cancelled=context.is_cancelled,
        )
        record = {
            "step": step,
            "at": utc_now(),
            "error": str(error)[:500],
            "paths": [str(path) for path in paths[:20]],
            **waited.document(),
        }
        context.outages = [*(context.outages or []), record][-20:]
        if waited.cancelled:
            raise _Stop("stopped")
        if waited.reachable and not pause:
            context.report(0, 0, f"{step}: the storage answers again; reading the files again")
            return
        unreachable = waited.unreachable or [str(root) for root in roots]
        context.unreachable = {
            "roots": unreachable,
            "since": record["at"],
            "step": step,
            "error": record["error"],
            "paths": record["paths"],
        }
        raise _Stop(
            SOURCE_UNREACHABLE,
            status="paused",
            summary={"stop_reason": SOURCE_UNREACHABLE, "unreachable": context.unreachable},
        )

    def _recheck_sources(self, paths: Sequence[Path]) -> None:
        """Read the files again after an outage: rescan the rows a read failure marked
        (status error, metadata failed) and audit again the rows whose integrity audit failed,
        so a file that was only unreachable is never kept as unreadable or damaged."""

        service = self._service
        wanted = list(dict.fromkeys(paths))
        with service.session_factory() as session:
            repository = InventoryRepository(session)
            records = [record for path in wanted if (record := repository.get_by_path(path))]
        rescan = [
            record.path
            for record in records
            if record.status == "error"
            or getattr(record.metadata_state, "value", record.metadata_state) == "failed"
        ]
        if rescan:
            ScanService.for_settings(
                service.session_factory, service._settings(), inspector=inspect_media
            ).scan(OperationScope(roots=(), selected_files=tuple(rescan)))
            with service.session_factory() as session:
                repository = InventoryRepository(session)
                records = [record for path in wanted if (record := repository.get_by_path(path))]
        # 0.8.63: a verdict from an older audit version is audited again too.
        failed = [
            record
            for record in records
            if record.audio_integrity_state == "fail" or record.integrity_class == "outdated"
        ]
        for start in range(0, len(failed), 256):
            AudioIntegrityAuditService(service.session_factory).audit(
                failed[start : start + 256], _NeverCancelled()
            )

    def _storage_suspect(
        self, item: TrancheItemRow, entry: Mapping[str, Any], root_of: Callable[[Path], Path]
    ) -> bool:
        """Whether Full Auto's result for ``item`` is storage's doing, to be retried after the
        volume answers and the file is read again, rather than stored (see the module)."""

        outcome = str(entry.get("outcome") or "")
        text = " ".join(
            str(value)
            for value in (
                entry.get("error"),
                entry.get("message"),
                entry.get("outcome_reason"),
                (entry.get("recovery_classification") or {}).get("detail")
                if isinstance(entry.get("recovery_classification"), Mapping)
                else None,
            )
            if value
        )
        transient = is_transient_message(text)
        explained = outcome == "source_recovery_required" or (
            "error" in entry and bool(_STORAGE_TEXT.search(text))
        )
        if outcome == "recovery_capacity_required" and not transient:
            explained = False
        if not (transient or explained):
            return False
        retries = int(item.detail.get("storage_rechecks") or 0)
        path = Path(str(entry.get("target_path") or entry.get("path") or item.current_path))
        if not volume_answers_cached(root_of(path)):
            return True  # the outage goes on: wait for it
        return retries < (_TRANSIENT_RETRIES if transient else 1)

    def _note_recheck(self, context: _Context, items: Sequence[TrancheItemRow]) -> None:
        for item in items:
            detail = dict(item.detail)
            detail["storage_rechecks"] = int(detail.get("storage_rechecks") or 0) + 1
            self._update_item(context.tranche_id, item.index, detail=detail)

    def _fresh(self, context: _Context, items: Sequence[TrancheItemRow]) -> list[TrancheItemRow]:
        rows = {row.index: row for row in self._items(context.tranche_id)}
        return [rows.get(item.index, item) for item in items]

    # ---- paths -----------------------------------------------------------------------------------
    def _current(self, item: TrancheItemRow) -> Path:
        """The file the item's track is now (a rename followed through the path history)."""

        with self._service.session_factory() as session:
            if item.inventory_record_id is not None:
                record = session.get(InventoryRecordModel, item.inventory_record_id)
                if record is not None and record.status != "unavailable":
                    return Path(str(record.path))
            resolved = resolve_inventory_path(session, Path(item.current_path))
            if resolved is not None:
                record = session.get(InventoryRecordModel, resolved.inventory_record_id)
                if record is not None:
                    return Path(str(record.path))
        return Path(item.current_path)

    # ---- steps -----------------------------------------------------------------------------------
    def _repaired_pairs(self) -> set[tuple[str, str]]:
        """(before, after) SHA-256 pairs of recorded truncated-frame repairs not undone (0.7.11):
        a repair changes the file after a review froze its hash, and only the trimmed frame."""

        with self._service.session_factory() as session:
            rows = session.execute(
                text(
                    "SELECT before_sha256, after_sha256 FROM audio_repair_receipts "
                    "WHERE undone_at IS NULL AND state = 'done'"
                )
            ).all()
        return {(str(row.before_sha256), str(row.after_sha256)) for row in rows}

    def _step_freeze(self, context: _Context) -> dict[str, Any]:
        items = self._items(context.tranche_id)
        repaired = self._repaired_pairs()
        counts: Counter[str] = Counter()
        # 0.8.37 (part SC): the journals' after-hashes, read once for the files this run skips
        # (each lookup decoded every committed write before: 3.0 s a skipped file).
        after_hashes = AfterHashes()
        # 0.7.96 part C (P3-7): old recovery figures are refreshed in the
        # background while the job freezes and records, so its first write does not walk.
        try:
            warmed = self._service.warm_recovery_figures()
        except (OSError, ValueError):
            warmed = None
        if warmed is not None:
            context.note_timing(
                "freeze", {"recovery_warmup_walks": int(warmed.get("status") == "started")}
            )
        for number, item in enumerate(items, start=1):
            if item.detail.get("frozen_at") or item.state != "pending":
                counts["already"] += 1
                continue
            # 0.7.92: a stop is honoured between any two files (each freeze is one update).
            if context.cancelled():
                raise _Stop("stopped")
            context.report(number, len(items), "freeze")
            current = self._current(item)
            detail = dict(item.detail)
            detail["frozen_at"] = utc_now()
            try:
                digest = self._read_hash(context, current, step="freeze")
            except OSError as error:
                detail["problem"] = "source_missing"
                detail["error"] = str(error)[:500]
                self._update_item(
                    context.tranche_id,
                    item.index,
                    state="skipped",
                    outcome="source_missing",
                    current_path=str(current),
                    detail=detail,
                )
                counts["missing"] += 1
                continue
            reviewed = item.frozen_sha256
            if reviewed is not None and digest != reviewed:
                if (reviewed, digest) in repaired:
                    detail["accepted_repair"] = {
                        "reviewed_sha256": reviewed,
                        "repaired_sha256": digest,
                    }
                    counts["repaired"] += 1
                else:
                    detail["problem"] = "source_changed_since_review"
                    detail["current_sha256"] = digest
                    # 0.7.96 part C (F6): which journaled write changed it.
                    detail["changed_by"] = self._changed_by(current, digest, after_hashes)
                    self._update_item(
                        context.tranche_id,
                        item.index,
                        state="skipped",
                        outcome="source_changed_since_review",
                        current_path=str(current),
                        detail=detail,
                    )
                    counts["changed"] += 1
                    continue
            else:
                counts["frozen" if reviewed is None else "matched"] += 1
            self._update_item(
                context.tranche_id,
                item.index,
                current_path=str(current),
                frozen_sha256=digest,
                detail=detail,
            )
        checks = self._freeze_source_checks(context)
        if checks:
            counts.update(checks)
        return dict(sorted(counts.items()))

    def _freeze_source_checks(self, context: _Context) -> dict[str, int]:
        """0.7.97 part A (P3-4, ``tranche_source_checks`` = ``run_missing``): the
        frozen files of writing items never integrity-audited, or not (or not successfully)
        fingerprinted, are checked now (the integrity audit journaled as always; the fingerprint
        with ffmpeg's error-tolerant decode as its fallback), instead of being refused at write
        time (rows refused ``source_recovery_required`` until a manual
        ``library.integrity_audit`` and a retry tranche). Each checked item
        records ``source_checks`` and is taken in again if a standing refusal named it."""

        service = self._service
        if service._settings().tranche_source_checks != "run_missing":
            return {}
        items = [
            item
            for item in self._items(context.tranche_id)
            if item.state == "pending"
            and item.detail.get("frozen_at")
            and not item.detail.get("source_checks")
            and (item.decision in _WRITING or item.decision_document.get("cover") is not None)
        ]
        if not items:
            return {}
        started = time.monotonic()
        by_path = {normalize_path(self._current(item)): item for item in items}
        result = self._run_source_checks([self._current(item) for item in items], context)
        checked = set(result["audited_paths"]) | set(result["fingerprinted_paths"])
        for key in checked:
            item = by_path.get(key)
            if item is None:
                continue
            self._update_item(
                context.tranche_id,
                item.index,
                detail={
                    **item.detail,
                    "source_checks": {
                        "audited": key in result["audited_paths"],
                        "fingerprinted": key in result["fingerprinted_paths"],
                        "decoded_fingerprint": key in result["decoded_paths"],
                    },
                },
            )
        context.note_timing(
            "freeze",
            {
                "source_checks_seconds": round(time.monotonic() - started, 3),
                "source_checks_audited": len(result["audited_paths"]),
                "source_checks_fingerprinted": len(result["fingerprinted_paths"]),
            },
        )
        return {
            "source_audited": len(result["audited_paths"]),
            "source_fingerprinted": len(result["fingerprinted_paths"]),
            "source_fingerprint_decoded": len(result["decoded_paths"]),
        }

    def _run_source_checks(
        self, paths: Sequence[Path], context: _Context | None = None
    ) -> dict[str, list[str]]:
        """0.7.97 part A (P3-4): integrity-audit the files never audited and
        fingerprint those not (or not successfully) fingerprinted; the normalized paths each
        check ran for (``decoded_paths``: fingerprints computed from the error-tolerant decode).
        A stop is honoured between files."""

        from beatneat.application.fingerprint_service import (
            FingerprintService,
            configure_decode_fallback,
        )
        from beatneat.audio.fingerprint import ChromaprintAdapter

        service = self._service
        settings = service._settings()
        wanted = list(dict.fromkeys(paths))
        with service.session_factory() as session:
            repository = InventoryRepository(session)
            records = [record for path in wanted if (record := repository.get_by_path(path))]
        # 0.8.63: a verdict from an older audit version counts as not audited.
        unaudited = [
            record for record in records if record.integrity_class in {"not_checked", "outdated"}
        ]
        audited: list[str] = []
        for start in range(0, len(unaudited), 256):
            if context is not None and context.cancelled():
                raise _Stop("stopped")
            batch = unaudited[start : start + 256]
            AudioIntegrityAuditService(service.session_factory).audit(batch, _NeverCancelled())
            audited.extend(normalize_path(Path(record.path)) for record in batch)
        unprinted = [
            record
            for record in records
            if getattr(record.fingerprint_state, "value", record.fingerprint_state)
            in {"not_started", "failed"}
            and not getattr(record, "current_fingerprint_id", None)
        ]
        fingerprinted: list[str] = []
        decoded: list[str] = []
        if unprinted:
            adapter = ChromaprintAdapter(executable=settings.fingerprint_executable)
            configure_decode_fallback(adapter, settings)
            if adapter.availability().available:
                processor = FingerprintService(service.session_factory, adapter)
                for record in unprinted:
                    if context is not None and context.cancelled():
                        raise _Stop("stopped")
                    try:
                        after = processor.fingerprint_file(Path(record.path))
                    except (OSError, ValueError):
                        continue
                    key = normalize_path(Path(record.path))
                    fingerprinted.append(key)
                    if getattr(after, "fingerprint", None) and _decoded_print(adapter, record):
                        decoded.append(key)
        return {
            "audited_paths": audited,
            "fingerprinted_paths": fingerprinted,
            "decoded_paths": decoded,
        }

    def _changed_by(
        self, path: Path, digest: str, hashes: AfterHashes | None = None
    ) -> dict[str, Any]:
        """0.7.96 part C (F6): the journaled write that left a frozen file's
        current bytes, with the tranche job that wrote it (or that none did)."""

        try:
            size = path.stat().st_size
            with self._service.session_factory() as session:
                change = changed_by(session, [(size, digest)], hashes=hashes).get(digest.lower())
        except (OSError, ValueError) as error:
            return {"message": f"Not looked up: {type(error).__name__}: {error}"[:300]}
        return {**(change or {}), "message": changed_message(change)}

    def _read_hash(self, context: _Context, path: Path, *, step: str) -> str:
        """The file's SHA-256; 0.7.93: a read failure of an unreachable volume waits for it (and
        reads again) or pauses the job, never a missing file."""

        started = time.monotonic()
        try:
            for _attempt in range(_TRANSIENT_RETRIES):
                try:
                    return _sha256_file(path)
                except OSError as error:
                    if not unreachable_failure(path, error):
                        raise
                    self._await_storage(context, [path], error=error, step=step)
            try:
                return _sha256_file(path)
            except OSError as error:
                if unreachable_failure(path, error):
                    self._await_storage(context, [path], error=error, step=step, pause=True)
                raise
        finally:
            # 0.7.97 part B (P3-9): where freeze and unwritten spend their time.
            context.note_timing(
                step, {"hash_seconds": round(time.monotonic() - started, 3), "hash_count": 1}
            )

    def _step_pilot_record(self, context: _Context) -> dict[str, Any]:
        return self._record(context, pilot=True)

    def _step_record(self, context: _Context) -> dict[str, Any]:
        return self._record(context, pilot=False)

    def _record(self, context: _Context, *, pilot: bool) -> dict[str, Any]:
        counts: Counter[str] = Counter()
        items = [item for item in self._items(context.tranche_id) if item.pilot is pilot]
        started = time.monotonic()
        try:
            return self._record_items(context, items, counts, pilot=pilot)
        finally:
            # 0.7.96 part C (P3-3, P3-9): the record step's own time.
            recorded = counts.get("recorded", 0) + counts.get("failed", 0)
            context.note_timing(
                "pilot_record" if pilot else "record",
                {
                    "record_seconds": round(time.monotonic() - started, 3),
                    "recorded_count": recorded,
                },
            )

    def _record_items(
        self,
        context: _Context,
        items: list[TrancheItemRow],
        counts: Counter[str],
        *,
        pilot: bool,
    ) -> dict[str, Any]:
        for number, item in enumerate(items, start=1):
            if item.state != "pending":
                counts["already"] += 1
                continue
            # 0.7.92: a stop (pause, cancel, a drain) is honoured between items; each
            # item's decisions are recorded with its state, so an item is recorded or not started
            # and a resume records the items still pending. Until 0.7.92 a record step (up to
            # 2,000 decisions) ran to its end before a drain could stop the job.
            if context.cancelled():
                raise _Stop("stopped")
            context.report(number, len(items), "pilot_record" if pilot else "record")
            current = self._current(item)
            attempts = 0
            recorded: list[dict[str, Any]] | None = None
            detail: dict[str, Any] = {}
            while True:
                try:
                    self._outage_guard(context, current, step="record")
                    recorded, detail = self._record_item(item, current)
                    break
                except (ValueError, OSError) as error:
                    # 0.7.93: a file its volume could not serve waits for
                    # the storage and is recorded again; it never fails for an outage.
                    if attempts < _TRANSIENT_RETRIES and (
                        is_transient_error(error) or self._any_unreachable([current], None)
                    ):
                        attempts += 1
                        self._await_storage(context, [current], error=error, step="record")
                        continue
                    if not isinstance(error, ValueError):
                        raise
                    detail = dict(item.detail)
                    detail["recorded"] = list(getattr(error, "recorded", []))
                    detail["error"] = f"record: {error}"[:1000]
                    self._update_item(
                        context.tranche_id,
                        item.index,
                        state="failed",
                        outcome="decision_not_recorded",
                        current_path=str(current),
                        detail=detail,
                    )
                    counts["failed"] += 1
                    recorded = None
                    break
            if recorded is None:
                continue
            detail["recorded"] = recorded
            self._update_item(
                context.tranche_id,
                item.index,
                state="recorded",
                current_path=str(current),
                detail=detail,
            )
            counts["recorded"] += 1
        return dict(sorted(counts.items()))

    def _record_item(
        self, item: TrancheItemRow, current: Path
    ) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        """Record one item's decisions (its kind's and its cover's); a refusal raises
        ``ValueError`` carrying what was recorded before it (``recorded``)."""

        service = self._service
        decided = item.decision_document
        detail = dict(item.detail)
        recorded: list[dict[str, Any]] = []
        try:
            if item.decision != "automatic":
                arguments: dict[str, Any] = {"note": decided["note"]}
                for key in (
                    "release_id",
                    "recording_id",
                    "values",
                    "locks",
                    "evidence",
                    # 0.7.96 part B.
                    "clear",
                ):
                    if decided.get(key) is not None:
                        arguments[key] = decided[key]
                result = service.record_reviewer_decision(
                    current, kind=item.decision, _individual_review=False, **arguments
                )
                recorded.append({"kind": item.decision, "decision_id": _decision_id(result)})
            cover = decided.get("cover")
            if cover is not None:
                try:
                    result = service.record_reviewer_decision(
                        current, kind="cover", note=decided["note"], cover=cover
                    )
                    recorded.append({"kind": "cover", "decision_id": _decision_id(result)})
                except ValueError as error:
                    # A discovery's image id alone is no durable cover: it is still this job's
                    # artwork choice for Full Auto, only not recorded for later passes.
                    detail["cover_not_recorded"] = str(error)[:500]
        except ValueError as error:
            error.recorded = recorded  # type: ignore[attr-defined]
            raise
        return recorded, detail

    def _outage_guard(self, context: _Context, path: Path, *, step: str) -> None:
        """0.7.93: before an item's work, a file whose volume does not answer waits for it (and
        pauses the job when it stays unreachable) instead of failing the item."""

        try:
            path.stat()
        except OSError as error:
            if unreachable_failure(path, error):
                self._await_storage(context, [path], error=error, step=step)

    def _step_pilot_write(self, context: _Context) -> dict[str, Any]:
        return self._write(context, pilot=True)

    def _step_write(self, context: _Context) -> dict[str, Any]:
        return self._write(context, pilot=False)

    def _write(self, context: _Context, *, pilot: bool) -> dict[str, Any]:
        items = [item for item in self._items(context.tranche_id) if item.pilot is pilot]
        counts: Counter[str] = Counter()
        targets: list[TrancheItemRow] = []
        for item in items:
            if item.state != "recorded":
                continue
            if item.decision in _WRITING or item.decision_document.get("cover") is not None:
                if item.decision_document.get("frames_only"):
                    # 0.7.97 part A: a frames_only row changes only the (cl)
                    # frames; a planned change of any value skips it with the value Apply
                    # would write (example: The Go-Go's -> Go-Go's).
                    refusal = self._frames_only_refusal(item)
                    if refusal is not None:
                        self._update_item(
                            context.tranche_id,
                            item.index,
                            state="not_written",
                            outcome=FRAMES_ONLY_OTHER_CHANGE,
                            detail={**item.detail, "other_change": refusal},
                        )
                        counts[FRAMES_ONLY_OTHER_CHANGE] += 1
                        continue
                targets.append(item)
                continue
            # A keep or a hold without a reviewed cover: Full Auto would write nothing.
            outcome = "reviewer_kept" if item.decision == "keep" else "reviewer_hold"
            self._update_item(context.tranche_id, item.index, state="not_written", outcome=outcome)
            counts[outcome] += 1
        if targets:
            counts.update(self._write_planned(context, targets, phase="pilot" if pilot else "rest"))
        return dict(sorted(counts.items()))

    def _frames_only_refusal(self, item: TrancheItemRow) -> dict[str, Any] | None:
        """0.7.97 part A: the value change a frames_only row's write would make,
        or None. The Apply preview of the recorded approval is checked as
        ``library.stale_frames.rewrite.execute`` checks it (``planned_other_change``: title,
        artist, album, album artist, date, genre, track and disc as the file has them, the same
        path). Example: pilot rows changed their album artist (The
        Go-Go's -> Go-Go's; The Velvet Underground -> The Velvet Underground & Nico) with only an
        attention note. A preview that cannot be built is no verdict: the write reports it."""

        from beatneat.automation.stale_frames_operations import planned_other_change

        service = self._service
        path = self._current(item)
        try:
            review_item = service._review_queue_item(path)
            if review_item is None or not review_item.top_candidate_id:
                return None
            preview = service.preview_review_apply(
                path,
                review_item.top_candidate_id,
                lock_filename=True,
                describe_collision=False,
                include_classical_tags=False,
                damage_handling="as_is",
            )
            record = inspect_media(path).to_record()
        except (OSError, RuntimeError, ValueError, LookupError):
            return None
        refusal = planned_other_change(preview, record, path, self._service._genre_policy())
        if refusal is None or not refusal.get("field"):
            return None
        return {
            key: refusal.get(key)
            for key in ("reason", "field", "current", "written", "rule")
            if refusal.get(key) is not None
        }

    def _write_planned(
        self, context: _Context, targets: Sequence[TrancheItemRow], *, phase: str
    ) -> Counter[str]:
        """Write ``targets`` with part B's planned Full Auto batches.

        ``library.full_auto.batches``: the plan never splits an album or a recording's copies and
        skips standing refusals; each batch is Full Auto's own preview and execute. A batch whose
        files changed since the plan is planned again once; a stop (pause, cancel, drain) leaves
        the items not reached ``recorded`` for the resume. Each item's attempt is kept before Full
        Auto runs, so a file an interrupted attempt already wrote is told apart by its frozen
        hash.
        """

        service = self._service
        counts: Counter[str] = Counter()
        pending = list(targets)
        regular_rounds = 0
        outage_rounds = 0
        # 0.7.94 (part A): the step a phase runs in (its timing and outage records).
        step = {"pilot": "pilot_write", "finish": "finish", "retry": "finish"}.get(phase, "write")
        while pending:
            if context.cancelled():
                raise _Stop("stopped")
            by_key = {normalize_path(self._current(item)): item for item in pending}
            paths = [Path(item_path) for item_path in self._paths_of(pending)]
            choices = {
                str(path): _write_choice(service, item.decision_document["cover"])
                for path, item in zip(paths, pending, strict=True)
                if item.decision_document.get("cover") is not None
            }
            context.report(0, len(paths), f"{phase}: planning {len(paths)} track(s)")
            plan_started = time.monotonic()
            try:
                plan = service.preview_full_auto_batches(
                    paths,
                    artwork_choices=choices or None,
                    # 0.7.93: a retry after a storage re-check, or a job told to, takes the
                    # standing refusals in again (the re-check is the new look they need).
                    # 0.7.97 part A (P3-4): so do files the freeze's source checks
                    # audited or fingerprinted (a refusal for a missing audit is not standing).
                    retry_refused=context.retry_refused
                    or outage_rounds > 0
                    or any(item.detail.get("source_checks") for item in pending),
                    is_cancelled=context.is_cancelled,
                )
            except Exception as error:
                # 0.7.93: an outage while planning waits for the storage and plans again.
                if not (is_transient_error(error) or self._any_unreachable(paths, error)):
                    raise
                outage_rounds += 1
                self._await_storage(
                    context, paths, error=error, step=step, pause=outage_rounds > _OUTAGE_ROUNDS
                )
                self._recheck_sources(paths)
                pending = self._fresh(context, pending)
                continue
            # 0.7.94 (part A, F9): the plan's own time (its Full Auto previews).
            context.note_timing(
                step,
                {"plan_seconds": round(time.monotonic() - plan_started, 3), "plan_count": 1},
            )
            if plan.get("cancelled"):
                raise _Stop("stopped")
            handled, left_counts, storage_left = self._unplanned(context, plan, by_key)
            counts.update(left_counts)
            batches = list(plan.get("batches") or [])
            planned = {
                normalize_path(Path(str(path))): by_key[normalize_path(Path(str(path)))]
                for batch in batches
                for path in batch["paths"]
                if normalize_path(Path(str(path))) in by_key
            }
            for key, item in by_key.items():
                if key not in planned and key not in handled:
                    self._update_item(
                        context.tranche_id,
                        item.index,
                        state="failed",
                        outcome="not_planned",
                        detail={**item.detail, "error": "The Full Auto plan left this file out."},
                    )
                    counts["failed"] += 1
            if not batches and not storage_left:
                pending = []
                break
            if not batches:
                outage_rounds += 1
                self._retry_after_storage(
                    context, storage_left, step=step, rounds=outage_rounds, error=plan
                )
                pending = self._fresh(context, storage_left)
                continue
            attempts: dict[int, int] = {}
            for item in planned.values():
                attempts[item.index] = int(item.detail.get("write_attempts") or 0) + 1
                self._update_item(
                    context.tranche_id,
                    item.index,
                    detail={**item.detail, "write_attempts": attempts[item.index]},
                )
            # 0.7.96 part C (tranche_plex_rechecks): where the batches' delayed Plex
            # re-checks run: in the plex step (plex_step: the rest, and a pilot nobody looks at
            # before the rest), once after the run (per_run), or after each batch (per_batch;
            # the finish step and the retry round, which follow the plex step, always).
            deferral = self._deferral(context, phase)
            deferral_token = DEFERRED_PLEX_RECHECKS.set(deferral)
            try:
                result = service.execute_full_auto_batches(
                    batches,
                    confirmation_id=str(plan["confirmation_id"]),
                    artwork_choices=choices or None,
                    is_cancelled=context.is_cancelled,
                    progress=lambda done, total, current: context.report(
                        int(done), int(total), f"{phase}: {current}"
                    ),
                    keep_item_details=True,
                )
            except Exception as error:
                # 0.7.93: an outage that ends a batch waits for the storage; the batch's tracks
                # that were not reported are written again (a written one is told by its hash).
                if not (is_transient_error(error) or self._any_unreachable(paths, error)):
                    raise
                outage_rounds += 1
                self._retry_after_storage(
                    context, list(planned.values()), step=step, rounds=outage_rounds, error=error
                )
                pending = self._fresh(context, [*planned.values(), *storage_left])
                continue
            finally:
                DEFERRED_PLEX_RECHECKS.reset(deferral_token)
            run_timing = result.get("timing")
            if isinstance(run_timing, Mapping):
                context.note_timing(
                    step,
                    {
                        key: value
                        for key, value in run_timing.items()
                        if key not in {"per_track", "batches"}
                    },
                )
                context.note_batches(step, run_timing.get("batches"))
            reported = {
                normalize_path(Path(str(entry.get("path")))): entry
                for entry in result.get("items") or []
                if isinstance(entry, Mapping)
            }
            suspects: list[TrancheItemRow] = list(storage_left)
            # One set of receipts. Waiting for storage and retrying each start afresh.
            root_of = volume_root_finder()
            for key, item in planned.items():
                entry = reported.get(key)
                if entry is None:
                    continue
                if self._storage_suspect(item, entry, root_of):
                    # 0.7.93: never failed or called damaged for an outage: retried after the
                    # volume answers and the file is read again; it stays recorded meanwhile.
                    suspects.append(item)
                    continue
                counts[self._store_written(context, item, entry, attempts[item.index], result)] += 1
            not_reached = [item for key, item in planned.items() if key not in reported]
            stop = str(result.get("stop_reason") or "")
            batch_states = {
                str(batch.get("status")) for batch in result.get("batches") or [] if batch
            }
            if stop == "cancelled":
                raise _Stop("stopped")
            if stop in {"batch_failed", "writer_unavailable"}:
                failed = [
                    batch
                    for batch in result.get("batches") or []
                    if batch.get("status") == "failed"
                ]
                detail = str((failed[0] if failed else {}).get("detail") or stop)
                if is_transient_message(detail) or self._any_unreachable(
                    [Path(str(self._current(item))) for item in not_reached], None
                ):
                    suspects.extend(not_reached)
                    not_reached = []
                else:
                    raise RuntimeError(f"A planned Full Auto batch failed ({stop}): {detail}")
            if suspects:
                outage_rounds += 1
                self._retry_after_storage(
                    context, suspects, step=step, rounds=outage_rounds, error=result
                )
                pending = self._fresh(context, [*not_reached, *suspects])
                continue
            pending = not_reached
            regular_rounds += 1
            if (
                not pending
                or not batch_states & {"batch_changed", "batch_refused"}
                or regular_rounds >= _WRITE_ROUNDS
            ):
                break
        for item in pending:
            # Planned twice and still changed or refused by its batch's preview.
            self._update_item(
                context.tranche_id,
                item.index,
                state="failed",
                outcome="batch_changed",
                detail={**item.detail, "error": "Its batch changed twice since it was planned."},
            )
            counts["failed"] += 1
        return counts

    def _deferral(self, context: _Context, phase: str) -> DeferredRechecks | None:
        """0.7.96 part C: the collector of a write phase's delayed Plex re-checks
        (``tranche_plex_rechecks``), or None when its batches re-check themselves."""

        mode = self._service._settings().tranche_plex_rechecks
        if mode == "per_batch" or phase not in {"pilot", "rest"}:
            return None
        if mode == "per_run":
            return DeferredRechecks(mode="planned_run_end")
        if (phase == "pilot" and context.stop_after_pilot) or not (
            self._service._settings().plex_check_artwork
        ):
            # The reviewer looks at the pilot (in Plex too) before the rest; a plex step that
            # compares no posters cannot take the poster checks: re-checked after the run.
            return DeferredRechecks(mode="planned_run_end")
        return DeferredRechecks(mode="plex_step")

    def _any_unreachable(self, paths: Sequence[Path], error: BaseException | None) -> bool:
        """0.7.93: whether a failure of work on ``paths`` is storage's: a transient error, or a
        volume of the paths (or of the recovery folder) that does not answer now."""

        if error is not None and is_transient_error(error):
            return True
        recovery = self._recovery_root()
        roots = volume_roots([*paths, *([recovery] if recovery is not None else [])])
        forget_volume_answers()
        return any(not volume_answers_cached(root) for root in roots)

    def _retry_after_storage(
        self,
        context: _Context,
        items: Sequence[TrancheItemRow],
        *,
        step: str,
        rounds: int,
        error: object,
    ) -> None:
        """Wait for the storage of ``items`` (pausing when it stays unreachable, or after
        ``_OUTAGE_ROUNDS`` waits in one step), then read them again and count the re-check."""

        paths = [self._current(item) for item in items]
        reason = error
        if isinstance(error, Mapping):
            reason = (
                "; ".join(
                    str(entry.get("error") or entry.get("message") or entry.get("outcome"))
                    for entry in (error.get("items") or [])
                    if isinstance(entry, Mapping)
                    and normalize_path(Path(str(entry.get("path"))))
                    in {normalize_path(path) for path in paths}
                )[:500]
                or "storage error"
            )
        self._await_storage(context, paths, error=reason, step=step, pause=rounds > _OUTAGE_ROUNDS)
        self._recheck_sources(paths)
        self._note_recheck(context, self._fresh(context, items))

    def _paths_of(self, items: Sequence[TrancheItemRow]) -> list[str]:
        return [str(self._current(item)) for item in items]

    def _unplanned(
        self,
        context: _Context,
        plan: Mapping[str, Any],
        by_key: Mapping[str, TrancheItemRow],
    ) -> tuple[set[str], Counter[str], list[TrancheItemRow]]:
        """Items the plan left out: a standing refusal, not in the current inventory, a component
        too large for one batch, or a batch whose preview failed. 0.7.93: a batch preview that
        failed for storage (a transient error, an unreachable volume) leaves its items recorded
        for a retry after the outage (the third value), never failed."""

        counts: Counter[str] = Counter()
        storage: list[TrancheItemRow] = []
        left: dict[str, tuple[str, str]] = {}
        # 0.7.94 (part A, P2): what a standing refusal said and when it was last seen, so the
        # retry round can tell one an outage explains.
        refusals: dict[str, dict[str, Any]] = {}
        for refusal in plan.get("standing_refusals") or []:
            key = normalize_path(Path(str(refusal.get("item") or refusal.get("path"))))
            left[key] = ("standing_refusal", str(refusal.get("code") or "refused"))
            refusals[key] = {
                name: refusal.get(name)
                for name in ("message", "last_seen", "first_seen")
                if refusal.get(name)
            }
        for path in plan.get("not_current_inventory") or []:
            left[normalize_path(Path(str(path)))] = ("not_current_inventory", "rescan it")
        for component in plan.get("oversized") or []:
            for path in component.get("items") or []:
                left[normalize_path(Path(str(path)))] = ("component_too_large", "over 256 tracks")
        for failure in plan.get("batch_preview_failures") or []:
            message = str(failure.get("message") or "")
            failed_paths = [Path(str(path)) for path in failure.get("items") or []]
            if is_transient_message(message) or (
                failed_paths and self._any_unreachable(failed_paths, None)
            ):
                for path in failed_paths:
                    item = by_key.get(normalize_path(path))
                    if item is not None and item.detail.get("storage_rechecks", 0) < _OUTAGE_ROUNDS:
                        storage.append(item)
                        left.pop(normalize_path(path), None)
                    elif item is not None:
                        left[normalize_path(path)] = ("batch_preview_failed", message[:300])
                continue
            for path in failed_paths:
                left[normalize_path(path)] = ("batch_preview_failed", message[:300])
        for key, (outcome, why) in left.items():
            item = by_key.get(key)
            if item is None:
                continue
            state = "not_written" if outcome == "standing_refusal" else "failed"
            detail = {**item.detail, "error" if state == "failed" else "refusal": why}
            if key in refusals:
                detail["refusal_detail"] = refusals[key]
            self._update_item(
                context.tranche_id,
                item.index,
                state=state,
                outcome=outcome,
                detail=detail,
            )
            counts[state] += 1
        handled = {key for key in left if key in by_key}
        handled.update(normalize_path(self._current(item)) for item in storage)
        return handled, counts, storage

    def _store_written(
        self,
        context: _Context,
        item: TrancheItemRow,
        entry: Mapping[str, Any],
        attempt: int,
        result: Mapping[str, Any],
    ) -> str:
        """One item's Full Auto result as its state, outcome and receipt."""

        detail = {**item.detail, "write_attempts": attempt}
        summary = {key: entry.get(key) for key in _FULL_AUTO_DETAIL if entry.get(key) is not None}
        if entry.get("requires_attention"):
            summary["attention"] = full_auto_attention(entry)
        summary["proposed"] = entry.get("proposed")
        summary["current"] = entry.get("current")
        reason = (entry.get("recovery_classification") or {}).get("reason")
        if reason:
            summary["reason"] = reason
        detail["full_auto"] = summary
        detail["batch_run_id"] = result.get("batch_run_id")
        failed = "error" in entry
        written = bool(entry.get("applied")) or bool(entry.get("artwork_embedded_on_hold"))
        target = entry.get("target_path") or entry.get("path")
        if not written and not failed and attempt > 1 and item.frozen_sha256:
            # An earlier attempt (a stopped process) may have written the file; Full Auto now
            # finds its decision written. The frozen hash tells.
            try:
                written = _sha256_file(Path(str(target))) != item.frozen_sha256
            except OSError:
                written = False
            if written:
                detail["written_by_an_earlier_attempt"] = True
        state = "failed" if failed else "written" if written else "not_written"
        outcome = "failed" if failed else str(entry.get("outcome") or "pending")
        batch = entry.get("batch")
        self._update_item(
            context.tranche_id,
            item.index,
            state=state,
            outcome=outcome[:128],
            batch=(int(batch) + 1) if isinstance(batch, int) else item.batch,
            current_path=str(target or item.current_path),
            detail=detail,
        )
        return state

    def _step_pilot_verify(self, context: _Context) -> dict[str, Any]:
        counts: Counter[str] = Counter()
        for item in self._items(context.tranche_id):
            if not item.pilot:
                continue
            # 0.7.93: a file its volume cannot serve now is verified once
            # the storage answers (or the job pauses), never failed for an unreadable read.
            self._outage_guard(context, self._current(item), step="pilot_verify")
            problems = self._verify(item)
            if any(problem.startswith("read_back") for problem in problems) and (
                any(is_transient_message(problem) for problem in problems)
                or self._any_unreachable([self._current(item)], None)
            ):
                self._await_storage(
                    context, [self._current(item)], error=problems[0], step="pilot_verify"
                )
                problems = self._verify(item)
            detail = dict(item.detail)
            detail["verification_problems"] = problems
            # 0.7.87: a decision the file already carried out (Full Auto: nothing to write) and
            # that the file reads back, cover included, passes as already_as_decided.
            verdict = (
                "failed"
                if problems
                else "already_as_decided"
                if _nothing_to_write(item)
                else "passed"
            )
            self._update_item(context.tranche_id, item.index, verification=verdict, detail=detail)
            counts[verdict] += 1
        return dict(sorted(counts.items()))

    def _verify(self, item: TrancheItemRow) -> list[str]:
        """What the tool checks of one pilot item itself (the ledger's visual and Plex QA aside)."""

        detail = item.detail
        full_auto = dict(detail.get("full_auto") or {})
        decided = item.decision_document
        if item.state == "failed":
            return [str(detail.get("error") or full_auto.get("error") or "failed")[:300]]
        if item.state == "skipped":
            return [str(detail.get("problem") or item.outcome or "skipped")]
        problems: list[str] = []
        outcome = item.outcome or ""
        # 0.7.87 (tranche 591592ef, pilot item 2 "Nat King Cole - Mona Lisa"): Full Auto found
        # nothing to write (no_changes, no_changes_plex_synchronized ...) because the file
        # already had the decided values and the reviewed cover; the pilot failed it as
        # decision_not_written and the gate stopped the job. Such a decision is checked by
        # reading the file back, values and cover; only a real mismatch fails.
        already = _nothing_to_write(item)
        if outcome == FRAMES_ONLY_OTHER_CHANGE:
            # 0.7.97 part A: skipped on purpose (its write would change a value);
            # attention for the gate, never a write failure: the file was not touched.
            change = dict(detail.get("other_change") or {})
            return [f"{FRAMES_ONLY_OTHER_CHANGE}: {change.get('reason') or 'a value change'}"[:300]]
        if (
            item.decision in {"candidate", "values"}
            and outcome not in _WRITTEN_OUTCOMES
            and not already
        ):
            problems.append(
                f"decision_not_written: {outcome}"
                + (f" ({full_auto['reason']})" if full_auto.get("reason") else "")
            )
        if item.decision in {"keep", "hold"}:
            expected = "reviewer_kept" if item.decision == "keep" else "reviewer_hold"
            if outcome != expected:
                problems.append(f"decision_not_kept: {outcome}")
        if outcome == "applied" or already:
            problems.extend(self._read_back(item, full_auto))
        cover = decided.get("cover")
        if (
            cover is not None
            and not cover.get("keep_current")
            and item.state in {"written", "not_written"}
        ):
            embedded = bool(
                full_auto.get("artwork_embedded")
                or full_auto.get("artwork_choice_already_embedded")
                or full_auto.get("artwork_embedded_on_hold")
                # 0.7.90 (ruling as): a keep row's current cover stayed on purpose.
                or full_auto.get("artwork_current_cover_kept")
            )
            if already and not full_auto.get("artwork_embedded"):
                # Nothing was written: the file's own front cover must be the decided one.
                mismatch = self._cover_read_back(item, cover, full_auto)
                if mismatch is not None:
                    problems.append(mismatch)
            elif full_auto.get("artwork_choice_not_applied"):
                problems.append(
                    "reviewed_cover_not_applied: "
                    + str(full_auto.get("artwork_choice_not_applied_reason") or "unknown")
                )
            elif full_auto.get("cover_retry_pending"):
                problems.append("reviewed_cover_retry_pending")
            elif not embedded and not self._same_picture_embedded(item, cover):
                # 0.7.91: a front cover that is the decided picture (its bytes, or the same
                # picture at another size: perceptual hashes within the reviewed-cover tolerance)
                # is the decided cover embedded, whatever the item recorded.
                problems.append("reviewed_cover_not_embedded")
        if full_auto.get("album_deferred") or full_auto.get("album_change_deferred"):
            problems.append("album_change_deferred")
        return problems

    def _same_picture_embedded(self, item: TrancheItemRow, cover: Mapping[str, Any]) -> bool:
        """0.7.91: whether the file's embedded front cover is the decided cover: the pin's SHA-256,
        or the same picture (the pin's ``perceptual_hash``, else the reviewed-cover store's bytes
        of the pin, within the reviewed-cover tolerance of the embedded front)."""

        from beatneat.automation.service import (
            _REVIEWED_ARTWORK_PIXEL_TOLERANCE,
            _artwork_perceptual_hash,
            _perceptual_hash_distance,
        )

        try:
            front = read_media_embedded_front_cover(self._current(item))
        except (OSError, RuntimeError, ValueError):
            return False
        if front is None:
            return False
        pins = {
            str(value).strip().lower()
            for value in (cover.get("sha256"), cover.get("image_sha256"))
            if isinstance(value, str) and value.strip()
        }
        if hashlib.sha256(front.data).hexdigest() in pins:
            return True
        embedded = _artwork_perceptual_hash(front.data)
        if embedded is None:
            return False
        decided = cover.get("perceptual_hash")
        if not isinstance(decided, str) or not decided.strip():
            decided = None
            store = self._service._reviewed_cover_store()
            for pin in sorted(pins):
                # 0.7.96 part C (P3-3): the index fingerprint, no decode.
                found = None if store is None else store.fingerprint_for_pin(pin)
                hashed = None if found is None else found.document.get("perceptual_hash")
                if isinstance(hashed, str):
                    decided = hashed
                    break
                stored = None if store is None else store.for_pin(pin)
                if stored is not None:
                    decided = _artwork_perceptual_hash(stored.image.data)
                    break
        if not decided:
            return False
        try:
            return _perceptual_hash_distance(embedded, decided) <= _REVIEWED_ARTWORK_PIXEL_TOLERANCE
        except (TypeError, ValueError):
            return False

    def _cover_read_back(
        self, item: TrancheItemRow, cover: Mapping[str, Any], full_auto: Mapping[str, Any]
    ) -> str | None:
        """0.7.87: None when the file's embedded front cover is the decided cover (the pin's
        SHA-256, or the bytes Full Auto found already embedded); else the problem."""

        path = self._current(item)
        try:
            front = read_media_embedded_front_cover(path)
        except (OSError, RuntimeError, ValueError) as error:
            return f"read_back_cover_failed: {type(error).__name__}: {error}"[:300]
        if front is None:
            return "reviewed_cover_not_embedded: the file has no front cover"
        digest = hashlib.sha256(front.data).hexdigest()
        accepted = {
            str(value).strip().lower()
            for value in (
                cover.get("sha256"),
                cover.get("image_sha256"),
                full_auto.get("artwork_choice_payload_sha256"),
            )
            if isinstance(value, str) and value.strip()
        }
        if digest in accepted:
            return None
        if full_auto.get("artwork_choice_already_embedded") and not full_auto.get(
            "artwork_choice_payload_sha256"
        ):
            # Full Auto compared the bytes it would write with this front cover itself.
            return None
        return (
            f"read_back_cover: the file's front cover (SHA-256 {digest[:16]}...) is not the "
            "decided cover"
        )

    def _read_back(self, item: TrancheItemRow, full_auto: Mapping[str, Any]) -> list[str]:
        path = self._current(item)
        try:
            record = inspect_media(path).to_record()
        except Exception as error:
            return [f"read_back_failed: {type(error).__name__}: {error}"[:300]]
        if record.get("status") == "error":
            return [f"read_back_failed: {record.get('error_message')}"[:300]]
        problems: list[str] = []
        proposed = dict(full_auto.get("proposed") or {})
        not_written = dict(proposed.get("not_written") or {})
        expected = {
            name: proposed.get(name)
            for name in ("title", "artist", "album", "date")
            if proposed.get(name) is not None and name not in not_written
        }
        values = item.decision_document.get("values") if item.decision == "values" else None
        locked = set(item.decision_document.get("locks") or [])
        for name, value in dict(values or {}).items():
            if (
                name in {"title", "artist", "album", "album_artist", "date", "genre", "composer"}
                and name not in locked
            ):
                expected[name] = value
        for name, value in expected.items():
            actual = record.get(name)
            if metadata_values_differ(None if actual is None else str(actual), str(value)):
                problems.append(
                    f"read_back_{name}: the file has {actual!r}, the decision {value!r}"
                )
        # 0.7.96 (part A): a values row's track and disc numbers are read back too.
        # A track-only row (e.g. "Sweet Dreams", track 5 -> 6 of 10) that Full Auto
        # found nothing to write for had passed as already_as_decided while the file kept 5.
        if values:
            problems.extend(_positions_read_back(values, record, locked))
        # 0.7.96 part B: a cleared field is gone; a frames-only row's (cl) frames
        # agree with the album.
        for name in item.decision_document.get("clear") or ():
            fields = {
                "date": ("date",),
                "genre": ("genre",),
                "track": ("track_number",),
                "disc": ("disc_number",),
            }.get(str(name), ())
            present = [field for field in fields if record.get(field) not in (None, "")]
            if present:
                problems.append(f"read_back_cleared_{name}: the file still has {name}")
        if item.decision_document.get("frames_only"):
            problems.extend(_stale_frame_problems(path, record))
        return problems

    def _step_gate(self, context: _Context) -> dict[str, Any]:
        """0.7.94 (part A, P1): each pilot problem is a ``write_failure`` (the write failed or
        reads back wrong), ``attention`` (a cover a retry can still fix with the tags verified,
        an album change deferred for its cover, a file changed since the review and skipped) or
        ``transient`` (storage or Plex unreachable); with ``tranche_gate_counts``
        ``write_failures`` (the default) only write failures count toward
        ``tranche_gate_max_failures``, with ``all_problems`` every problem does (0.7.93)."""

        pilot = [item for item in self._items(context.tranche_id) if item.pilot]
        if not pilot:
            return {"result": "no_pilot"}
        classified: dict[str, list[dict[str, Any]]] = {
            "write_failure": [],
            "attention": [],
            "transient": [],
        }
        for item in pilot:
            kind, problems = gate_problem_class(item)
            if kind is None:
                continue
            classified[kind].append(
                {"index": item.index, "path": item.current_path, "problems": problems}
            )
        counts = str(context.settings.get("gate_counts") or DEFAULT_GATE_COUNTS)
        failures = (
            classified["write_failure"]
            if counts == DEFAULT_GATE_COUNTS
            else sorted(
                [*classified["write_failure"], *classified["attention"], *classified["transient"]],
                key=lambda entry: int(entry["index"]),
            )
        )
        threshold = int(context.settings["gate_max_failures"])
        passed = len(failures) <= threshold
        summary: dict[str, Any] = {
            "pilot_count": len(pilot),
            "failure_count": len(failures),
            "max_failures": threshold,
            "counts": counts,
            "failures": failures[:100],
            "problem_classes": {kind: len(entries) for kind, entries in classified.items()},
            "attention": classified["attention"][:100],
            "transient": classified["transient"][:100],
            "result": "passed" if passed else "overridden",
        }
        if not passed and not context.continue_after_gate:
            raise _Stop("gate", status="gate_failed", summary={**summary, "result": "failed"})
        if passed and context.stop_after_pilot:
            clean = not classified["attention"] and not classified["transient"]
            auto = str(context.settings.get("pilot_auto_continue") or DEFAULT_PILOT_AUTO_CONTINUE)
            if auto == "when_clean" and clean:
                # 0.7.94 (part A, P1): tranche_pilot_auto_continue when_clean: a passing pilot
                # without an attention item goes on to the rest without the visual check.
                summary["auto_continued"] = True
            else:
                summary["pause_after"] = PILOT_REVIEW
        return summary

    def _step_plex(self, context: _Context) -> dict[str, Any]:
        """Part B's Plex check of every written file (``plex.check``: the exact path, a renamed
        file's new item, multi-part items, Various Artists originals); with automatic Plex sync
        the files that differ go through the paced re-sync engine and are checked again; the
        folders Plex never listed are diagnosed (``plex.check.folder``)."""

        service = self._service
        settings = service._settings()
        written = [item for item in self._items(context.tranche_id) if item.state == "written"]
        if not written:
            return {"status": "nothing_written"}
        if not settings.plex_enabled:
            return {
                "status": "skipped",
                "reason": "plex_disabled",
                "written": len(written),
                **self._post_write_audits(context, written),
            }
        timing: dict[str, float] = {}
        try:
            # 0.7.96 part C (tranche_plex_rechecks plex_step): the batches left
            # their delayed re-checks here. The check below compares every written file (posters
            # included) and re-syncs what differs: their metadata rounds and poster checks, once.
            # It starts at least one settle delay after the batches' Plex verdict, and renamed
            # files are resolved again by their path, as the delayed rounds did.
            started = time.monotonic()
            settled = self._settle_deferred(context, written)
            timing["deferred_wait_seconds"] = time.monotonic() - started
            started = time.monotonic()
            summary = self._plex_check_and_resync(context, written)
            timing["check_and_resync_seconds"] = time.monotonic() - started
            if settled is not None:
                summary["delayed_recheck"] = settled
        except _Stop:
            raise
        except Exception as error:
            # 0.7.94 (part A, F8): Plex did not answer (after the client's own read retries):
            # the job pauses here with every item kept, and the server resumes it when Plex
            # answers (tranche_plex_outage "fail": the step fails, as until 0.7.93).
            if plex_outage(error) and settings.tranche_plex_outage == "pause_and_resume":
                self._pause_for_plex(context, error)
            raise
        started = time.monotonic()
        audits = self._post_write_audits(context, written)
        timing["audits_seconds"] = time.monotonic() - started
        # 0.7.96 part C: where the plex step's time went (0.7.94 kept a total).
        context.note_timing("plex", {key: round(value, 3) for key, value in timing.items()})
        return {**summary, **audits}

    def _settle_deferred(
        self, context: _Context, written: Sequence[TrancheItemRow]
    ) -> dict[str, Any] | None:
        """Wait until one settle delay has passed since the latest Plex verdict of a batch that
        deferred its re-checks to this step, then forget the renamed files' cached Plex
        identities; None when no batch deferred."""

        latest: datetime | None = None
        renamed: list[Path] = []
        count = 0
        for item in written:
            deferred = (item.detail.get("full_auto") or {}).get("plex_delayed_recheck_deferred")
            if not isinstance(deferred, Mapping) or deferred.get("to") != "plex_step":
                continue
            try:
                moment = datetime.fromisoformat(str(deferred.get("verdict_at")))
            except ValueError:
                continue
            count += 1
            latest = moment if latest is None or moment > latest else latest
            current = self._current(item)
            if normalize_path(current) != normalize_path(Path(item.path)):
                renamed.append(current)
        if latest is None:
            return None
        service = self._service
        delay = max(0.0, float(service._plex_recheck_delay_seconds()))
        deadline = latest + timedelta(seconds=delay)
        context.report(0, 1, "plex: one settle delay after the batches' Plex work")
        waited = 0.0
        while (remaining := (deadline - _utc_now()).total_seconds()) > 0:
            if context.cancelled():
                raise _Stop("stopped")
            step = min(1.0, remaining)
            _sleep(step)
            waited += step
        document: dict[str, Any] = {
            "deferred_to": "plex_step",
            "deferred_count": count,
            "waited_seconds": round(waited, 3),
            "renamed_count": len(renamed),
        }
        if renamed:
            # Plex can re-add a renamed file as a new item after the batch verified the old
            # one; the check resolves these by their physical path, not the cached identity.
            try:
                _settings, _client, mapper = service._configured_plex()
                document["renamed_reverified"] = service._forget_plex_path_identities(
                    mapper, renamed
                )
            except Exception as error:  # the check still runs and reports
                document["renamed_reverify_error"] = f"{type(error).__name__}: {error}"[:300]
        return document

    def _pause_for_plex(self, context: _Context, error: object) -> None:
        context.plex_unreachable = {
            "since": utc_now(),
            "step": "plex",
            "error": str(error)[:500],
        }
        raise _Stop(
            PLEX_UNREACHABLE,
            status="paused",
            summary={"stop_reason": PLEX_UNREACHABLE, "plex_unreachable": context.plex_unreachable},
        )

    def _plex_check_and_resync(
        self, context: _Context, written: Sequence[TrancheItemRow]
    ) -> dict[str, Any]:
        service = self._service
        settings = service._settings()
        by_path = {normalize_path(self._current(item)): item for item in written}
        paths = [self._current(item) for item in written]
        statuses: Counter[str] = Counter()
        found: dict[str, dict[str, Any]] = {}
        folders: list[str] = []
        # 0.7.96 part B: written files whose tags Plex did not take.
        ignored: list[str] = []
        for start in range(0, len(paths), PLEX_CHECK_CHUNK):
            if context.cancelled():
                raise _Stop("stopped")
            check = service.plex_check(
                paths[start : start + PLEX_CHECK_CHUNK], is_cancelled=context.is_cancelled
            )
            if check.get("cancelled"):
                raise _Stop("stopped")
            if (
                check.get("errors")
                and settings.tranche_plex_outage == "pause_and_resume"
                and not service.plex_answers()
            ):
                # 0.7.94 (part A, F8): reads that failed while Plex does not answer: a check
                # of nothing; pause instead of storing "not checked" for every item.
                self._pause_for_plex(context, "; ".join(map(str, check["errors"]))[:500])
            for entry in check.get("items") or []:
                key = normalize_path(Path(str(entry.get("requested_path") or entry.get("path"))))
                found[key] = {
                    "status": entry.get("status"),
                    **{
                        name: entry.get(name)
                        for name in ("rekeyed", "rating_key", "rating_key_before", "differences")
                        if entry.get(name)
                    },
                }
            folders.extend(str(folder) for folder in check.get("not_in_plex_folders") or [])
            ignored.extend(str(entry["path"]) for entry in check.get("ignored_tags") or [])
        resync: dict[str, Any] | None = None
        retry: set[str] = set()
        resynchronized = 0
        resync_paths = [
            str(self._current(by_path[key]))
            for key, document in found.items()
            if key in by_path and document.get("status") in set(DEFAULT_RESYNC_STATUSES)
        ]
        if resync_paths and settings.plex_sync_mode == "automatic":
            # The job is the operator's confirmed write; the re-sync engine needs no second
            # confirmation (part B's plex.check.resync.execute runs the same engine).
            resync = service._plex_check().resync_paths(
                resync_paths,
                fields=None,
                # 0.7.93 (F5): each row publishes only what its write may (a preserved release:
                # title, artist and perhaps the date; a held row's cover-only write: the cover),
                # as Full Auto's own Plex sync does.
                field_scopes={
                    path: scope
                    for path in resync_paths
                    if (scope := plex_field_scope(by_path[normalize_path(Path(path))])) is not None
                },
                batch_size=settings.plex_check_resync_batch_size,
                pause_seconds=settings.plex_check_resync_pause_seconds,
                verify=settings.plex_check_resync_verify,
                is_cancelled=context.is_cancelled,
            )
            remaining = {
                normalize_path(Path(str(path)))
                for path in ((resync.get("verification") or {}).get("remaining_paths") or [])
            }
            verified = bool(resync.get("verification")) and "error" not in (
                resync.get("verification") or {}
            )
            retry = {
                normalize_path(path)
                for batch in resync.get("remaining_batches") or ()
                for path in batch["paths"]
            }
            if not retry and resync.get("status") != "completed":
                retry.update(map(normalize_path, resync_paths))
            for path in resync_paths:
                key = normalize_path(Path(path))
                if key in retry:
                    continue
                resynchronized += 1
                document = found.get(key, {})
                document["resynchronized"] = True
                if verified and key not in remaining:
                    document["status"] = "synchronized"
                found[key] = document
        # 0.7.96 part B: tracks Plex still keeps in containers that disagree with
        # their tags (album splits are not resynced; misfiles a resync left) are regrouped under
        # plex_regroup_after_write; the resync regrouped those it synced already.
        regroup: dict[str, Any] | None = None
        apart = [
            str(self._current(by_path[key]))
            for key, document in found.items()
            if key in by_path
            and key not in retry
            and document.get("status") in {"album_split", "misfiled", "va_split", "different"}
        ]
        if apart and settings.plex_regroup_after_write != "off":
            try:
                regroup = service._plex_regroup().after_resync(
                    [Path(path) for path in apart], origin="library.tranche.execute"
                )
            except Exception as error:  # the regroup is a follow-up; the step stands
                regroup = {"error": f"{type(error).__name__}: {error}"[:500]}
        resync_verification = (resync or {}).get("verification") or {}
        not_in_plex_after_scan = list(resync_verification.get("not_in_plex_after_scan") or [])
        if regroup is None and isinstance(resync_verification.get("regroup"), dict):
            regroup = resync_verification["regroup"]
        for key, item in by_path.items():
            document = found.get(key, {"status": "not_checked"})
            statuses[str(document.get("status"))] += 1
            self._update_item(
                context.tranche_id, item.index, detail={**item.detail, "plex": document}
            )
        diagnosis: dict[str, Any] | None = None
        if folders:
            try:
                diagnosis = service.diagnose_plex_folders([Path(folder) for folder in folders[:16]])
            except Exception as error:  # the diagnosis is advisory
                diagnosis = {"error": f"{type(error).__name__}: {error}"[:500]}
        return {
            "status": "checked",
            **dict(sorted(statuses.items())),
            "resynchronized": resynchronized,
            "resync_status": None if resync is None else resync.get("status"),
            "not_in_plex_folders": folders[:100],
            **({"folder_diagnosis": diagnosis} if diagnosis is not None else {}),
            # 0.7.96 part B.
            "not_in_plex_after_scan": not_in_plex_after_scan[:200],
            "plex_ignored_tags": ignored[:200],
            **({"regroup": regroup} if regroup is not None else {}),
        }

    def _post_write_audits(
        self, context: _Context, written: Sequence[TrancheItemRow]
    ) -> dict[str, Any]:
        """0.7.94 (part A, F8, ``tranche_post_write_audits`` ``report``): the audits run by hand
        hours after each group until 0.7.93, over what this job wrote, report only (nothing is
        written): ``library.spelling_splits.audit`` (source stored: the plex step's own
        observations), the approved copies that contradict a decision of this job's tracks
        (``library.approved_contradictions.audit``, 0.7.93's authority) and the placeholders of
        its files (``library.approved_placeholders.audit``). Each reports its count, a bounded
        list and, when it proposes rewrites, the follow-up preview's confirmation."""

        if self._service._settings().tranche_post_write_audits != "report" or not written:
            return {}
        paths = [self._current(item) for item in written]
        audits: dict[str, Any] = {}
        for name, run in (
            ("spelling_splits", self._audit_spelling_splits),
            ("approved_contradictions", self._audit_contradictions),
            ("placeholders", self._audit_placeholders),
        ):
            if context.cancelled():
                raise _Stop("stopped")
            try:
                audits[name] = run(paths)
            except _Stop:
                raise
            except Exception as error:  # an audit is a report; it never fails the job
                audits[name] = {"error": f"{type(error).__name__}: {error}"[:500]}
        return {"audits": audits}

    def _audit_spelling_splits(self, paths: Sequence[Path]) -> dict[str, Any]:
        service = self._service
        audit = service.spelling_splits_audit(
            paths=list(paths), source="stored", limit=min(5_000, max(1, len(paths)))
        )
        items = list(audit.get("items") or [])
        proposed = [str(item["path"]) for item in items if item.get("proposed")]
        document: dict[str, Any] = {
            "count": int(audit.get("count") or len(items)),
            "proposed_count": len(proposed),
            "paths": [str(item.get("path")) for item in items[:_AUDIT_LIST]],
        }
        if proposed:
            preview = service.preview_spelling_splits_rewrite(
                paths=[Path(path) for path in proposed], source="stored"
            )
            document["follow_up"] = {
                "operation": "library.spelling_splits.rewrite.execute",
                "arguments": {"paths": proposed[:500], "source": "stored"},
                "confirmation_id": preview.get("confirmation_id"),
            }
        return document

    def _audit_contradictions(self, paths: Sequence[Path]) -> dict[str, Any]:
        wanted = {str(path).casefold() for path in paths}
        items = [
            item
            for item in _scoped_contradictions(self._service, wanted)
            if str(item.get("path") or "").casefold() in wanted
            or str(item.get("decided_by_path") or "").casefold() in wanted
        ]
        proposed = [str(item["path"]) for item in items if item.get("proposed")]
        document: dict[str, Any] = {
            "count": len(items),
            "proposed_count": len(proposed),
            "needs_review_count": sum(bool(item.get("needs_review")) for item in items),
            "paths": [str(item.get("path")) for item in items[:_AUDIT_LIST]],
        }
        if proposed:
            preview = self._service.preview_approved_contradictions_rewrite(
                paths=[Path(path) for path in proposed[:500]], limit=min(500, len(proposed))
            )
            document["follow_up"] = {
                "operation": "library.approved_contradictions.rewrite.execute",
                "arguments": {"paths": proposed[:500]},
                "confirmation_id": preview.get("confirmation_id"),
            }
        return document

    def _audit_placeholders(self, paths: Sequence[Path]) -> dict[str, Any]:
        audit = self._service.approved_placeholders_audit(
            paths=list(paths), limit=min(5_000, max(1, len(paths)))
        )
        items = list(audit.get("items") or [])
        return {
            "count": int(audit.get("count") or len(items)),
            "paths": [str(item.get("path")) for item in items[:_AUDIT_LIST]],
            **(
                {
                    "follow_up": {
                        "operation": "library.deep_research",
                        "arguments": {
                            "paths": [str(item.get("path")) for item in items[:500]],
                        },
                    }
                }
                if items
                else {}
            ),
        }

    def _step_finish(self, context: _Context) -> dict[str, Any]:
        service = self._service
        items = self._items(context.tranche_id)
        deferred = [
            item
            for item in items
            if (item.detail.get("full_auto") or {}).get("album_deferred")
            or (item.detail.get("full_auto") or {}).get("album_change_deferred")
        ]
        deferred = [item for item in deferred if not item.detail.get("finish")]
        counts: Counter[str] = Counter()
        if deferred:
            if context.cancelled():
                raise _Stop("stopped")
            before = {item.index for item in deferred}
            for state, total in self._write_planned(context, deferred, phase="finish").items():
                counts[f"album_deferred_{state}"] += total
            for item in self._items(context.tranche_id):
                if item.index in before:
                    detail = dict(item.detail)
                    detail["finish"] = {"kind": "album_deferred", "outcome": item.outcome}
                    self._update_item(context.tranche_id, item.index, detail=detail)
        retries = [
            item
            for item in self._items(context.tranche_id)
            if (item.detail.get("full_auto") or {}).get("cover_retry_pending")
            and not item.detail.get("finish_cover")
        ]
        if retries:
            if context.cancelled():
                # 0.7.92: the deferred albums above are finished and marked; the retries wait.
                raise _Stop("stopped")
            paths = [self._current(item) for item in retries]
            try:
                preview = service.preview_cover_retries(paths)
                result = service.execute_cover_retries(
                    paths, confirmation_id=str(preview["confirmation_id"])
                )
                by_path = {
                    normalize_path(Path(str(entry.get("path")))): entry
                    for entry in result.get("items") or []
                    if isinstance(entry, Mapping)
                }
            except Exception as error:
                by_path = {}
                counts["cover_retry_error"] += len(retries)
                for item in retries:
                    self._update_item(
                        context.tranche_id,
                        item.index,
                        detail={
                            **item.detail,
                            "finish_cover": {
                                "status": "error",
                                "error": f"{type(error).__name__}: {error}"[:500],
                            },
                        },
                    )
            for path, item in zip(paths, retries, strict=True):
                entry = by_path.get(normalize_path(path))
                if entry is None:
                    continue
                status = str(entry.get("status") or "unknown")
                finish_cover: dict[str, Any] = {"status": status, "reason": entry.get("reason")}
                verification = entry.get("verification")
                if isinstance(verification, Mapping):
                    # 0.7.94 (part A): the retried file's front checked against its pin.
                    finish_cover["verification"] = dict(verification)
                    if verification.get("status") == "mismatch":
                        counts["cover_retry_mismatch"] += 1
                fields: dict[str, Any] = {"detail": {**item.detail, "finish_cover": finish_cover}}
                if status in {"embedded"} and item.state != "written":
                    fields["state"] = "written"
                self._update_item(context.tranche_id, item.index, **fields)
                counts[f"cover_retry_{status}"] += 1
        summary: dict[str, Any] = dict(sorted(counts.items()))
        retry = self._retry_round(context)
        if retry is not None:
            summary["retry_round"] = retry
        return summary or {"nothing_to_finish": True}

    # ---- the retry round (0.7.94 part A, P2) ---------------------------------------------------
    def _retryable(self, context: _Context, item: TrancheItemRow) -> str | None:
        """Why ``item`` is retried once in the finish step (its class), or None: a planning
        failure (``not_planned``, ``batch_preview_failed``, ``batch_changed``), a failure whose
        error is transient (storage or Plex unreachable), or a standing refusal an outage
        explains (its message names a transient error, or it was last seen while this run waited
        for its storage). Every other failure, a skip (a file changed since its review) and an item
        already retried are not."""

        if item.detail.get("retry_round"):
            return None
        outcome = item.outcome or ""
        if item.state == "failed":
            if outcome in _RETRY_OUTCOMES:
                return outcome
            full_auto = item.detail.get("full_auto") or {}
            error = " ".join(
                str(value) for value in (item.detail.get("error"), full_auto.get("error")) if value
            )
            return "transient_failure" if error and is_transient_message(error) else None
        if (
            item.state == "not_written"
            and outcome == "source_recovery_required"
            and self._service._settings().tranche_source_checks == "run_missing"
            and self._source_checks_missing(item)
        ):
            # 0.7.97 part A (P3-4): audit (or fingerprint), then retry.
            return "audit_missing"
        if item.state == "not_written" and outcome == "standing_refusal":
            refusal = item.detail.get("refusal_detail") or {}
            text = f"{item.detail.get('refusal') or ''} {refusal.get('message') or ''}"
            # Only one an outage explains: its message names a transient error, or it was last
            # seen while this run waited for its storage (0.7.93 records no outage refusal, so
            # these are older ones; retry_refused takes in the rest).
            if is_transient_message(text) or self._seen_during_an_outage(
                context, str(refusal.get("last_seen") or "")
            ):
                return "standing_refusal_outage"
        return None

    def _source_checks_missing(self, item: TrancheItemRow) -> bool:
        """0.7.97 part A (P3-4): the item's file was never integrity-audited or has
        no usable fingerprint (a check the retry round can run)."""

        with self._service.session_factory() as session:
            record = InventoryRepository(session).get_by_path(self._current(item))
        if record is None:
            return False
        state = getattr(record.fingerprint_state, "value", record.fingerprint_state)
        anchored = bool(getattr(record, "current_fingerprint_id", None))
        return record.integrity_class in {"not_checked", "outdated"} or (
            state in {"not_started", "failed"} and not anchored
        )

    @staticmethod
    def _seen_during_an_outage(context: _Context, seen: str) -> bool:
        """Whether a refusal's last sighting falls in one of this run's storage waits (from 10
        minutes before a wait to 10 minutes after it)."""

        if not seen or not context.outages:
            return False
        try:
            when = datetime.fromisoformat(seen)
        except ValueError:
            return False
        margin = timedelta(minutes=10)
        for outage in context.outages:
            try:
                started = datetime.fromisoformat(str(outage.get("at")))
            except ValueError:
                continue
            waited = timedelta(seconds=float(outage.get("waited_seconds") or 0.0))
            if started - margin <= when <= started + waited + margin:
                return True
        return False

    def _retry_round(self, context: _Context) -> dict[str, Any] | None:
        """``tranche_retry_round`` ``once``: the rows that failed or were refused for a
        transient reason are planned and written once more, after a storage re-check (the rows a
        read failure marked are read again) and a Plex check (a Plex that does not answer pauses
        the job, ``plex_unreachable``); a row whose file changed since its freeze is skipped
        (``source_changed_since_review``). Standing refusals are taken in again
        (``retry_refused``). Returns ``retried``, ``written``, ``still_failed`` (and the skips)."""

        service = self._service
        settings = service._settings()
        if settings.tranche_retry_round != "once":
            return None
        items = self._items(context.tranche_id)
        candidates = [(item, why) for item in items if (why := self._retryable(context, item))]
        if not candidates:
            return None
        if context.cancelled():
            raise _Stop("stopped")
        if (
            settings.plex_enabled
            and settings.tranche_plex_outage == "pause_and_resume"
            and not service.plex_answers()
        ):
            self._pause_for_plex(context, "Plex did not answer before the retry round")
        targets: list[TrancheItemRow] = []
        stale: list[int] = []
        classes: Counter[str] = Counter()
        for item, why in candidates:
            current = self._current(item)
            detail = {**item.detail, "retry_round": {"class": why, "previous": item.outcome}}
            if item.frozen_sha256:
                try:
                    digest = self._read_hash(context, current, step="finish")
                except OSError:
                    digest = None
                if digest != item.frozen_sha256:
                    # A stale source is skipped, as the freeze skips it.
                    detail["retry_round"]["skipped"] = "source_changed_since_review"
                    self._update_item(
                        context.tranche_id,
                        item.index,
                        state="skipped",
                        outcome="source_changed_since_review",
                        detail=detail,
                    )
                    stale.append(item.index)
                    continue
            self._update_item(context.tranche_id, item.index, state="recorded", detail=detail)
            classes[why] += 1
            targets.append(item)
        if not targets:
            return {"retried": 0, "written": 0, "still_failed": [], "skipped_stale": stale}
        paths = [self._current(item) for item in targets]
        self._recheck_sources(paths)
        missing = [
            self._current(item)
            for item, why in candidates
            if why == "audit_missing" and item.index in {target.index for target in targets}
        ]
        if missing:
            # 0.7.97 part A (P3-4): the missing audits and fingerprints first.
            self._run_source_checks(missing, context)
        refreshed = self._fresh(context, targets)
        previous = context.retry_refused
        context.retry_refused = previous or any(
            why in {"standing_refusal_outage", "audit_missing"} for why in classes
        )
        try:
            counts = self._write_planned(context, refreshed, phase="retry")
        finally:
            context.retry_refused = previous
        after = {row.index: row for row in self._items(context.tranche_id)}
        written = [
            index for index in (item.index for item in targets) if after[index].state == "written"
        ]
        still = [
            {
                "index": index,
                "path": after[index].current_path,
                "state": after[index].state,
                "outcome": after[index].outcome,
            }
            for index in (item.index for item in targets)
            if after[index].state != "written"
        ]
        return {
            "retried": len(targets),
            "classes": dict(sorted(classes.items())),
            "written": len(written),
            "counts": dict(sorted(counts.items())),
            "still_failed": still[:200],
            "still_failed_count": len(still),
            "skipped_stale": stale,
        }

    def _step_unwritten(self, context: _Context) -> dict[str, Any]:
        counts: Counter[str] = Counter()
        changed: list[str] = []
        missing: list[str] = []
        items = self._items(context.tranche_id)
        for number, item in enumerate(items, start=1):
            if item.state == "written" or item.unwritten_check is not None:
                continue
            # 0.7.92: a stop is honoured between any two files (each check is one update).
            if context.cancelled():
                raise _Stop("stopped")
            context.report(number, len(items), "unwritten")
            reference = item.frozen_sha256
            if item.state == "skipped" and item.decision_document.get("sha256"):
                reference = str(item.decision_document["sha256"])
            if reference is None:
                counts["not_frozen"] += 1
                continue
            path = self._current(item)
            try:
                digest = self._read_hash(context, path, step="unwritten")
            except OSError:
                check = "missing"
                missing.append(str(path))
            else:
                check = "unchanged" if digest == reference else "changed"
                if check == "changed":
                    changed.append(str(path))
            self._update_item(context.tranche_id, item.index, unwritten_check=check)
            counts[check] += 1
        return {
            **dict(sorted(counts.items())),
            "changed_paths": changed[:200],
            "missing_paths": missing[:200],
        }

    def _step_receipt(self, context: _Context) -> dict[str, Any]:
        # 0.7.94 (part A, F3): the query-planner statistics after the job's writes (bounded;
        # a failure is only reported).
        optimize = getattr(self._service, "optimize_database", None)
        statistics = optimize(reason="tranche") if callable(optimize) else None
        job = self._job(context.tranche_id)
        items = self._items(context.tranche_id)
        with self._service.session_factory() as session:
            counts = TrancheJobRepository(session).item_counts(context.tranche_id)
        by_decision: dict[str, Counter[str]] = {}
        operations: dict[str, int] = Counter()
        attention: list[dict[str, Any]] = []
        undoable: list[str] = []
        numbered_names: list[dict[str, Any]] = []
        same_audio: list[dict[str, Any]] = []
        title_rows: list[dict[str, Any]] = []
        for item in items:
            by_decision.setdefault(item.decision, Counter())[item.outcome or item.state] += 1
            full_auto = item.detail.get("full_auto") or {}
            if (full_auto.get("backup_retained") or full_auto.get("undo")) and full_auto.get(
                "metadata_operation_id"
            ):
                # Original or verified tag history. Older receipts may have neither.
                undoable.append(str(full_auto["metadata_operation_id"]))
            numbered = full_auto.get("filename_numbered")
            if isinstance(numbered, Mapping):
                # 0.7.97 part A (P3-8, ruling dh): reported, with the title row a
                # repeated title takes.
                numbered_names.append({"index": item.index, **dict(numbered)})
                if isinstance(numbered.get("title_row"), Mapping):
                    title_rows.append(dict(numbered["title_row"]))
            collision = full_auto.get("filename_collision")
            if isinstance(collision, Mapping) and collision.get("class") == "same_audio":
                same_audio.append(
                    {
                        "index": item.index,
                        "path": item.current_path,
                        "occupant": collision.get("path"),
                    }
                )
            if full_auto.get("metadata_operation_id"):
                operations["metadata"] += 1
            if full_auto.get("filename_operation_id"):
                operations["filename"] += 1
            operations["artwork"] += len(full_auto.get("artwork_operation_ids") or [])
            reasons = []
            if item.state in {"failed", "skipped"}:
                reasons.append(item.outcome or item.state)
            if item.outcome == FRAMES_ONLY_OTHER_CHANGE:
                reasons.append(FRAMES_ONLY_OTHER_CHANGE)
            if item.verification == "failed":
                reasons.append("pilot_verification_failed")
            if item.unwritten_check in {"changed", "missing"}:
                reasons.append(f"unwritten_{item.unwritten_check}")
            plex = item.detail.get("plex") or {}
            if plex.get("status") not in {None, "synchronized"}:
                reasons.append(f"plex_{plex.get('status')}")
            finish_cover = item.detail.get("finish_cover") or {}
            if (finish_cover.get("verification") or {}).get("status") == "mismatch":
                # 0.7.94 (part A): the cover retry left another picture on the file.
                reasons.append("cover_retry_mismatch")
            causes: list[dict[str, str]] = []
            if full_auto.get("requires_attention") and item.state == "written":
                # 0.7.85: what the attention was (release positions to check, a file name
                # taken, a cover retry ...), not only that there was one.
                causes = list(full_auto.get("attention") or []) or [
                    {"code": "unspecified", "message": "Full Auto asked for attention."}
                ]
                reasons.extend(f"full_auto_{cause['code']}" for cause in causes)
            if reasons:
                entry: dict[str, Any] = {
                    "index": item.index,
                    "path": item.current_path,
                    "decision": item.decision,
                    "reasons": list(dict.fromkeys(reasons)),
                }
                if causes:
                    entry["full_auto_attention"] = causes
                if item.detail.get("other_change"):
                    # 0.7.97 part A: the value Apply would have written.
                    entry["other_change"] = item.detail["other_change"]
                attention.append(entry)
        steps = job.steps
        written_count = sum(item.state == "written" for item in items)
        damaged = [
            self._current(item) for item in items if item.outcome == "source_recovery_required"
        ]
        needs_good_copy: list[dict[str, Any]] = []
        if damaged:
            # 0.7.97 part A (P3-5, tranche_damaged_source_report): each damaged
            # source with its fingerprint twins and same-song copies ranked by quality, and a
            # follow-up duplicates preview (never automatic).
            from beatneat.application.replacement_copies import replacement_candidates

            settings = self._service._settings()
            try:
                needs_good_copy = replacement_candidates(
                    self._service.session_factory,
                    damaged,
                    with_candidates=settings.tranche_damaged_source_report == "with_candidates",
                    alignment_seconds=float(settings.fingerprint_alignment_max_seconds),
                    duration_tolerance_seconds=float(
                        settings.duplicate_copies_duration_tolerance_seconds
                    ),
                    # 0.7.98 part B (replacement_copy_search): managed recovery and
                    # the shares' recycle bins too.
                    recovery_folders=self._service._replacement_search_folders(),
                    # 0.8.61: a music video is no replacement for a song (Leave out).
                    video_tracks=settings.duplicate_copies_video_tracks,
                )
            except (OSError, ValueError, RuntimeError, SQLAlchemyError) as error:
                needs_good_copy = [{"error": f"{type(error).__name__}: {error}"[:300]}]
        return {
            # 0.7.94 (part A, F9): where the job's time went, per step and per written track.
            "timing": receipt_timing(steps, written_count),
            "database_statistics": statistics,
            "tranche_id": job.tranche_id,
            "name": job.name,
            "item_count": job.item_count,
            "states": counts.get("state", {}),
            "decisions": counts.get("decision", {}),
            "outcomes": counts.get("outcome", {}),
            "by_decision": {
                key: dict(sorted(value.items())) for key, value in sorted(by_decision.items())
            },
            "written_count": sum(item.state == "written" for item in items),
            "not_written_count": sum(item.state == "not_written" for item in items),
            "failed_count": sum(item.state == "failed" for item in items),
            "skipped_count": sum(item.state == "skipped" for item in items),
            "pilot": {
                "count": sum(item.pilot for item in items),
                "verification": counts.get("verification", {}),
                "gate": (steps.get("gate") or {}).get("summary"),
            },
            "plex": (steps.get("plex") or {}).get("summary"),
            # 0.7.94 (part A, P2): the finish step's retry round (retried, written, still failed).
            "retry_round": ((steps.get("finish") or {}).get("summary") or {}).get("retry_round"),
            # 0.7.94 (part A, F8): the post-write audits of the plex step (report only).
            "audits": ((steps.get("plex") or {}).get("summary") or {}).get("audits"),
            "finish": (steps.get("finish") or {}).get("summary"),
            "unwritten_check": (steps.get("unwritten") or {}).get("summary"),
            "operations": dict(operations),
            # 0.7.97 part A: the writes whose verified backup was kept (frames-only
            # writes under frames_only_backup = retain), each undone by review.undo of its id.
            "undo": {
                "count": len(undoable),
                "per_item": "review.undo",
                "operation_ids": undoable,
                **(
                    {
                        "bulk": {
                            "operation": "library.stale_frames.rewrite.undo",
                            "arguments": {"operation_ids": undoable},
                        }
                    }
                    if undoable
                    else {}
                ),
            },
            "frames_only_skipped": sum(item.outcome == FRAMES_ONLY_OTHER_CHANGE for item in items),
            # 0.7.97 part A (P3-5): damaged sources and their replacement copies.
            "needs_good_copy": needs_good_copy,
            "needs_good_copy_count": len(damaged),
            # 0.7.97 part A (P3-6, write_display_only_spelling): the rows whose
            # decided spelling differed only in display, written or (under never) skipped.
            "display_equal_written": sum(
                bool((item.detail.get("full_auto") or {}).get("display_equal_written"))
                for item in items
            ),
            "display_equal_skipped": sum(
                bool((item.detail.get("full_auto") or {}).get("display_equal_skipped"))
                for item in items
            ),
            # 0.7.97 part A (P3-8, tranche_filename_collisions; ruling dh): writes
            # that took a numbered name, files whose standardized name a copy of the same audio
            # holds (a follow-up duplicates preview), and the values rows numbering repeated
            # titles (a follow-up tranche document).
            "filename_collisions": {
                "numbered_count": len(numbered_names),
                "numbered": numbered_names[:500],
                "same_audio_count": len(same_audio),
                "same_audio": same_audio[:500],
                **(
                    {
                        "duplicates_follow_up": {
                            "operation": "library.duplicates.remove.preview",
                            "arguments": {
                                "paths": sorted(
                                    {
                                        str(path)
                                        for entry in same_audio[:500]
                                        for path in (entry["path"], entry["occupant"])
                                        if path
                                    }
                                )
                            },
                        }
                    }
                    if same_audio
                    else {}
                ),
                "title_rows": title_rows[:500],
            },
            "attention_count": len(attention),
            "attention": attention[:500],
            "steps": {
                step: {
                    key: (steps.get(step) or {}).get(key)
                    for key in ("status", "started_at", "finished_at", "elapsed_seconds")
                }
                for step in STEPS
                if step != "receipt"
            },
            "created_at": job.created_at,
            "finished_at": utc_now(),
        }

    # ---- reads -----------------------------------------------------------------------------------
    def get(
        self,
        tranche_id: str,
        *,
        items_offset: int = 0,
        items_limit: int = 100,
        state: str | None = None,
    ) -> dict[str, Any]:
        """``library.tranche.get``: the job, its steps, a page of items and the receipt."""

        if not 1 <= int(items_limit) <= 1_000 or int(items_offset) < 0:
            raise ValueError("items_limit is 1-1,000 and items_offset 0 or more.")
        job = self._job(tranche_id)
        with self._service.session_factory() as session:
            repository = TrancheJobRepository(session)
            items = repository.items(tranche_id)
            counts = repository.item_counts(tranche_id)
        if state is not None:
            items = [item for item in items if item.state == state]
        page = items[int(items_offset) : int(items_offset) + int(items_limit)]
        return {
            **job.document(),
            "running_here": job.tranche_id in _RUNNING,
            "counts": counts,
            "items": [item.document() for item in page],
            "items_offset": int(items_offset),
            "items_returned": len(page),
            "items_matching": len(items),
            "receipt": job.receipt,
        }

    def accuracy(
        self,
        tranche_id: str,
        *,
        plan: Mapping[str, Any] | None = None,
        plan_run_id: str | None = None,
        limit: int = 200,
    ) -> dict[str, Any]:
        """``library.tranche.accuracy`` (0.7.96, part C: A4; read-only): the job's
        reviewed decisions against a ``library.full_auto.plan`` of its tracks made before the
        review (inline ``plan``, or the result of the operation run ``plan_run_id``), in the
        analysis's categories (application/tool_accuracy)."""

        if (plan is None) == (plan_run_id is None):
            raise ValueError("Choose either the plan or its operation run.")
        if not 1 <= int(limit) <= 1_000:
            raise ValueError("limit is 1-1,000.")
        if plan is None:
            document = self._service.operation_runs.document(
                str(plan_run_id), items_offset=0, items_limit=1
            )
            if document.get("operation") != "library.full_auto.plan":
                raise ValueError(f"Operation run {plan_run_id} does not contain a Full Auto plan.")
            result = document.get("result")
            plan = result if isinstance(result, Mapping) else None
            if plan is None:
                raise ValueError(f"Operation run {plan_run_id} has no plan result (yet).")
        planned_items = plan.get("items")
        if not isinstance(planned_items, Sequence) or isinstance(planned_items, str | bytes):
            raise ValueError("Supply a Full Auto plan with items.")
        by_path = {
            normalize_path(Path(str(entry.get("path")))): entry
            for entry in planned_items
            if isinstance(entry, Mapping) and entry.get("path")
        }
        job = self._job(tranche_id)
        rows: list[dict[str, Any]] = []
        with self._service.session_factory() as session:
            for item in TrancheJobRepository(session).items(tranche_id):
                decided = item.decision_document
                planned = by_path.get(normalize_path(Path(item.path))) or by_path.get(
                    normalize_path(Path(item.current_path or item.path))
                )
                chosen: dict[str, Any] = {}
                values = decided.get("values")
                if isinstance(values, Mapping):
                    chosen.update(
                        {
                            key: values.get(key)
                            for key in ("album", "album_artist", "artist", "date", "track_number")
                            if values.get(key) is not None
                        }
                    )
                elif item.decision == "candidate":
                    chosen["release_id"] = decided.get("release_id")
                    candidate = (
                        None
                        if item.inventory_record_id is None
                        else _candidate_by_release(
                            session, item.inventory_record_id, decided.get("release_id")
                        )
                    )
                    if candidate is not None:
                        chosen.update(
                            {
                                "album": candidate.album,
                                "album_artist": candidate.album_artist or candidate.artist,
                                "artist": candidate.artist,
                                "date": candidate.original_release_date or candidate.release_date,
                            }
                        )
                rows.append(
                    {
                        "index": item.index,
                        "path": item.path,
                        "decision": item.decision,
                        "cover_only": item.decision in {"keep", "hold"}
                        and decided.get("cover") is not None,
                        "note": decided.get("note"),
                        "chosen": chosen,
                        "plan": planned,
                    }
                )
        report = tool_accuracy.compare(rows, item_limit=int(limit))
        return {
            "tranche_id": tranche_id,
            "name": job.name,
            "status": job.status,
            "plan_source": "plan_run" if plan_run_id is not None else "inline",
            "plan_run_id": plan_run_id,
            "plan_count": len(by_path),
            **report,
            "note": (
                "tool_alone_share counts the eligible rows (written decisions, cover-only rows "
                "excepted, as the analysis did) where the plan would have written the reviewed "
                "release or the same album, album artist and date; the baseline is research's "
                "lead, so the two compare the tool alone with the lead the reviewers saw."
            ),
            "media_changed": False,
            "database_changed": False,
        }

    def list_jobs(
        self, *, status: str | None = None, limit: int = 50, offset: int = 0
    ) -> dict[str, Any]:
        """``library.tranche.list``: tranche jobs, newest first."""

        if not 1 <= int(limit) <= 500 or int(offset) < 0:
            raise ValueError("limit is 1-500 and offset 0 or more.")
        with self._service.session_factory() as session:
            repository = TrancheJobRepository(session)
            jobs = repository.list_jobs(status=status, limit=int(limit), offset=int(offset))
            total = repository.count(status=status)
        return {
            "items": [job.document() for job in jobs],
            "count": len(jobs),
            "total": total,
            "offset": int(offset),
        }


def _merge_step_timing(state: dict[str, Any], noted: Sequence[Mapping[str, Any]] | None) -> None:
    """0.7.94 (part A, F9): a step's noted timing documents added to the timing its state kept
    (a resumed step sums both)."""

    if not noted:
        return
    from beatneat.application import phase_timing

    previous = state.get("timing")
    merged = phase_timing.summed(
        [
            *([dict(previous)] if isinstance(previous, Mapping) else []),
            *(dict(document) for document in noted),
        ]
    )
    merged.pop("per_track", None)
    merged.pop("sqlite_busy_wait_seconds", None)
    tracks = int(merged.get("track_count") or 0)
    if tracks:
        merged["per_track"] = phase_timing.per_track(merged, tracks)
    state["timing"] = merged


def _merge_step_batches(state: dict[str, Any], batches: Sequence[Mapping[str, Any]] | None) -> None:
    """0.7.97 part B (P3-9): a write step's per-batch Plex sub-phases and provider
    waits, appended to those a resumed step kept (``timing_batches``; at most 500)."""

    if not batches:
        return
    kept = [dict(item) for item in state.get("timing_batches") or () if isinstance(item, Mapping)]
    kept.extend(dict(item) for item in batches)
    state["timing_batches"] = kept[-500:]


def _ensure_step_timing(state: dict[str, Any], seconds: float) -> None:
    """0.7.97 part B (P3-9): every step's ``timing`` holds at least its own run time
    (``step_seconds``, summed over resumes), so no step is untimed in the receipt."""

    timing = dict(state["timing"]) if isinstance(state.get("timing"), Mapping) else {}
    timing["step_seconds"] = round(float(timing.get("step_seconds") or 0.0) + seconds, 3)
    state["timing"] = timing


def _write_choice(service: AutomationService, cover: Mapping[str, Any]) -> dict[str, Any]:
    """0.7.96 part C (P3-1, ``full_auto_reviewed_cover_resolution`` ``store_first``):
    a reviewed cover pinned by its URL and SHA-256 goes to Full Auto without the discovery's
    ``image_id``, as the recorded cover decision does: Full Auto then reads the reviewed-cover
    store the plan filled before anything else and never runs a fresh discovery for it (0.7.95:
    12-15 s per first-use provider pin). ``discover_first`` passes it as given."""

    from beatneat.providers.discogs_images import discogs_thumbnail_url

    choice = dict(cover)
    if (
        service._settings().full_auto_reviewed_cover_resolution == "store_first"
        and isinstance(choice.get("image_url"), str)
        and isinstance(choice.get("sha256"), str)
        # A Discogs thumbnail pin keeps its discovery route to the release's full image.
        and not discogs_thumbnail_url(choice["image_url"])
    ):
        choice.pop("image_id", None)
    return choice


def _scoped_contradictions(service: AutomationService, wanted: set[str]) -> list[dict[str, Any]]:
    """0.7.96 part C: ``library.approved_contradictions.audit``'s items over only the
    songs (title and act) of ``wanted`` (case-folded paths). The audit pairs copies within one
    song, so an item naming a wanted path (as the copy or its deciding copy) comes from that
    song's copies alone: the items for the job's paths equal the whole Library's, without
    comparing every other song of the Library (the plex step's audit did, on each tranche)."""

    from beatneat.automation.approved_contradiction_operations import (
        ApprovedContradictionOperations,
        _song_key,
    )

    class _Scoped(ApprovedContradictionOperations):
        def _copies(self) -> list[Any]:
            copies = super()._copies()
            songs = {_song_key(copy) for copy in copies if copy.path.casefold() in wanted}
            return [copy for copy in copies if _song_key(copy) in songs]

    return _Scoped(service)._contradictions()


def receipt_timing(steps: Mapping[str, Any], written_count: int) -> dict[str, Any]:
    """0.7.94 (part A, F9): each step's elapsed time and phase times, the write steps summed,
    and their means per written track."""

    from beatneat.application import phase_timing

    by_step: dict[str, Any] = {}
    for step in STEPS:
        state = steps.get(step) or {}
        if not isinstance(state, Mapping) or step == "receipt":
            continue
        entry: dict[str, Any] = {}
        if isinstance(state.get("elapsed_seconds"), int | float):
            entry["elapsed_seconds"] = state["elapsed_seconds"]
        if isinstance(state.get("timing"), Mapping):
            entry.update(
                {key: value for key, value in state["timing"].items() if key != "per_track"}
            )
        if isinstance(state.get("timing_batches"), list) and state["timing_batches"]:
            # 0.7.97 part B (P3-9): each batch's Plex sub-phases, kept.
            entry["batches"] = list(state["timing_batches"])
        if entry:
            by_step[step] = entry
    writes = phase_timing.summed(
        [
            {key: value for key, value in by_step[step].items() if key != "batches"}
            for step in ("pilot_write", "write", "finish")
            if step in by_step
        ]
    )
    # 0.7.96 part C: the whole job per written track, the plex step apart (0.7.94's
    # per_written_track covers the write steps only; a plex step can take minutes).
    elapsed = sum(
        float(entry["elapsed_seconds"])
        for entry in by_step.values()
        if isinstance(entry.get("elapsed_seconds"), int | float)
    )
    plex_elapsed = float((by_step.get("plex") or {}).get("elapsed_seconds") or 0.0)
    return {
        "steps": by_step,
        "writes": writes,
        "written_count": written_count,
        "per_written_track": phase_timing.per_track(writes, written_count),
        "per_written_track_all_steps": (
            {
                "elapsed_seconds": round(elapsed / written_count, 3),
                "plex_step_seconds": round(plex_elapsed / written_count, 3),
            }
            if written_count
            else {}
        ),
    }


def plex_outage(error: BaseException | object) -> bool:
    """0.7.94 (part A, F8): whether a failure is Plex not answering (``PlexUnavailableError``:
    a timeout, a refused or reset connection, HTTP 429/502/503/504), anywhere in its cause
    chain."""

    from beatneat.application.plex_integration import PlexUnavailableError

    seen: set[int] = set()
    current: BaseException | None = error if isinstance(error, BaseException) else None
    while current is not None and id(current) not in seen:
        if isinstance(current, PlexUnavailableError):
            return True
        seen.add(id(current))
        current = current.__cause__ or current.__context__
    return False


def gate_problem_class(item: TrancheItemRow) -> tuple[str | None, list[str]]:
    """0.7.94 (part A, P1): the class of a pilot item's problems (the worst of them):
    ``write_failure``, ``transient``, ``attention``, or None without a problem; and the
    problems."""

    if item.state == "skipped":
        problem = str(item.detail.get("problem") or item.outcome or "skipped")
        # A file that changed since its review was skipped safely; a missing file is not.
        return ("attention" if problem == "source_changed_since_review" else "write_failure"), [
            problem
        ]
    if item.state == "failed":
        error = str(
            item.detail.get("error")
            or (item.detail.get("full_auto") or {}).get("error")
            or item.outcome
            or "failed"
        )
        return ("transient" if is_transient_message(error) else "write_failure"), [error[:300]]
    if item.verification != "failed":
        return None, []
    problems = [str(problem) for problem in item.detail.get("verification_problems") or []]
    if not problems:
        return "write_failure", [str(item.outcome or "verification_failed")]
    classes = {_problem_class(problem) for problem in problems}
    for kind in ("write_failure", "transient", "attention"):
        if kind in classes:
            return kind, problems
    return "write_failure", problems


def _problem_class(problem: str) -> str:
    if problem.startswith("read_back") and is_transient_message(problem):
        return "transient"
    if problem in {"reviewed_cover_retry_pending", "album_change_deferred"}:
        return "attention"
    if problem.startswith(f"{FRAMES_ONLY_OTHER_CHANGE}:"):
        # 0.7.97 part A: a frames_only row skipped before any write.
        return "attention"
    if problem.startswith("reviewed_cover_not_applied:"):
        reason = problem.split(":", 1)[1].strip()
        return "attention" if reason in _ATTENTION_COVER_REASONS else "write_failure"
    return "write_failure"


def plex_field_scope(item: TrancheItemRow) -> list[str] | None:
    """0.7.93 (F5): the fields a written item's Plex re-sync may publish, from its receipt: a
    held row's cover-only write publishes its cover; a preserved release its title and artist
    (and the date it wrote when dated from its original release); None: every field. The same
    scopes as Full Auto's own Plex sync (``release_preserved_scopes``)."""

    summary = item.detail.get("full_auto") or {}
    if summary.get("artwork_embedded_on_hold"):
        return ["artwork"]
    if summary.get("release_preserved"):
        return ["artist", "date", "title"] if summary.get("date_reason") else ["artist", "title"]
    return None


def full_auto_attention(entry: Mapping[str, Any]) -> list[dict[str, str]]:
    """0.7.85: why Full Auto asked for attention on one track: ``[{code, message}]`` from the
    item's own keys (``_FULL_AUTO_ATTENTION_KEYS``), each with its warning; a warning no key
    explains is kept as ``other``."""

    warnings = [str(warning) for warning in entry.get("warnings") or [] if warning]
    found: list[dict[str, str]] = []
    used: set[str] = set()
    for key, code in _FULL_AUTO_ATTENTION_KEYS:
        value = entry.get(key)
        if not value:
            continue
        message = _attention_message(code, value, entry)
        written = next(
            (
                warning
                for warning in warnings
                if warning not in used
                and any(words in warning for words in _FULL_AUTO_ATTENTION_WARNINGS.get(code, ()))
            ),
            None,
        )
        if written is not None and message == _GENERIC_ATTENTION.get(code, message):
            message = written
        if written is not None:
            used.add(written)
        found.append({"code": code, "message": message[:500]})
    stale = entry.get("reviewer_decision")
    if isinstance(stale, Mapping) and stale.get("stale_route") == "ordinary_attention":
        found.append(
            {
                "code": "reviewer_decision_stale",
                "message": str(stale.get("message") or "The reviewer's decision is stale.")[:500],
            }
        )
    explained = {cause["message"] for cause in found}
    for warning in warnings:
        if (
            warning not in used
            and warning[:500] not in explained
            and not any(warning[:120] in message for message in explained)
        ):
            found.append({"code": "other", "message": warning[:500]})
    if not found and entry.get("outcome_reason"):
        found.append({"code": "outcome", "message": str(entry["outcome_reason"])[:500]})
    return found[:10]


_GENERIC_ATTENTION: Final[Mapping[str, str]] = {
    "artwork_stale": "The album changed but the file still carries the previous album's cover.",
    "artwork_projection_pending": "Artwork bytes committed; the inventory projection is pending.",
    "plex_review_required": "Plex did not confirm the written values; check the track in Plex.",
}


def _attention_message(code: str, value: object, entry: Mapping[str, Any]) -> str:
    if code == "release_position_review" and isinstance(
        entry.get("release_position_review"), Mapping
    ):
        return str(entry["release_position_review"].get("message") or code)
    if code == "cover_retry_pending":
        return str(entry.get("cover_retry_message") or code)
    if code == "artwork_choice_not_applied":
        return str(
            entry.get("artwork_choice_not_applied_message")
            or entry.get("artwork_choice_not_applied_reason")
            or code
        )
    if code == "album_change_deferred":
        return str(entry.get("album_deferred_message") or code)
    if code == "reviewer_values_not_written" and isinstance(value, Mapping):
        return (
            str(value.get("reason") or code)
            + ": "
            + ", ".join(sorted(name for name in value if name != "reason"))
        )
    if code == "filename_collision" and isinstance(value, Mapping):
        return "The standardized file name is taken: " + str(
            value.get("existing_path") or value.get("path") or ""
        )
    if code == "artwork_retry":
        return (
            "Artwork was not embedded"
            + (
                f" ({entry.get('artwork_choice_not_applied_reason')})"
                if entry.get("artwork_choice_not_applied_reason")
                else ""
            )
            + "; an exact artwork retry is queued."
        )
    if code in _GENERIC_ATTENTION:
        return _GENERIC_ATTENTION[code]
    return code


def _candidate_by_release(
    session: Any, inventory_record_id: int, release: object
) -> IdentificationCandidateModel | None:
    """0.7.85: the track's research candidate whose own release id (not a MusicBrainz release:
    a Discogs proof's ``discogs-release-N``) is ``release``; the newest when several are."""

    if not isinstance(release, str) or not release.strip():
        return None
    wanted = release.strip().casefold()
    rows = (
        session.query(IdentificationCandidateModel)
        .filter(IdentificationCandidateModel.inventory_record_id == inventory_record_id)
        .filter(IdentificationCandidateModel.provider_release_id.is_not(None))
        .order_by(IdentificationCandidateModel.retrieved_at.desc())
        .all()
    )
    return next(
        (row for row in rows if str(row.provider_release_id).strip().casefold() == wanted), None
    )


def _decision_id(result: Mapping[str, Any]) -> str | None:
    decision = result.get("decision")
    found = decision.get("id") if isinstance(decision, Mapping) else None
    return None if found is None else str(found)
