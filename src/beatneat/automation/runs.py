"""Durable asynchronous operation runs (0.7.78).

Until 0.7.78 every automation call was synchronous: the ledger's scripts called
``POST /v1/operations/<op>`` and waited, sometimes for more than an hour, and only the client
held the result. A killed client or a closed pipe lost the receipt (a
``plex.artists.merge.execute`` receipt had to be rebuilt from its journal; a Full Auto batch's
receipt was lost). Synchronous calls are unchanged; a **run** is the asynchronous form:

* ``operations.runs.submit`` (``POST /v1/operations/runs/submit``, MCP
  ``operations_runs_submit``) takes any catalog operation and its arguments, admits it as the
  synchronous call would be admitted (the write gate: HTTP 503 while the server is read-only,
  recovering or draining; nothing is stored then), stores the run (migration
  ``0067_operation_runs``) and returns its ``run_id`` at once; the operation runs on a thread of
  the server. A run whose lane is busy (``lanes.py``) waits ``queued`` instead of being refused.
* ``operations.runs.get`` returns the status, the progress, every item (the run's paths) with its
  state, stage, outcome and, for Full Auto, the per-track receipt (operation ids, target path),
  and the operation's own result (the receipt) or its error. The run, its items and its result are
  in the database: they survive the client and the server. ``wait_seconds`` waits for a change.
* ``operations.runs.list`` lists them; ``operations.runs.cancel`` and ``operations.runs.pause``
  stop a run at its next safe boundary (between tracks: Full Auto, ``library.process``,
  ``library.deep_research``, ``library.identify``, ``plex.sync.execute``; between groups:
  ``duplicates.auto_deduplicate.execute``; other operations can only be stopped before they
  start); ``operations.runs.resume`` continues a paused run with the
  items it has not finished, or an interrupted one as a new run. Full Auto and Plex sync bind
  their preview: a resume names the new ``confirmation_id`` of the remaining paths.
* A server that takes the writer lease marks every run another process left ``queued`` or
  ``running`` as ``interrupted`` (startup recovery); a reader that finds the owning process gone
  reports it interrupted too. A finished run never changes (the migration's guards), so an
  interrupted run is never reported as a success later.
* ``system.drain`` counts a run's operation like a synchronous write; with ``stop_runs`` each run
  stops at its next safe boundary as ``paused`` (``stop_reason`` ``drain``), to be resumed after
  the restart; a paused run is not in flight and never holds a drain up.
* 0.7.92 (deploys had to wait for a tranche job's 10-hour rest): the restarted API server
  resumes the runs a previous process's drain paused (``resume_drained_runs``) once its startup
  recovery has finished and it accepts writes (never while it is read-only, recovering or
  draining), when ``operation_runs_resume_after_restart`` is ``automatic`` (the default). Only a
  run paused by a drain (``stop_reason`` ``drain``) whose resume needs no new preview is resumed,
  exactly as ``operations.runs.resume`` without arguments would; an operator's pause, an
  interrupted run and a run that binds its preview (Full Auto, ``plex.sync.execute`` ...) stay
  for the operator. A resume claims the paused run in the database (``claim_paused``), so a run
  is resumed once even when an operator's resume races the automatic one.
* 0.7.93 (a NAS outage failed tranche items and called sources unrecoverable that were fine
  minutes later): an operation can pause its own run when the
  storage it works on stops answering: its result says ``paused`` with a ``stop_reason``
  (``source_unreachable``) and the volumes it waited for (``unreachable.roots``); the run is
  stored ``paused`` with that reason, its unfinished items pending. A background server checks
  such runs every :data:`OUTAGE_POLL_SECONDS` and resumes each once every volume answers again
  and the server accepts writes, when ``operation_runs_resume_after_outage`` is ``automatic``
  (the default; ``manual``: they wait for ``operations.runs.resume``); ``system.activity``'s
  ``runs.outage_resume`` reports the last pass.
* Kept results are deleted ``operation_run_retention_days`` (default 30) after they finished.
* 0.8.22 (every long job has Pause, Stop and Continue, with progress
  against the whole scope and an estimated time left): ``progress`` names ``done``, ``total``,
  ``percent`` (of the whole scope: the operation's own position when it reports one, else the
  run's items) and ``eta_seconds`` (active elapsed / fraction done x fraction left, smoothed,
  once about 1 % or 10 seconds of work has passed; a paused run's time is left out, since its
  segment ends and a resume measures its own pace). ``controls.labels`` gives the words every UI
  uses: ``pause`` is Pause, ``cancel`` is **Stop** and ``resume`` is **Continue**; the API names
  stay. A run asked to pause or stop ends ``paused`` or ``cancelled`` (never ``completed``) when
  its operation saw the request (``is_cancelled`` answered True) or said so in its result
  (``cancelled``, ``status`` ``cancelled``/``stopped``, ``stopped``): before 0.8.22 an operation
  that stopped early without the ``cancelled`` marker was stored ``completed`` with its pending
  items marked done.
* 0.8.59 (the accuracy report and the refit preview started again on Continue): an operation
  with ``checkpoint`` hooks saves its position after each finished step (``save_checkpoint``)
  and is handed the last one it saved (``checkpoint``) when it continues. The position is kept
  in the run's own result (``CHECKPOINT_KEY``): while it runs, written by the flusher with its
  progress; when it pauses or stops, kept beside the stopped result; when the process ends,
  left in place for the interrupted run. Continue after a pause, a Stop or an interruption
  (a new run) hands it back, so the operation goes on after its last finished step. Documents
  never show it (``public_result``). 0.8.64 (review T1008k): the Full decode check keeps its
  position the same way, saved in the transaction of each batch of results it saves (its key,
  start, files done, files left out and tries), so a run cut off by a crash or a restart goes
  on from what it saved. Review T1008n: its limit is per part (each Continue checks up to it
  again).
* 0.8.60 (a refused re-audit showed as a failed run): an operation that refuses before it does
  any work (a ``ValueError`` before its first progress report, no item finished, in its first
  segment: "No swap proposal is approved", "Preview again") ends **refused**, not failed. Its
  documents say ``status`` ``refused`` with the refusal in ``error`` (``error`` ``refused``,
  HTTP 400, the message) and nothing changed; ``operations.runs.list`` takes ``status`` ``refused``.
  It is stored as a failed run with ``stop_reason`` ``refused`` (the shape migration ``0067``
  allows), so no table is rebuilt; a refusal after work began stays ``failed``.
* 0.8.61 (Start, Pause, Continue and Cancel, "pause, not stop"): the run
  actions are **pause**, **continue** (``operations.runs.resume``) and **cancel**.
  ``operations.runs.pause`` holds the run at its next safe point and keeps its progress: the
  segment ends ``paused`` (its thread and its write lane let go, so a paused run never blocks
  other writes), its saved position stays, and Continue picks it up later, after a restart too.
  ``operations.runs.cancel`` now **cancels**: the run ends ``cancelled`` at its next safe point
  (a queued or paused run at once) and its saved position is discarded, so the next submit
  begins fresh; the work it already finished (a written file, with its Undo) stays done. An
  interrupted run is cancelled by a short cancelled record that continues it
  (``resumed_from``), since a finished run never changes; it is then no longer offered for
  Continue. Before 0.8.61 ``cancel`` was the UI's Stop (it kept a Continue for some
  operations); that is now Pause. ``operations.runs.stop`` stays accepted as a deprecated alias
  of pause. ``progress`` also names the plain unit (``unit_name``: files, tracks, albums), the
  line every surface shows (``line``: "524 of 845 files done · 62% · about 8 min left",
  "Counting… 12 files so far", "Estimating…" until about 3% or 20 items are done) and
  ``estimating``.
* 0.8.61 (review of the shared controls): an interrupted run is continued **once**. The run that
  continues it (or the record of its Cancel) is stored by one statement that holds SQLite's
  write lock and stores it only while no other run names it in ``resumed_from``
  (``OperationRunRepository.insert(continues=)``), so two Continues, or a Continue and a Cancel,
  never both claim it, across processes too. A second Continue answers with the run that
  continues it (``outcome`` ``already_continued``); Continue after its Cancel, Cancel after its
  Continue and a second Cancel are refused in plain words. A run that continues one keeps
  naming it after its own pauses. **Cancel wins over a Pause**: a Cancel another client
  stores replaces a stored or held Pause (a Pause never replaces a Cancel), the owner reads it
  while it holds a Pause, and before a segment is written paused the same transaction checks
  for a stored Cancel (``claim_pause``); one found ends it ``cancelled`` with its saved
  position discarded. Every Pause, Cancel and Continue answer says what it did (``outcome``,
  with ``message`` in plain words): ``requested``, ``cancelled``, ``continued``,
  ``already_cancelling``, ``already_continued``, and ``already_completed`` (or
  ``already_finished``) when the request reached the run after its last item, while it was
  finishing. A run that had finished before refuses the request, as before.
* 0.8.64 (the overnight measurement): a run whose arguments name the schedule that continues it
  (:data:`SCHEDULED_BY`) is left paused by the restart pass (``reason`` ``scheduled``): its
  schedule continues it in its own window, so a restart in the day never runs it; Continue
  still works, and a Continue cannot name a schedule. **Who asked a Pause is kept on the run**
  (0.8.64 review): with a Pause not reached yet (``pause_origin``: ``user``, or the schedule's
  ``schedule_window`` or ``schedule_disabled``; stored with a Pause another process asks for) and
  in the paused segment's ``stop_reason``: ``paused`` (the user's), ``schedule_window``,
  ``schedule_disabled``, ``closing`` (a closing desktop's own runs, ``pause_live_runs``) or
  ``drain``. One asked before the run stops replaces a weaker one: the user's over the
  schedule's, either over a writer's way out (a drain, a closing window), Cancel over all. The
  transaction that writes the pause reads the Pause stored for the segment, so a Pause another
  client stored before a drain or a closing window keeps its asker. A schedule continues only
  its own pauses, never the user's.

Database writes: the progress and the items are written by one flusher thread in short
transactions (twice a second at most, retried while SQLite is busy), never from the operation's
own threads, which may hold a write transaction of their own; the final state is written by the
run's thread after the operation returned, before the run leaves the activity registry (so a
drain's exit never loses it).

A process that is not a server (a one-shot ``beatneat automation call``) has no thread that
outlives the call: there a submitted run runs to its end before the call returns (``foreground``)
and is kept like any other.
"""

from __future__ import annotations

import copy
import json
import os
import socket
import sys
import threading
import time
import uuid
from collections.abc import Callable, Collection, Iterator, Mapping, Sequence
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from functools import partial
from pathlib import Path
from typing import Any, Final, Literal, cast

from sqlalchemy import Connection, Engine

from beatneat.application import phase_timing
from beatneat.application.backup_policy import backup_confirmation
from beatneat.application.job_progress import ScopeProgress, plex_detail, run_line
from beatneat.application.overnight_measure import SCHEDULE_NAME as OVERNIGHT_SCHEDULE
from beatneat.application.overnight_measure import USER_PAUSE_NOTE as OVERNIGHT_PAUSE_NOTE
from beatneat.application.run_names import RUN_KINDS, run_kind
from beatneat.application.service_control import Job, Waiting, Work
from beatneat.application.volume_reachability import volume_answers
from beatneat.automation import batch_failures, run_owners
from beatneat.automation.acoustid_link_contract import ACOUSTID_LINK_OPERATIONS
from beatneat.automation.ai_app_limits import AI_APP_CALL
from beatneat.automation.argument_rules import check_arguments
from beatneat.automation.desktop_versions import DESKTOP_TOOL_REQUESTS
from beatneat.automation.writer_permit import WriterPermitRefused
from beatneat.db.browser_apply_repository import BrowserApplyConsent, BrowserApplyScope
from beatneat.db.file_comparisons import discard_progress as discard_comparison_progress
from beatneat.db.operation_run_repository import (
    ACTIVE_STATUSES,
    TERMINAL_STATUSES,
    ItemRow,
    ItemUpdate,
    OperationRunRepository,
    RunRow,
    retry_when_busy,
    utc_now,
)
from beatneat.db.tempo_key_batch_repository import (
    CONTINUABLE_MEASUREMENTS,
    measurement_restart_message,
)
from beatneat.db.writer_lease import (
    WriterDrainingError,
    WriterLeaseUnavailableError,
    long_write_refusal,
    patient_writes,
)
from beatneat.process_alive import program_still_runs

from .activity import BACKGROUND_SCHEDULES, ActivityRegistry
from .lanes import LaneScope, LaneUnavailableError, lane_of

type StopKind = Literal["between_items", "before_write", "at_end"]
type ResumeKind = Literal["remaining", "all", "remaining_new_confirmation", "all_new_confirmation"]

BROWSER_APPLY: Final = "browser_review"
BROWSER_APPLY_OPERATIONS: Final = frozenset({"review.apply.execute", "review.apply.bulk_execute"})
_CONFIRMATION_USED: Final = "This confirmation was already used."


@dataclass(frozen=True, slots=True)
class BrowserApplyAdmission:
    """Callbacks supplied only by the authenticated browser facade."""

    consume: Callable[[str], None]
    before_dispatch: Callable[[str], None]
    consent: BrowserApplyScope
    scope: LaneScope | None = None
    continuation_of: str | None = None


# Operations that are not run asynchronously.
NOT_RUNNABLE: Final = frozenset(
    {
        *ACOUSTID_LINK_OPERATIONS,
        "operations.runs.submit",
        "operations.runs.get",
        "operations.runs.list",
        "operations.runs.cancel",
        "operations.runs.pause",
        "operations.runs.stop",
        "operations.runs.resume",
        "system.drain",
        "system.drain.cancel",
        "library.play",
        "library.play.stop",
        "library.play.pause",
        "library.play.resume",
        # Spreadsheet contents belong to the current request and never to the run journal.
        "library.tags.import.preview",
        # Interactive previews and their expiring confirmations are never durable jobs.
        "library.tags.preview",
        "library.tags.apply",
        "review.letters.preview",
    }
)
# Runs whose progress is their own checkpoint table (the tempo-key batch snapshot): an
# interruption a reader proves is recorded before the successor reads the checkpoints.
_CHECKPOINT_ONLY_RUNS: Final = frozenset(
    {
        "library.tempo_key.batch.measure",
        "library.mood.batch.measure",
        "library.musicbrainz_recheck.start",
        # 0.9.7: the BPM, key and mood tag read keeps its progress in the inventory itself
        # (each chunk's facts), so a run its program left behind is ended and the next run
        # carries on (``automation/playlist_tag_catch_up``).
        "plex.playlists.tags.read",
    }
)
MAX_ITEMS_PAGE: Final = 1_000
# T1013i: how long a kept run end refused under one lease acquisition waits to be tried again.
KEPT_END_RETRY_SECONDS: Final = 3.0
DEFAULT_ITEMS_PAGE: Final = 100
MAX_WAIT_SECONDS: Final = 300.0
FLUSH_SECONDS: Final = 0.5
CONTROL_POLL_SECONDS: Final = 2.0
PRUNE_SECONDS: Final = 3_600.0
QUEUE_WAIT_SECONDS: Final = 1.0
# 0.7.93: how often a background server looks at the runs a storage outage paused.
OUTAGE_POLL_SECONDS: Final = 30.0
# 0.7.93: the stop reason of a run that paused itself because its storage stopped answering.
SOURCE_UNREACHABLE: Final = "source_unreachable"
# 0.8.60: the status (and the stored stop reason) of a run its operation refused before it did
# any work; stored as ``failed`` with this stop reason (see the module).
REFUSED: Final = "refused"
# 0.8.64: the argument naming the schedule that continues a run after a drain (its value: the
# schedule's name, such as ``overnight_measure``); the restart pass leaves such a run paused.
SCHEDULED_BY: Final = "_scheduled_by"
# 0.8.64: the stop reason of a run its closing desktop paused (``pause_live_runs``).
CLOSING: Final = "closing"
# 0.8.64 review (T1013c): who asked a run's Pause, kept with the request (``pause_origin``) and
# in the stop reason of the pause: the user's Pause (``paused``), the overnight schedule's at its
# window's end or for a kind turned off, a closing desktop window, a draining server. One asked
# before the run stops replaces a weaker one (Cancel wins over all of them).
USER_PAUSE_ORIGIN: Final = "user"
SCHEDULE_PAUSE_ORIGINS: Final = frozenset({"schedule_window", "schedule_disabled"})
_PAUSE_RANK: Final[Mapping[str, int]] = {
    "user": 3,
    "schedule_window": 2,
    "schedule_disabled": 2,
    CLOSING: 1,
    "drain": 1,
}
_PAUSE_REASON: Final[Mapping[str, str]] = {
    "user": "paused",
    "schedule_window": "schedule_window",
    "schedule_disabled": "schedule_disabled",
    CLOSING: CLOSING,
    "drain": "drain",
}
_REASON_ORIGIN: Final[Mapping[str, str]] = {
    reason: origin for origin, reason in _PAUSE_REASON.items()
}
# 0.8.64 review (T1013d): what Activity says of a run its schedule continues once the user
# paused it (the schedule never continues a Pause of the user's, at any window).
USER_PAUSE_NOTES: Final[Mapping[str, str]] = {OVERNIGHT_SCHEDULE: OVERNIGHT_PAUSE_NOTE}
DEFAULT_RETENTION_DAYS: Final = 30
_CURRENT_LIMIT: Final = 10
_DETAIL_FIELDS: Final = (
    "metadata_operation_id",
    "filename_operation_id",
    "target_path",
    "path_change_hold",
    "companion_review",
    "cue_sheet_hold",
    "artwork_operation_ids",
    "requires_attention",
    "error",
    "message",
)


@dataclass(frozen=True, slots=True)
class RunSpec:
    """How one operation runs asynchronously.

    ``hooks`` names the progress and stop callbacks its handler takes
    (``AutomationService.invoke(..., controls=)``); ``items`` the argument listing its items;
    ``stop`` whether it can stop between items; ``resume`` what a resume runs again (and whether
    it needs a new preview's ``confirmation_id``: ``preview`` names that preview).
    ``resume_after_stop`` retains a stopped run for Continue. ``lease_bound`` (0.8.64 review,
    T1013g/T1013h): its operation commits under a writer permit it takes when its segment
    starts (``automation/tempo_key_batch.admit_writes``: the measurements), and an end the lease
    refuses is the writer's to record: before the permit, the run's own writes follow the lease
    it recorded, and such an end is kept here and written ``interrupted`` (or ``cancelled``)
    once this process holds that lease again. Other runs keep their own rules (a plugin run
    pauses itself, its place kept, after a takeover).
    """

    hooks: str | None = None
    items: str | None = "paths"
    stop: StopKind = "at_end"
    resume: ResumeKind | None = None
    preview: str | None = None
    resume_after_stop: bool = False
    lease_bound: bool = False


RUN_SPECS: Final[Mapping[str, RunSpec]] = {
    "history.recovery_attention": RunSpec(
        hooks="checkpoint", items=None, stop="between_items", resume="all", resume_after_stop=True
    ),
    "maintenance.interrupted_stage.clear": RunSpec(
        hooks="recycled_folders",
        items="operation_ids",
        stop="between_items",
        resume="remaining_new_confirmation",
        preview="maintenance.interrupted_stage.preview",
        resume_after_stop=True,
    ),
    "library.full_auto.execute": RunSpec(
        hooks="full_auto",
        stop="between_items",
        resume="remaining_new_confirmation",
        preview="library.full_auto.preview",
        resume_after_stop=True,
    ),
    "library.full_auto.album_undo.execute": RunSpec(
        hooks="album_undo", items=None, stop="between_items", resume="all", resume_after_stop=True
    ),
    # 0.8.65: a stopped Bulk Apply's batch Undo; Continue runs it again and skips each file put
    # back (its confirmation binds the batch, not the files left).
    "review.stopped_batch_undo.execute": RunSpec(
        hooks="album_undo", items=None, stop="between_items", resume="all", resume_after_stop=True
    ),
    "library.process": RunSpec(hooks="process", stop="between_items", resume="all"),
    "library.saved_views.export": RunSpec(
        hooks="saved_view_export",
        items=None,
        stop="between_items",
        resume="all",
        resume_after_stop=True,
    ),
    "library.intake.run": RunSpec(
        hooks="items", items=None, stop="between_items", resume="all", resume_after_stop=True
    ),
    "library.lyrics.batch.lookup": RunSpec(
        hooks="items", items=None, stop="between_items", resume="all", resume_after_stop=True
    ),
    "library.tempo_key.batch.measure": RunSpec(
        hooks="items",
        items=None,
        stop="between_items",
        resume="all",
        resume_after_stop=True,
        lease_bound=True,
    ),
    "library.duplicates.plex_facts.refresh": RunSpec(
        hooks="items", items=None, stop="between_items", resume="all", resume_after_stop=True
    ),
    "review.apply.execute": RunSpec(hooks="review_approvals", stop="before_write"),
    # One confirmed batch. No automatic Continue or replay of the expiring confirmation.
    "review.letters.execute": RunSpec(hooks="progress", items=None),
    "review.undo": RunSpec(hooks="review_approvals", items=None, stop="before_write"),
    "review.bulk_undo": RunSpec(hooks="review_approvals", items=None, stop="before_write"),
    "review.approve_all.confirmed": RunSpec(
        hooks="review_approvals", items=None, stop="between_items"
    ),
    # 0.9.9: a plan reads every track of the album's or artist's folder.
    "plex.nfo.preview": RunSpec(hooks="progress", items=None),
    "plex.nfo.execute": RunSpec(hooks="progress", items=None),
    "plex.playlists.m3u.preview": RunSpec(hooks="m3u", items=None, stop="before_write"),
    "plex.playlists.m3u.execute": RunSpec(hooks="m3u", items=None, stop="before_write"),
    "plex.playlists.m3u.undo": RunSpec(hooks="playlist_recipe", items=None, stop="before_write"),
    # 0.9.11: Stop between two playlists leaves the finished ones as they are.
    "library.playlists.read": RunSpec(hooks="m3u", items=None),
    "library.playlists.arrange.preview": RunSpec(hooks="m3u", items=None, stop="between_items"),
    "library.playlists.arrange.execute": RunSpec(hooks="m3u", items=None, stop="between_items"),
    "library.playlists.arrange.undo": RunSpec(hooks="m3u", items=None, stop="before_write"),
    "library.playlists.arrange.resolve": RunSpec(hooks="m3u", items=None, stop="before_write"),
    "playlists.songs.add.preview": RunSpec(hooks="m3u", items=None, stop="before_write"),
    "playlists.songs.add.execute": RunSpec(hooks="m3u", items=None, stop="before_write"),
    "playlists.songs.add.undo.preview": RunSpec(hooks="m3u", items=None, stop="before_write"),
    "playlists.songs.add.undo.execute": RunSpec(hooks="m3u", items=None, stop="before_write"),
    "library.playlists.export.preview": RunSpec(hooks="m3u", items=None, stop="before_write"),
    "library.playlists.export.execute": RunSpec(hooks="m3u", items=None, stop="before_write"),
    # 0.9.12: Stop between two copies leaves the finished ones renewed.
    "library.playlists.copies.renew": RunSpec(hooks="m3u", items=None, stop="between_items"),
    # 0.9.13: a stopped comparison continues. A takeover is one step in the library database.
    "library.moved_folder.compare": RunSpec(
        hooks="items", items=None, stop="between_items", resume="all", resume_after_stop=True
    ),
    "library.moved_folder.takeover.execute": RunSpec(
        hooks="items", items=None, stop="before_write", resume="all", resume_after_stop=True
    ),
    "library.moved_folder.undo.execute": RunSpec(
        hooks="items", items=None, stop="before_write", resume="all", resume_after_stop=True
    ),
    # 0.9.9: Cancel also ends the lookups in Plex, one request for each folder.
    "plex.playlists.recipes.preview": RunSpec(
        hooks="playlist_preview", items=None, stop="before_write"
    ),
    "plex.playlists.recipes.execute": RunSpec(
        hooks="playlist_recipe", items=None, stop="before_write"
    ),
    "plex.playlists.recipes.undo": RunSpec(
        hooks="playlist_recipe", items=None, stop="before_write"
    ),
    "plex.playlists.recipes.delete.preview": RunSpec(
        hooks="playlist_recipe", items=None, stop="before_write"
    ),
    "plex.playlists.recipes.delete": RunSpec(
        hooks="playlist_recipe", items=None, stop="before_write"
    ),
    # 0.9.7: lease-bound like the measurements (its chunks commit under the writer permit).
    "plex.playlists.tags.read": RunSpec(
        hooks="items",
        items=None,
        stop="between_items",
        resume="all",
        resume_after_stop=True,
        lease_bound=True,
    ),
    "library.tags.custom.index": RunSpec(
        hooks="items", items=None, stop="between_items", resume="all", resume_after_stop=True
    ),
    "library.mood.batch.measure": RunSpec(
        hooks="items",
        items=None,
        stop="between_items",
        resume="all",
        resume_after_stop=True,
        lease_bound=True,
    ),
    # 0.8.61: Check matched tracks against MusicBrainz stops between tracks; each chunk's
    # outcomes and proposals are stored together and Continue checks only the tracks left.
    "library.musicbrainz_recheck.start": RunSpec(
        hooks="items", items=None, stop="between_items", resume="all", resume_after_stop=True
    ),
    # 0.9.10: reads and hashes every chosen file, so for many tracks it runs with progress.
    "library.tempo_key.batch.preview": RunSpec(
        hooks="items", items=None, stop="between_items", resume="all"
    ),
    "library.tempo_key.batch.execute": RunSpec(
        hooks="items", items=None, stop="between_items", resume="all", resume_after_stop=True
    ),
    # 0.9.10: reads and hashes every chosen file, so for many songs it runs with progress.
    "library.mood.batch.preview": RunSpec(
        hooks="items", items=None, stop="between_items", resume="all"
    ),
    "library.mood.batch.execute": RunSpec(
        hooks="items", items=None, stop="between_items", resume="all", resume_after_stop=True
    ),
    # Their Continue skips the songs already undone.
    "library.tempo_key.batch.undo": RunSpec(
        hooks="items", items=None, stop="between_items", resume="all", resume_after_stop=True
    ),
    "library.mood.batch.undo": RunSpec(
        hooks="items", items=None, stop="between_items", resume="all", resume_after_stop=True
    ),
    # 0.8.58: a large tag edit plans and writes chunks of 256 tracks; it stops between chunks
    # and Continue plans or writes only the chunks not done yet (one confirmation, one Undo).
    "library.rename.batch.preview": RunSpec(
        hooks="items", items=None, stop="between_items", resume="all", resume_after_stop=True
    ),
    "library.rename.batch.execute": RunSpec(
        hooks="items", items=None, stop="between_items", resume="all", resume_after_stop=True
    ),
    "library.tags.batch.preview": RunSpec(
        hooks="items", items=None, stop="between_items", resume="all", resume_after_stop=True
    ),
    "library.tags.release.preview": RunSpec(
        hooks="items", items=None, stop="between_items", resume="all", resume_after_stop=True
    ),
    "library.tags.undo": RunSpec(hooks="items", items=None, stop="between_items"),
    "library.tags.batch.apply": RunSpec(
        hooks="items", items=None, stop="between_items", resume="all", resume_after_stop=True
    ),
    "library.leveling.measure": RunSpec(
        hooks="items", items=None, stop="between_items", resume="all", resume_after_stop=True
    ),
    # 0.9.10: planning looks at every ticked file again, which can take minutes.
    "library.leveling.preview": RunSpec(hooks="items", items=None, stop="between_items"),
    "library.leveling.execute": RunSpec(
        hooks="items", stop="between_items", resume="all", resume_after_stop=True
    ),
    # 0.9.10: a plan reads every file it lists. Continue plans again.
    "library.convert_formats.preview": RunSpec(
        hooks="items", items=None, stop="between_items", resume="all"
    ),
    "library.sound.check": RunSpec(
        hooks="items", items=None, stop="between_items", resume="all", resume_after_stop=True
    ),
    "library.sound.preview": RunSpec(hooks="items", items=None, stop="between_items"),
    "library.sound.execute": RunSpec(
        hooks="items", items=None, stop="between_items", resume="all", resume_after_stop=True
    ),
    "library.sound.copies.update": RunSpec(
        hooks="items", items=None, stop="between_items", resume="all", resume_after_stop=True
    ),
    # Its Continue leaves the songs alone that are back already.
    "library.sound.undo": RunSpec(
        hooks="items", items=None, stop="between_items", resume="all", resume_after_stop=True
    ),
    "library.split_album.find": RunSpec(hooks="items", items=None, stop="between_items"),
    # 0.9.13: Cancel takes the songs back, so a stopped split doesn't go on. One that was
    # interrupted after all songs got their places does the rest.
    "library.split_album.execute": RunSpec(
        hooks="items", items=None, stop="between_items", resume="all"
    ),
    "library.split_album.undo": RunSpec(
        hooks="items", items=None, stop="between_items", resume="all", resume_after_stop=True
    ),
    "library.convert_formats.execute": RunSpec(
        hooks="items", stop="between_items", resume="all", resume_after_stop=True
    ),
    "artwork.cover_only_batch.execute": RunSpec(
        hooks="items", stop="between_items", resume="all", resume_after_stop=True
    ),
    "library.loudness_tags.audit": RunSpec(
        hooks="items", stop="between_items", resume="remaining", resume_after_stop=True
    ),
    "library.loudness_tags.preview": RunSpec(
        hooks="items", stop="between_items", resume="all", resume_after_stop=True
    ),
    "library.loudness_tags.execute": RunSpec(
        hooks="items",
        stop="between_items",
        resume="remaining_new_confirmation",
        preview="library.loudness_tags.preview",
        resume_after_stop=True,
    ),
    "library.lossy_origin.audit": RunSpec(
        hooks="items", items=None, stop="between_items", resume="all", resume_after_stop=True
    ),
    # 0.9.1: what was measured is kept per file, so a Continue goes on where it stopped.
    "audio.trim.find": RunSpec(
        hooks="items", items=None, stop="between_items", resume="all", resume_after_stop=True
    ),
    "library.deep_research": RunSpec(hooks="research", stop="between_items", resume="remaining"),
    "library.identify": RunSpec(hooks="research", stop="between_items", resume="remaining"),
    "plex.sync.preview": RunSpec(hooks="plex_sync", stop="between_items"),
    "plex.playlists.repeats.execute": RunSpec(hooks="items", items=None, stop="between_items"),
    "plex.folder_sync.preview": RunSpec(hooks="plex_sync", items=None, stop="between_items"),
    "plex.folder_sync.execute": RunSpec(
        hooks="plex_sync",
        items=None,
        stop="between_items",
        resume="all_new_confirmation",
        preview="plex.folder_sync.preview",
    ),
    "plex.sync.execute": RunSpec(
        hooks="plex_sync",
        stop="between_items",
        resume="all_new_confirmation",
        preview="plex.sync.preview",
    ),
    # Each group's removals are complete or not started: a safe boundary (0.7.78).
    "duplicates.auto_deduplicate.execute": RunSpec(
        hooks="dedupe",
        items=None,
        stop="between_items",
        resume="all_new_confirmation",
        preview="duplicates.auto_deduplicate.preview",
    ),
    # A losing album is removed whole in 256-file chunks; 0.8.23: a Stop is honoured before a
    # chunk that starts a new group (a group's carries and removals are complete or not started),
    # and a resume plans what is left with a new confirmation.
    "library.duplicates.remove.execute": RunSpec(
        hooks="items",
        stop="between_items",
        resume="all_new_confirmation",
        preview="library.duplicates.remove.preview",
    ),
    "library.artist_names.unify.execute": RunSpec(
        hooks="items",
        stop="between_items",
        resume="all_new_confirmation",
        preview="library.artist_names.unify.preview",
    ),
    "library.release_ids.repair.execute": RunSpec(
        hooks="items",
        stop="between_items",
        resume="all_new_confirmation",
        preview="library.release_ids.repair.preview",
    ),
    # 0.8.21: the genre repair's plan stops between its chunks of files (a resume
    # plans again); its execute stops between batches (each batch's write is complete or not
    # started) and a resume runs the same confirmation again: the written files are skipped
    # (already_repaired), the kept preview holds the rest.
    "library.genres.repair.plan": RunSpec(
        hooks="items", items=None, stop="between_items", resume="all"
    ),
    "library.genres.repair.preview": RunSpec(
        hooks="items", items=None, stop="between_items", resume="all"
    ),
    "library.genres.repair.execute": RunSpec(
        hooks="items", items=None, stop="between_items", resume="all"
    ),
    # 0.7.98 part B: the files' contradicting MusicBrainz artist ids, one batch.
    "plex.artists.agent_mismatch.file_ids.execute": RunSpec(
        hooks="items",
        stop="between_items",
        resume="all_new_confirmation",
        preview="plex.artists.agent_mismatch.file_ids.preview",
    ),
    # 0.7.99: the joint-credit id rewrite.
    "library.joint_credit_ids.execute": RunSpec(
        hooks="items",
        stop="between_items",
        resume="all_new_confirmation",
        preview="library.joint_credit_ids.preview",
    ),
    # 0.7.98 part B: the Library manifest stops between files (a resume of the
    # export continues from its .partial file; the read-only verification reads again).
    "library.manifest.export": RunSpec(
        hooks="items", items=None, stop="between_items", resume="all"
    ),
    "library.manifest.verify": RunSpec(
        hooks="items", items=None, stop="between_items", resume="all"
    ),
    # 0.8.37 part QX: the integrity audits stop between files. A resumed manifest check goes on
    # from its .partial manifest; a resumed comparison from its kept stopped report (same
    # mirrors); the genre-loss audit reads again.
    "library.manifest.check": RunSpec(
        hooks="items", items=None, stop="between_items", resume="all"
    ),
    "library.backup_compare.audit": RunSpec(
        hooks="items", items=None, stop="between_items", resume="all"
    ),
    # 0.8.61: the Missing albums report stops between discography pages; Continue reads the
    # report again, its pages already read coming from the provider cache.
    "library.missing_albums.report": RunSpec(
        hooks="items", items=None, stop="between_items", resume="all", resume_after_stop=True
    ),
    "library.genres.loss_audit": RunSpec(
        hooks="items", items=None, stop="between_items", resume="all"
    ),
    "library.credits.repair.execute": RunSpec(
        hooks="items",
        stop="between_items",
        resume="all_new_confirmation",
        preview="library.credits.repair.preview",
    ),
    # 0.9.9: up to 256 files take longer than one answer may; the write is one batch.
    "library.comment_frames.repair.execute": RunSpec(
        hooks="items",
        stop="at_end",
        resume="all_new_confirmation",
        preview="library.comment_frames.repair.preview",
    ),
    # 0.8.22: the merge stops between artists (each artist's merge is journaled and
    # verified on its own); a resume needs a new preview of the artists left.
    "plex.artists.merge.execute": RunSpec(
        hooks="items",
        items="rating_keys",
        stop="between_items",
        resume="all_new_confirmation",
        preview="plex.artists.merge.preview",
    ),
    # 0.8.22: the regroup stops between albums; the mixed-covers plan and write between
    # albums (each album's cover write is complete or not started); the Recycle Bin move between
    # files (each file's move is complete and recorded, or not started); the database prune
    # between its batches of research runs (each batch is its own transaction).
    "plex.regroup.execute": RunSpec(
        hooks="stop",
        stop="between_items",
        resume="all_new_confirmation",
        preview="plex.regroup.preview",
    ),
    "library.albums.mixed_covers.preview": RunSpec(
        hooks="items", items=None, stop="between_items", resume="all"
    ),
    "library.albums.mixed_covers.execute": RunSpec(
        hooks="items",
        items=None,
        stop="between_items",
        resume="all_new_confirmation",
        preview="library.albums.mixed_covers.preview",
    ),
    "library.delete.execute": RunSpec(
        hooks="items",
        stop="between_items",
        resume="remaining_new_confirmation",
        preview="library.delete.preview",
    ),
    "plex.artists.various.consolidate.execute": RunSpec(hooks="progress", items=None),
    "plex.album_duplicates.consolidate.preview": RunSpec(
        hooks="items", items="group_ids", stop="between_items", resume="all"
    ),
    "plex.album_duplicates.consolidate.execute": RunSpec(hooks="progress", items="group_ids"),
    "plex.artists.audit": RunSpec(
        hooks="items", items=None, stop="between_items", resume="all", resume_after_stop=True
    ),
    "plex.artists.repair.execute": RunSpec(hooks="progress", items="rating_keys"),
    # 0.9.9: up to 256 folders of images, and an album of up to 500 tracks, read file by file.
    # The window's tools start them here when this server writes: one request would time out.
    "artwork.cover_only.preview": RunSpec(hooks="progress", items=None),
    "library.folder_art.quarantine.preview": RunSpec(hooks="progress", items=None),
    "library.folder_art.quarantine.execute": RunSpec(hooks="progress", items=None),
    "library.folder_art.restore": RunSpec(hooks="progress", items=None),
    "plex.folder_art.repair.preview": RunSpec(hooks="progress", items=None),
    "plex.folder_art.repair.execute": RunSpec(hooks="progress", items=None),
    # 0.7.81: a long prune reports the research runs handled, then the cache entries removed;
    # each batch is its own transaction.
    # 0.8.22: and it stops between those batches; a resume needs a new plan.
    "maintenance.database.prune": RunSpec(
        hooks="items",
        items=None,
        stop="between_items",
        resume="all_new_confirmation",
        preview="maintenance.database.preview_prune",
    ),
    # 0.8.x (unreleased; part Z): the lossless conversion stops between its chunks (each
    # chunk is complete or not written); a resume runs it again and converted rows are skipped.
    "maintenance.database.compress.execute": RunSpec(
        hooks="items", items=None, stop="between_items", resume="all"
    ),
    # 0.7.82: the read-only Full Auto plan stops between tracks; a resume plans all again.
    "library.full_auto.plan": RunSpec(hooks="items", stop="between_items", resume="all"),
    # 0.7.82: a tranche job (migration 0071) stops between items: between the tracks of a Full
    # Auto batch (each track's write is complete or not started), between its planned batches,
    # between the decisions its record steps record (0.7.92) and between the files its freeze,
    # Plex and unwritten checks read. A resume runs it again with the same arguments (so the same
    # lane scope) and the job continues where it stopped: a finished step or a written item is
    # never repeated.
    "library.tranche.execute": RunSpec(
        hooks="tranche", items=None, stop="between_items", resume="all"
    ),
    # 0.7.82 part B: the Plex check and the tool-planned batches stop between items (files,
    # batches); a planned run resumes with its own batches (the ones that ran are skipped).
    "plex.check": RunSpec(hooks="plex_sync", stop="between_items", resume="all"),
    "plex.check.resync.preview": RunSpec(hooks="plex_sync", stop="between_items", resume="all"),
    "plex.check.resync.execute": RunSpec(hooks="plex_sync", stop="between_items", resume="all"),
    "library.duplicates.remove.batches.preview": RunSpec(
        hooks="plex_sync", stop="between_items", resume="all"
    ),
    "library.duplicates.remove.batches.execute": RunSpec(
        hooks="duplicate_batches",
        items="batches",
        stop="between_items",
        resume="all",
        resume_after_stop=True,
    ),
    # 0.7.87: the library's missing fingerprints stop between files; a resume selects the
    # files still missing (its own position is not a list of named items).
    "library.fingerprint.missing": RunSpec(
        hooks="items", items=None, stop="between_items", resume="all"
    ),
    "library.checkup.run": RunSpec(
        hooks="checkup", items=None, stop="between_items", resume="all", resume_after_stop=True
    ),
    # 0.8.63 (JRiver Media Center): the read-only Check stops between folders and reads again;
    # sending a confirmed preview stops between entries and Continue picks up at the first
    # unfinished one (the journal says which); the history copy stops between folders and
    # Continue goes on from its saved position.
    "media_servers.jriver.check": RunSpec(
        hooks="items", items=None, stop="between_items", resume="all"
    ),
    # 0.8.67: a Cancel ends the wait; the changes still count as unread.
    "media_servers.navidrome.scan": RunSpec(
        hooks="items", items=None, stop="between_items", resume="all"
    ),
    "media_servers.waiting.send": RunSpec(
        hooks="media_server_send",
        items=None,
        stop="between_items",
        resume="all",
        resume_after_stop=True,
    ),
    "media_servers.history_copy": RunSpec(
        hooks="checkpoint", items=None, stop="between_items", resume="all", resume_after_stop=True
    ),
    # 0.8.64 (JRiver playlist repair): the read-only preview stops between playlists and reads
    # again; the repair stops between playlists and Continue picks up at the first unfinished
    # one (the journal says which).
    "media_servers.jriver.playlists.repair.preview": RunSpec(
        hooks="items", items=None, stop="between_items", resume="all"
    ),
    "media_servers.jriver.playlists.repair.execute": RunSpec(
        hooks="media_server_send",
        items=None,
        stop="between_items",
        resume="all",
        resume_after_stop=True,
    ),
    # 0.8.63 (Kodi): the read-only Check stops between song pages and reads again; the Clean
    # and a cover refresh stop between their steps and Continue picks up from the journal.
    "media_servers.kodi.check": RunSpec(
        hooks="items", items=None, stop="between_items", resume="all"
    ),
    "media_servers.kodi.album_covers.check": RunSpec(
        hooks="items", items=None, stop="between_items", resume="all"
    ),
    # 0.9.9: the two checks before a change without Undo read Kodi for longer than one request
    # may take; a stopped one starts over.
    "media_servers.kodi.clean.preview": RunSpec(
        hooks="items", items=None, stop="between_items", resume="all"
    ),
    "media_servers.kodi.covers.preview": RunSpec(
        hooks="items", items=None, stop="between_items", resume="all"
    ),
    "media_servers.kodi.clean": RunSpec(
        hooks="items", items=None, stop="between_items", resume="all", resume_after_stop=True
    ),
    "media_servers.kodi.covers.refresh": RunSpec(
        hooks="items", items=None, stop="between_items", resume="all", resume_after_stop=True
    ),
    "media_servers.kodi.album_covers.group.preview": RunSpec(
        hooks="items", items=None, stop="between_items", resume="all"
    ),
    "media_servers.kodi.album_covers.group.execute": RunSpec(
        hooks="items",
        items=None,
        stop="between_items",
        resume="all_new_confirmation",
        preview="media_servers.kodi.album_covers.group.preview",
        resume_after_stop=True,
    ),
    "media_servers.kodi.album_covers.group.undo.preview": RunSpec(
        hooks="items", items=None, stop="between_items", resume="all"
    ),
    "media_servers.kodi.album_covers.group.undo.execute": RunSpec(
        hooks="items",
        items=None,
        stop="between_items",
        resume="all_new_confirmation",
        preview="media_servers.kodi.album_covers.group.undo.preview",
        resume_after_stop=True,
    ),
    "media_servers.kodi.album_covers.scan": RunSpec(
        hooks="items", items=None, stop="between_items", resume="all", resume_after_stop=True
    ),
    # 0.7.88 (part A): the read-only coverage audit stops between folders. 0.8.62: it saves the
    # walk's position (checkpoint hooks: every 30 seconds and when it pauses), so Continue after
    # Pause, Stop or an interruption lists only the folders left and gives the result an
    # uninterrupted walk gives (a walk of other roots starts over).
    "library.coverage.audit": RunSpec(
        hooks="checkpoint", items=None, stop="between_items", resume="all", resume_after_stop=True
    ),
    # 0.7.90 (part B): the read-only content-mismatch audit stops between files. 0.8.62 (the
    # shared controls): it saves its position (checkpoint hooks), so Continue after a Pause or an
    # interruption reads on after the last file read; Cancel discards it.
    "library.content_mismatch.audit": RunSpec(
        hooks="checkpoint", items=None, stop="between_items", resume="all", resume_after_stop=True
    ),
    # 0.7.91 (ruling ay): the read-only audit of approved copies stops between recordings; the
    # rewrite stops between files (each rewrite is complete or not started) and a resume needs
    # a new preview's confirmation.
    "library.approved_contradictions.audit": RunSpec(
        hooks="items", items=None, stop="between_items", resume="all"
    ),
    # 0.7.92: the read-only audit of approved copies' placeholder values stops between copies.
    "library.approved_placeholders.audit": RunSpec(
        hooks="items", items=None, stop="between_items", resume="all"
    ),
    # 0.7.94 part B (A1): the read-only list of the rows Deep Research left
    # deferred stops between the runs it reads; a resume reads again.
    "library.deep_research.deferred": RunSpec(
        hooks="items", items=None, stop="between_items", resume="all"
    ),
    "library.approved_contradictions.rewrite.execute": RunSpec(
        hooks="items",
        items=None,
        stop="between_items",
        resume="all_new_confirmation",
        preview="library.approved_contradictions.rewrite.preview",
    ),
    # 0.7.93: the read-only spelling-split audit stops between its Plex check's chunks; the
    # rewrite stops between files (each rewrite is complete or not started) and a resume needs a
    # new preview's confirmation.
    "library.spelling_splits.audit": RunSpec(
        hooks="items", items=None, stop="between_items", resume="all"
    ),
    # 0.7.96 part B: the stale-frames rewrite stops between files (each file's
    # write is complete or not started); a resume needs a new preview's confirmation.
    # 0.7.97 part B (ruling dj): the MP2 conversion stops between files (each
    # file's conversion or rename is complete or not started).
    "library.mp2_in_mp3.execute": RunSpec(
        hooks="items",
        stop="between_items",
        resume="all_new_confirmation",
        preview="library.mp2_in_mp3.preview",
    ),
    # 0.8.x (unreleased; part C): the content-mismatch rename is one filename-only transaction
    # (complete or rolled back): it stops at its end, and a resume needs a new preview's
    # confirmation. The approval-divergence audit is one read; the reopen stops between files
    # (each file's reopen is complete or not started).
    "library.content_mismatch.rename.execute": RunSpec(
        hooks="items",
        stop="at_end",
        resume="all_new_confirmation",
        preview="library.content_mismatch.rename.preview",
    ),
    # The album is one all-or-restored unit, with progress reported for each track.
    "review.album.apply.execute": RunSpec(
        hooks="tranche",
        items=None,
        stop="at_end",
        resume="all_new_confirmation",
        preview="review.album.apply.preview",
        resume_after_stop=True,
    ),
    # 0.8.65 verification: Approve as is of several tracks stops between tracks; a Continue goes
    # on with the ones not decided yet (0.8.65 second verification: each track is marked
    # decided, approved or left out, as it ends, and only the other selections are run again).
    "review.approve_as_is": RunSpec(
        hooks="decided_items", items="selections", stop="between_items", resume="remaining"
    ),
    # 0.8.65 verification: the start-up catch-up of saved covers stops between files; a Continue
    # writes the ones still owed (each written one is settled).
    "review.saved_covers.catch_up": RunSpec(
        hooks="items", items=None, stop="between_items", resume="all", resume_after_stop=True
    ),
    # Bulk Apply stops between files during repairs and tag writes, including in the browser.
    # Written files keep their own Undo unless a shared playlist requires the batch to be
    # put back. A fresh preview must confirm the selections, each with its candidate. Browser
    # consent names as many records as the run has items.
    "review.apply.bulk_execute": RunSpec(
        hooks="tranche",
        items="selections",
        stop="between_items",
        resume="all_new_confirmation",
        preview="review.apply.bulk_preview",
    ),
    "review.approval_divergence.audit": RunSpec(
        hooks="items", items=None, stop="between_items", resume="all"
    ),
    "review.approval_divergence.reopen.execute": RunSpec(
        hooks="items",
        items=None,
        stop="between_items",
        resume="all_new_confirmation",
        preview="review.approval_divergence.reopen.preview",
    ),
    # 0.8.1: the RIFF-wrapped MP3 remux stops between files (each file's repair is
    # complete or not started); the poster audits stop between albums and the poster repair
    # between albums (a resume needs a new preview's confirmation).
    "library.riff_wrapped_mp3.execute": RunSpec(
        hooks="items",
        stop="between_items",
        resume="all_new_confirmation",
        preview="library.riff_wrapped_mp3.preview",
    ),
    # 0.8.x (part D): the lossless audio repairs stop between files (each file's repair is
    # complete or not started); a resume needs a new preview's confirmation.
    "audio.repair_duration_header.execute": RunSpec(
        hooks="items",
        stop="between_items",
        resume="all_new_confirmation",
        preview="audio.repair_duration_header.preview",
    ),
    "audio.rebuild_flac.execute": RunSpec(
        hooks="items",
        stop="between_items",
        resume="all_new_confirmation",
        preview="audio.rebuild_flac.preview",
    ),
    "audio.replace_from_backup.execute": RunSpec(
        hooks="items",
        stop="between_items",
        resume="all_new_confirmation",
        preview="audio.replace_from_backup.preview",
    ),
    # 0.9.9: comparing the copies decodes every file and its copies whole, and an Undo copies
    # and checks each original. Continue compares again; an Undo leaves the ones put back alone.
    "audio.replace_from_backup.preview": RunSpec(
        hooks="items", items=None, stop="between_items", resume="all"
    ),
    "audio.lossless_repairs.undo": RunSpec(
        hooks="items", items=None, stop="between_items", resume="all", resume_after_stop=True
    ),
    # 0.8.63: the MP4 container repair, like the other lossless repairs.
    "audio.repair_mp4_container.execute": RunSpec(
        hooks="items",
        stop="between_items",
        resume="all_new_confirmation",
        preview="audio.repair_mp4_container.preview",
    ),
    # 0.9.10: the preview reads each song whole. A stopped one has no confirmation, so Continue
    # looks at every song again.
    "audio.repair_files.preview": RunSpec(
        hooks="items", items=None, stop="between_items", resume="all"
    ),
    # The four repairs in one step: it stops between songs and between two repairs of one song.
    "audio.repair_files.execute": RunSpec(
        hooks="items",
        stop="between_items",
        resume="all_new_confirmation",
        preview="audio.repair_files.preview",
    ),
    # Its Continue skips the repairs already undone.
    "audio.repair_files.undo": RunSpec(
        hooks="items", items=None, stop="between_items", resume="all", resume_after_stop=True
    ),
    # 0.9.1: a trim stops between songs; a Continue previews the same cuts again, and a song
    # already trimmed is left as it is.
    "audio.trim.execute": RunSpec(
        hooks="items",
        items="requests",
        stop="between_items",
        resume="all_new_confirmation",
        preview="audio.trim.preview",
        resume_after_stop=True,
    ),
    # 0.9.10: the check decodes every song whole, and an Undo copies and checks each original. A
    # stop comes between two songs. Continue checks again; an Undo leaves the songs already put
    # back alone.
    "audio.trim.preview": RunSpec(hooks="items", items=None, stop="between_items", resume="all"),
    "audio.trim.undo": RunSpec(
        hooks="items", items=None, stop="between_items", resume="all", resume_after_stop=True
    ),
    # 0.8.x (unreleased; part Y): the unreadable files' removal stops between files (each
    # file's carry and move is complete or not started); a resume needs a new preview.
    "library.unreadable.recycle.execute": RunSpec(
        hooks="items",
        stop="between_items",
        resume="all_new_confirmation",
        preview="library.unreadable.recycle.preview",
    ),
    "plex.posters.audit": RunSpec(hooks="items", items=None, stop="between_items", resume="all"),
    # 0.9.10: on a large library a first check reads for minutes; it stops within any of its reads.
    "library.artist_names.audit": RunSpec(
        hooks="items", items=None, stop="between_items", resume="all"
    ),
    "plex.posters.misidentified.audit": RunSpec(
        hooks="items", items=None, stop="between_items", resume="all"
    ),
    "plex.posters.repair.execute": RunSpec(
        hooks="items",
        items="rating_keys",
        stop="between_items",
        resume="all_new_confirmation",
        preview="plex.posters.repair.preview",
    ),
    "library.stale_frames.rewrite.execute": RunSpec(
        hooks="items",
        items=None,
        stop="between_items",
        resume="all_new_confirmation",
        preview="library.stale_frames.rewrite.preview",
    ),
    "library.spelling_splits.rewrite.execute": RunSpec(
        hooks="items",
        items=None,
        stop="between_items",
        resume="all_new_confirmation",
        preview="library.spelling_splits.rewrite.preview",
    ),
    # 0.7.88 part B: the missing audio-quality profiles stop between files; a resume selects
    # the files still missing. The re-audit of past removals stops between groups (each group's
    # restore is complete or not started); a resume needs a new preview's confirmation.
    "library.audio_quality.missing": RunSpec(
        hooks="items", items=None, stop="between_items", resume="all"
    ),
    # 0.8.37 part RP: the full-decode verification stops between files; a resume selects the
    # files still to verify (a stored result is current, so it is not decoded again).
    "library.decode_verify.audit": RunSpec(
        hooks="decode_verify", items=None, stop="between_items", resume="all"
    ),
    # 0.8.36 part LM: the genres read stops between batches; a resume selects the rows
    # still missing.
    "library.genres.read": RunSpec(hooks="items", items=None, stop="between_items", resume="all"),
    # 0.8.37 part AC2: the evidence confidence refresh stops between batches; a Continue selects
    # the candidates still missing.
    "library.evidence_confidence.refresh": RunSpec(
        hooks="items", items=None, stop="between_items", resume="all"
    ),
    # 0.8.58: the accuracy report stops between batches of decisions and the refit preview
    # between its fits. 0.8.59: each saves its position after every finished batch or fit
    # (checkpoint hooks), so Continue (after Pause, Stop or an interruption) goes on from there;
    # only the reading of the decisions is done again. Nothing is stored before it finishes.
    "library.accuracy_report.run": RunSpec(
        hooks="checkpoint", items=None, stop="between_items", resume="all", resume_after_stop=True
    ),
    "library.evidence_confidence.refit.preview": RunSpec(
        hooks="checkpoint", items=None, stop="between_items", resume="all", resume_after_stop=True
    ),
    # 0.8.62 (plugins that propose, phase 5 part 2): a plugin run stops between batches and
    # saves its position after each one (checkpoint hooks); its plan is frozen in the run's
    # folder, so Continue goes on with the next batch, never repeating or skipping one.
    "library.plugins.run": RunSpec(
        hooks="checkpoint", items=None, stop="between_items", resume="all", resume_after_stop=True
    ),
    # 0.8.14: the cover facts read stops between files; a resume selects the files
    # still missing.
    "library.cover_facts.read": RunSpec(
        hooks="items", items=None, stop="between_items", resume="all"
    ),
    "library.changed_files.run": RunSpec(
        hooks="checkpoint",
        items=None,
        stop="between_items",
        resume="all",
        resume_after_stop=True,
        lease_bound=True,
    ),
    # 0.9.10: its confirmation names the decisions, those already undone with it included, so
    # Continue goes on with the ones left.
    "library.changed_files.undo.execute": RunSpec(
        hooks="items",
        items=None,
        stop="between_items",
        resume="all",
        resume_after_stop=True,
        lease_bound=True,
    ),
    # 0.8.63: checking files again stops between files; a resume selects the files still
    # checked by an older version of the integrity audit (the ones checked are current).
    "library.integrity_recheck.run": RunSpec(
        hooks="items", items=None, stop="between_items", resume="all"
    ),
    "library.duplicates.reaudit.execute": RunSpec(
        hooks="plex_sync",
        items=None,
        stop="between_items",
        resume="all_new_confirmation",
        preview="library.duplicates.reaudit.preview",
    ),
    # 0.8.36 part DQ: proposing stops between pages of past removals; a resume proposes again
    # (recording an unchanged item again keeps its decision).
    "library.duplicates.reaudit.propose": RunSpec(
        hooks="items", items=None, stop="between_items", resume="all"
    ),
    # 0.7.89: the Various Artists split audit and repair stop between items (pages, batches);
    # the repair resumes with the same confirmation (a track already repaired is skipped). The
    # playlist repair stops between edits; a resume needs a new preview's confirmation.
    "plex.various_artists_splits.audit": RunSpec(
        hooks="plex_sync", items=None, stop="between_items", resume="all"
    ),
    "plex.various_artists_splits.repair.preview": RunSpec(
        hooks="plex_sync", items=None, stop="between_items", resume="all"
    ),
    "plex.various_artists_splits.repair.execute": RunSpec(
        hooks="plex_sync", stop="between_items", resume="all"
    ),
    # 0.7.98 part A: the past removals' user data. The audit and the preview read
    # a Plex database backup and stop between their steps; the restore stops between retained
    # copies (each carry is complete or not started); a resume needs a new preview.
    "library.duplicates.user_data.audit": RunSpec(
        hooks="plex_sync", items=None, stop="between_items", resume="all"
    ),
    "library.duplicates.user_data.restore.preview": RunSpec(
        hooks="plex_sync", items=None, stop="between_items", resume="all"
    ),
    "library.duplicates.user_data.restore.execute": RunSpec(
        hooks="plex_sync",
        items=None,
        stop="between_items",
        resume="all_new_confirmation",
        preview="library.duplicates.user_data.restore.preview",
    ),
    "plex.playlists.duplicate_removals.audit": RunSpec(
        hooks="plex_sync", items=None, stop="between_items", resume="all"
    ),
    "plex.playlists.duplicate_removals.repair.preview": RunSpec(
        hooks="plex_sync", items=None, stop="between_items", resume="all"
    ),
    "plex.playlists.duplicate_removals.repair.execute": RunSpec(
        hooks="plex_sync",
        items=None,
        stop="between_items",
        resume="all_new_confirmation",
        preview="plex.playlists.duplicate_removals.repair.preview",
    ),
    "library.full_auto.batches.preview": RunSpec(
        hooks="plex_sync", stop="between_items", resume="all"
    ),
    "library.full_auto.batches.execute": RunSpec(
        hooks="full_auto", items="batches", stop="between_items", resume="all"
    ),
    "library.recovery.restore.execute": RunSpec(
        hooks="plex_sync",
        items=None,
        stop="between_items",
        resume="all_new_confirmation",
        preview="library.recovery.restore.preview",
    ),
    # 0.9.10: a song already moved back is not listed again by the next preview.
    "library.recovery.restore.undo.execute": RunSpec(
        hooks="plex_sync",
        items=None,
        stop="between_items",
        resume="all_new_confirmation",
        preview="library.recovery.restore.undo.preview",
    ),
    # A fresh count and consent cover only the remaining recording IDs after Stop.
    "library.conductor_research.run": RunSpec(hooks="items", items=None, stop="between_items"),
    # 0.9.8: likewise the artists whose name in your alphabet is not saved yet.
    "library.artist_names.alphabet_lookup.run": RunSpec(
        hooks="items", items=None, stop="between_items"
    ),
    # 0.8.37 part AI: the AI research report and the cover reading stop between tracks (each
    # answer is stored as it arrives); Continue runs them again with the same arguments and the
    # answered tracks are skipped without sending anything.
    "library.ai_research_report.run": RunSpec(
        hooks="items", items=None, stop="between_items", resume="all"
    ),
    "library.cover_reading.run": RunSpec(
        hooks="items", items=None, stop="between_items", resume="all"
    ),
}
DEFAULT_SPEC: Final = RunSpec()


def spec_of(operation: str) -> RunSpec:
    return RUN_SPECS.get(operation, DEFAULT_SPEC)


def _key(value: str) -> str:
    return os.path.normcase(os.path.abspath(value))


def _submit_problem(operation: str, arguments: Mapping[str, Any]) -> str | None:
    """0.7.85: what a run of ``operation`` would be refused for before it does anything.

    Example: a ``library.tranche.execute`` run was submitted with the
    confirmation_id of a preview that listed problems (null); the run was created and failed
    at once with "does not match". Such a run is now refused at submit with the reason.
    """

    if operation == "review.letters.execute":
        from beatneat.domain.garbled_letters import LetterExecuteRequest

        try:
            LetterExecuteRequest.model_validate(arguments)
        except ValueError:
            return "Use only the letter preview confirmation and the selected row numbers."
    if operation == "library.tags.undo":
        from beatneat.automation.tag_editor_batches import TagUndoRequest

        try:
            TagUndoRequest.model_validate(arguments)
        except ValueError:
            return "Undo needs the exact operation ID of a tag edit."
    if operation == "library.changed_files.run":
        from beatneat.automation.changed_files import check_options

        try:
            check_options(arguments)
        except ValueError as error:
            return str(error)
    if operation == "library.changed_files.undo.execute":
        from beatneat.automation.comparison_undo import check_selection

        try:
            check_selection(operation, arguments)
        except ValueError as error:
            return str(error)
    if operation == "history.recovery_attention":
        # No user-supplied path, or arbitrary text disguised as a page number, may
        # enter a run of the earlier-failure check.
        limit, offset = arguments.get("limit", 1000), arguments.get("offset", 0)
        if (
            set(arguments) - {"earlier_failures", "limit", "offset"}
            or type(arguments.get("earlier_failures", False)) is not bool
            or type(limit) is not int
            or not 1 <= limit <= 1000
            or type(offset) is not int
            or offset < 0
        ):
            return "Use earlier_failures, a limit from 1 to 1,000 and a nonnegative offset."
    if operation == "settings.update":
        from beatneat.application.media_server_settings import validate_navidrome_connection

        changes = arguments.get("changes")
        if isinstance(changes, Mapping) and "media_server_navidrome" in changes:
            try:
                validate_navidrome_connection(changes["media_server_navidrome"])
            except ValueError as error:
                return str(error)
    if operation == "library.tranche.execute":
        from beatneat.automation.tranche_operations import tranche_submit_problem

        return tranche_submit_problem(arguments)
    if operation == "maintenance.interrupted_stage.clear":
        ids = arguments.get("operation_ids")
        confirmation = arguments.get("confirmation_id")
        if not isinstance(confirmation, str) or not confirmation.strip():
            return "Preview the interrupted-stage copies first and supply its confirmation ID."
        if not isinstance(ids, list) or not ids or not all(isinstance(item, str) for item in ids):
            return "Supply the operation IDs of the unprotected folders in the preview."
        if not isinstance(arguments.get("_interrupted_stage_root"), str):
            return "The run needs the configured backup folder."
    return None


# 0.9.1: the lossless repairs say for every file how it ended; how the run lists it (anything
# else failed). A run stopped before a file leaves it for Continue.
_LOSSLESS_REPAIRS: Final = frozenset(
    {
        "audio.repair_duration_header.execute",
        "audio.rebuild_flac.execute",
        "audio.replace_from_backup.execute",
        "audio.repair_mp4_container.execute",
        "audio.trim.execute",
        "audio.repair_files.execute",
    }
)
_REPAIR_ITEM_STATES: Final = {
    "repaired": "completed",
    "not_needed": "completed",
    "not_started": "pending",
    "refused": "skipped",
}
# Repair files also says when a song waits for a choice or has no repair for its format, and when
# it was stopped between two repairs: Continue does the rest.
_REPAIR_FILES_STATES: Final = {
    **_REPAIR_ITEM_STATES,
    "needs_choice": "skipped",
    "skipped": "skipped",
    "stopped": "pending",
}
# Arguments whose items are objects that name their file in ``path``.
_OBJECT_ITEMS: Final = frozenset({"selections", "requests"})


def _items_of(spec: RunSpec, arguments: Mapping[str, Any]) -> list[str]:
    if spec.items is None:
        return []
    value = arguments.get(spec.items)
    if value is None and spec.items == "paths":
        value = arguments.get("path")  # a one-file operation (review.apply.execute ...)
    if spec.items == "batches" and isinstance(value, list | tuple):
        # 0.7.82 part B: a planned run's items are the paths of all its batches, in order.
        return [
            str(path)
            for batch in value
            if isinstance(batch, Mapping)
            for path in (batch.get("paths") or [])
            if isinstance(path, str)
        ]
    if spec.items in _OBJECT_ITEMS and isinstance(value, list | tuple):
        return [
            item["path"]
            for item in value
            if isinstance(item, Mapping) and isinstance(item.get("path"), str)
        ]
    if isinstance(value, str):
        return [value]
    if isinstance(value, list | tuple):
        return [str(item) for item in value if isinstance(item, str | int)]
    return []


def _report(message: str) -> None:
    print(f"operation runs: {message}", file=sys.stderr, flush=True)


def error_document(error: BaseException) -> dict[str, Any]:
    """A failed run's error: the type, the message, the HTTP status the call would have had."""

    from beatneat.application.bulk_metadata_mutation import BulkMetadataMutationError
    from beatneat.application.filename_rename import FilenameRenameError
    from beatneat.application.metadata_mutation import MetadataMutationError
    from beatneat.automation.tag_editor import LetterRepairChanged

    document: dict[str, Any] = {"type": type(error).__name__, "message": str(error)[:4000]}
    if isinstance(error, WriterLeaseUnavailableError):
        document.update(http_status=503, error=str(getattr(error, "code", "writer_unavailable")))
    elif isinstance(error, LaneUnavailableError):
        document.update(http_status=409, error=error.code)
    elif isinstance(error, FilenameRenameError):
        document.update(http_status=409, detail=error.document())
    elif isinstance(error, LetterRepairChanged):
        document.update(http_status=409, error="refused", detail=error.document())
    elif isinstance(error, (MetadataMutationError, BulkMetadataMutationError)):
        try:
            from .transaction_refusals import media_write_error_detail

            detail = media_write_error_detail(error)
        except Exception:
            detail = None
        document.update(http_status=409, detail=detail)
    elif (refusal := _transaction_refusal(error)) is not None:
        # 0.8.37 (part LA): a refused cover write, duplicate removal, conversion or folder-art
        # move, as the HTTP API answers it.
        document.update(http_status=409, detail=refusal)
    elif isinstance(error, ValueError):
        document.update(http_status=400, error="refused")
    else:
        document.update(http_status=500)
    return document


def pause_origin_of(control: str | None, origin: str | None) -> str | None:
    """0.8.64 review: who asked the request ``control`` (its ``origin`` as stored): a Pause's
    asker (the user's when unnamed), ``drain`` for a drain's; None for a Cancel or nothing."""

    if control == "pause":
        return origin or USER_PAUSE_ORIGIN
    if control == "drain":
        return "drain"
    return None


def _stronger(origin: str | None, than: str | None) -> bool:
    return _PAUSE_RANK.get(origin or "", 0) > _PAUSE_RANK.get(than or "", 0)


def _no_writer() -> str | None:
    return None


def _any_epoch() -> object | None:
    return ""


def _writer_of(row: RunRow) -> str | None:
    """T1013e: the writer lease the run's segment runs under (its progress document)."""

    writer = row.progress.get("writer") if isinstance(row.progress, Mapping) else None
    return writer if isinstance(writer, str) and writer else None


class NotWriterError(ValueError):
    """T1013e: a schedule's change refused because this process does not hold the writer
    lease (checked in the change's own transaction). T1013f: also a run's progress or end
    refused because the lease its segment runs under is no longer this process's."""


NOT_WRITER: Final = (
    "This program does not hold the database writer lease now, so the schedule changed nothing. "
    "The program that writes carries on."
)
# T1013g: the stop reason of a segment ended interrupted because its writer permit no longer
# held while this process held the lease the run recorded again (``_end_interrupted``).
WRITER_LEASE_LOST: Final = "writer_lease_lost"
# T1013f: a run's own write refused (its segment's writer permit no longer holds).
RUN_NOT_WRITER: Final = (
    "This program no longer holds the database writer lease this run started under, so its "
    "progress and end were not saved here. The program that writes carries it on."
)


def _keeps_users_pause(row: RunRow) -> bool:
    """T1013d: whether the run holds a Pause of the user's it has not reached (asked, or kept
    when its program ended first: ``mark_interrupted``)."""

    return pause_origin_of(row.control, row.pause_origin) == USER_PAUSE_ORIGIN or (
        row.control is None and row.pause_origin == USER_PAUSE_ORIGIN
    )


def _moved_on(run_id: str, segment: int | None, expected: int | None) -> str:
    """T1013d: a schedule's Pause or Continue of a run that moved on since it looked."""

    where = "" if segment is None or expected is None else f" (segment {segment}, not {expected})"
    return (
        f"Operation run {run_id} moved on since the schedule looked at it{where}: it was "
        "paused, continued or paused by you meanwhile, so the schedule leaves it as it is."
    )


def _paused_at(status: str, segments: Sequence[Any]) -> str | None:
    """0.8.64 review: when a paused run paused (its last segment's end); None otherwise."""

    if status != "paused" or not segments or not isinstance(segments[-1], Mapping):
        return None
    finished = segments[-1].get("finished_at")
    return str(finished) if finished else None


def shown_status(status: str, stop_reason: str | None) -> str:
    """0.8.60: the status a run's documents show: ``refused`` for a failed run its operation
    refused before doing any work (stored ``failed`` with ``stop_reason`` ``refused``)."""

    return REFUSED if status == "failed" and stop_reason == REFUSED else status


def _failed_measurement(row: RunRow) -> bool:
    return (
        row.operation in CONTINUABLE_MEASUREMENTS
        and shown_status(row.status, row.stop_reason) == "failed"
    )


def _refused_before_work(state: _RunState, error: Mapping[str, Any]) -> bool:
    """0.8.60: whether a failed run's error is its operation's refusal before any work: a
    refusal (``ValueError``) in the run's first segment, before any progress report, with no
    item finished and no position saved. 0.8.65: a playlist job says when its write begins;
    until then it has only read, whatever progress it reported."""

    # A changed recording is a structured 409, but the same pre-write refusal as
    # a stale Review confirmation. Keep the original detail for all clients.
    detail = error.get("detail")
    refusal = detail.get("write_refusal") if isinstance(detail, Mapping) else None
    changed = isinstance(refusal, Mapping) and refusal.get("reason") == "source_changed"
    if (
        (error.get("error") != REFUSED and not changed)
        or state.segment != 1
        or state.carried_done is not None
    ):
        return False
    with state.lock:
        if state.spec.stop == "before_write":
            return not state.write_started
        return (
            state.events == 0
            and state.checkpoint is None
            and not any(item.state in {"completed", "failed"} for item in state.item_states)
        )


def _transaction_refusal(error: BaseException) -> dict[str, Any] | None:
    try:
        from .transaction_refusals import transaction_refusal_detail

        return transaction_refusal_detail(error)
    except Exception:
        return None


# 0.8.59: where an operation with ``checkpoint`` hooks keeps its saved position: the key of its
# run's result (see the module). While the run runs, the result holds only this.
CHECKPOINT_KEY: Final = "checkpoint"


def uses_checkpoints(operation: str) -> bool:
    """Whether ``operation`` saves its position for Continue (``RunSpec.hooks`` ``checkpoint``;
    0.8.64 review T1008k: also the Full decode check, which saves it in the transaction of each
    of its saves rather than through the flusher)."""

    return spec_of(operation).hooks in _POSITION_HOOKS


# 0.8.64 (review T1008k): the hooks whose operations keep a position in their run's result.
_POSITION_HOOKS: Final = frozenset({"checkpoint", "decode_verify"})


@dataclass(frozen=True, slots=True)
class _DecodePosition:
    """0.8.64 (review T1008k): a Full decode check run's saved position."""

    run: str | None
    started_at: str | None
    processed: int
    skipped: tuple[str, ...]
    unread: tuple[tuple[str, int], ...]


def decode_position(document: object) -> _DecodePosition | None:
    """0.8.64 (review T1008k): the position a Full decode check run saved (None: none)."""

    if not isinstance(document, Mapping):
        return None
    run, started, processed = (
        document.get("run"),
        document.get("started_at"),
        document.get("processed"),
    )
    skipped = document.get("skipped")
    unread = document.get("unread")
    return _DecodePosition(
        run if isinstance(run, str) and run else None,
        started if isinstance(started, str) and started else None,
        processed if type(processed) is int and processed > 0 else 0,
        tuple(key for key in skipped if isinstance(key, str)) if isinstance(skipped, list) else (),
        tuple(
            sorted(
                (key, count)
                for key, count in unread.items()
                if isinstance(key, str) and type(count) is int and count > 0
            )
        )
        if isinstance(unread, Mapping)
        else (),
    )


def _interrupted_decode_position(row: RunRow) -> dict[str, Any]:
    """0.8.64 (review T1008k): what an interrupted Full decode check hands the run that continues
    it: the position it saved with its last save, else (it saved none, or an earlier release
    ran it) its start and the files its progress counted as done. Review T1008l: then without a
    run key (its results carry none), so Continue leaves out what was saved since its start, by
    the date rule of earlier releases."""

    saved = checkpoint_of(row.operation, row.result)
    if saved is not None:
        return saved
    progress = row.progress if isinstance(row.progress, Mapping) else {}
    done = progress.get("done")
    return {
        "run": None,
        "started_at": row.started_at or row.submitted_at,
        "processed": done if type(done) is int and done > 0 else 0,
        "skipped": [],
        "unread": {},
    }


def checkpoint_of(operation: str, result: object) -> dict[str, Any] | None:
    """The position a run of ``operation`` saved in ``result`` (None: none, or it saves none)."""

    if not uses_checkpoints(operation) or not isinstance(result, Mapping):
        return None
    value = result.get(CHECKPOINT_KEY)
    return copy.deepcopy(dict(value)) if isinstance(value, Mapping) else None


def public_result(operation: str, result: object) -> Any:
    """A run's result as its documents show it: without the saved position of an operation
    with ``checkpoint`` hooks (None while the run holds nothing else)."""

    if not uses_checkpoints(operation) or not isinstance(result, Mapping):
        return result
    if CHECKPOINT_KEY not in result:
        return result
    shown = {key: value for key, value in result.items() if key != CHECKPOINT_KEY}
    return shown or None


def _stopped(result: object) -> bool:
    """The operation's result says it stopped early (0.8.22: also ``stopped`` and the
    ``status`` ``stopped`` some operations return)."""

    return isinstance(result, Mapping) and (
        result.get("cancelled") is True
        or result.get("stopped") is True
        or result.get("status") in {"cancelled", "stopped"}
    )


# 0.8.22: the words every UI uses for a run's controls (the API names stay). 0.8.61: Pause,
# Continue and Cancel; there is no Stop (``operations.runs.stop`` is a deprecated alias of pause).
CONTROL_LABELS: Final = {"pause": "Pause", "resume": "Continue", "cancel": "Cancel"}
# Why a run of an operation that cannot stop between items can only be paused or cancelled
# before it starts.
AT_END_NOTE: Final = (
    "This operation runs as one step: it can't pause or be cancelled part-way, so Pause and "
    "Cancel work only before it starts."
)
# 0.8.23: the bulk tools write in chunks and stop between them; the one operation left
# that stops only before it starts says why in its own words (0.9.9: and two Plex ones).
AT_END_NOTES: Final = {
    "plex.artists.various.consolidate.execute": (
        "One Plex merge request for the Various Artists items and a retitle, finished in "
        "seconds: it can't pause or be cancelled part-way, so Pause and Cancel work only before "
        "it starts."
    ),
    "plex.album_duplicates.consolidate.execute": (
        "The merges you confirmed run one after another and each is checked in Plex: they can't "
        "pause or be cancelled part-way, so Pause and Cancel work only before they start."
    ),
    "plex.artists.repair.execute": (
        "The repairs you confirmed run one after another and each is checked in Plex: they can't "
        "pause or be cancelled part-way, so Pause and Cancel work only before they start."
    ),
}


def stop_note(operation: str) -> str | None:
    """Why a run of ``operation`` can stop only before it starts (None: it stops between
    items)."""

    mode = spec_of(operation).stop
    if mode == "before_write":
        return "Cancel works until writing begins. The write then finishes on its own."
    if mode != "at_end":
        return None
    return AT_END_NOTES.get(operation, AT_END_NOTE)


# 0.7.94 (part A): a tranche job paused at its gate or for the visual check after its pilot
# (P1), or by a Plex outage (F8).
GATE_FAILED = "gate_failed"
PILOT_REVIEW = "pilot_review"
PLEX_UNREACHABLE = "plex_unreachable"
# 0.8.61: Check matched tracks against MusicBrainz pauses itself when MusicBrainz stops answering
# (``musicbrainz_unavailable``) and when its process may no longer write (``writer_unavailable``:
# a closing window, or the writer moved to another process).
SELF_PAUSE_REASONS = frozenset(
    {
        batch_failures.THRESHOLD,
        SOURCE_UNREACHABLE,
        GATE_FAILED,
        PILOT_REVIEW,
        PLEX_UNREACHABLE,
        "fill_storage",
        "lyrics_provider_unavailable",
        "musicbrainz_unavailable",
        # 0.9.10: the person switched the lookups off, or nobody can tell: the saved settings
        # can't be read (``application/lookup_consent``).
        "lookups_off",
        "settings_unreadable",
        "writer_unavailable",
        # 0.8.64: the glitch check alone met files in a row a share that answers could not give
        # (decode_verify_runs.SHARE_UNAVAILABLE): Continue only, never resumed by itself.
        "share_unavailable",
        "session_limit",
        "database_busy",
        # 0.8.64 (bus 0108): a JRiver send JRiver cut off (application/jriver_follow_up).
        "jriver_not_answering",
        "jriver_sign_in_refused",
        "jriver_playlist_short",
        # 0.8.64 (review T1008l): the Full decode check left files to read again, each under its
        # few tries (decode_verify_runs.READ_AGAIN): Continue only.
        "read_again",
        # 0.8.64 (review T1008r): a deep check-up's decode stage saw the Library change while it
        # ran (checkup_operations.LIBRARY_CHANGED): Continue only, which counts it again.
        "library_changed",
    }
)


def self_paused(result: object) -> str | None:
    """0.7.93: the stop reason of an operation that paused its own run (its result says
    ``paused`` and names a ``stop_reason``: ``source_unreachable``; 0.7.94 part A also
    ``gate_failed``, ``pilot_review`` and ``plex_unreachable``), else None."""

    if not isinstance(result, Mapping) or result.get("paused") is not True:
        return None
    reason = result.get("stop_reason")
    if reason == "gate":  # a tranche job's own name for its failed gate
        return GATE_FAILED
    return reason if isinstance(reason, str) and reason in SELF_PAUSE_REASONS else None


def unreachable_roots(result: object) -> list[str]:
    """The volume roots a run paused by an outage waits for (its result's ``unreachable``)."""

    if not isinstance(result, Mapping):
        return []
    unreachable = result.get("unreachable")
    roots = unreachable.get("roots") if isinstance(unreachable, Mapping) else None
    if not isinstance(roots, list | tuple):
        return []
    return [str(root) for root in roots if isinstance(root, str) and root]


# 0.8.61: what a Pause, Cancel or Continue request did (``outcome`` in its answer, with
# ``message`` in plain words).
OUTCOME_MESSAGES: Final[Mapping[str, str]] = {
    "pause_requested": (
        "Pause was asked for. The run stops at its next safe point and keeps its progress for "
        "Continue."
    ),
    "cancel_requested": (
        "Cancel was asked for. The run stops at its next safe point and its progress is discarded."
    ),
    "cancelled": "The run was cancelled and its progress was discarded.",
    "already_cancelling": (
        "Cancel was already asked for, so the run is not paused. It stops at its next safe "
        "point and its progress is discarded."
    ),
    "pause_already_completed": (
        "Too late to pause: the run had already finished all its work, so it completed."
    ),
    "cancel_already_completed": (
        "Too late to cancel: the run had already finished all its work, so it completed and "
        "nothing was cancelled."
    ),
    "pause_already_finished": "Too late to pause: the run had already ended.",
    "cancel_already_finished": "Too late to cancel: the run had already ended.",
    "continued": "The run continues.",
    # 0.8.64 review (T1013d): Pause of a run its schedule paused makes the pause the user's.
    "paused_by_you": (
        "It was already paused by its schedule. Now it is paused by you, so it waits for your "
        "Continue."
    ),
    "already_continued": (
        "This run was already continued, so it was not started again. This is the run that "
        "continues it."
    ),
}
# 0.8.61: Continue of an interrupted run its Cancel ended, and Cancel of one that continues.
CONTINUE_AFTER_CANCEL: Final = (
    "This run was cancelled, so it cannot continue: its progress was discarded. Start it again "
    "to begin fresh."
)
CANCEL_AFTER_CONTINUE: Final = (
    "This run was already continued, so there is nothing here to cancel. Cancel the run that "
    "continues it."
)
ALREADY_CANCELLED: Final = "This run was already cancelled, so there is nothing left to cancel."
# 0.8.62: Continue of a browser Apply that another Continue claimed first.
BROWSER_APPLY_ALREADY_CONTINUED: Final = (
    "This Apply was already continued, so it was not started again. Check its progress in "
    "the job list."
)


def _answer(document: dict[str, Any], outcome: str) -> dict[str, Any]:
    """A control request's answer: the run's document, what the request did and why."""

    public = outcome.split("_", 1)[1] if outcome.startswith(("pause_", "cancel_")) else outcome
    return {**document, "outcome": public, "message": OUTCOME_MESSAGES[outcome]}


class _CancelArrived(Exception):
    """A Cancel was stored for a run while its process was ending it paused (0.8.61)."""


class _AlreadyContinued(Exception):
    """Another run claimed the interrupted run first (0.8.61); ``successor`` is that run."""

    def __init__(self, successor: tuple[str, bool] | None) -> None:
        super().__init__("already continued")
        self.successor = successor


@dataclass(slots=True)
class _Item:
    state: str = "pending"
    stage: str | None = None
    outcome: str | None = None
    detail: dict[str, Any] | None = None


@dataclass(slots=True)
class _RunState:
    """A run this process executes (its in-memory, authoritative state)."""

    run_id: str
    operation: str
    spec: RunSpec
    lane: str | None
    transport: str
    arguments: dict[str, Any]
    items: list[str]
    segment: int
    submitted_at: str
    status: str
    started_at: str | None = None
    finished_at: str | None = None
    control: str | None = None
    stop_reason: str | None = None
    result: Any = None
    error: dict[str, Any] | None = None
    segments: list[Any] = field(default_factory=list)
    item_states: list[_Item] = field(default_factory=list)
    index: dict[str, int] = field(default_factory=dict)
    dirty: set[int] = field(default_factory=set)
    progress_dirty: bool = True
    stage: str | None = None
    message: str | None = None
    position: dict[str, int] | None = None
    position_pace_done: int | None = None
    events: int = 0
    last_event_at: str | None = None
    waiting_for: dict[str, Any] | None = None
    review_confirmations: tuple[str, ...] = field(init=False, default=())
    waited_for_apply: bool = field(init=False, default=False)
    activity_id: str | None = None
    started_monotonic: float | None = None
    # 0.8.22: the progress against the whole scope and its ETA (on ``clock``), and
    # whether the operation saw a pause or stop request (``should_stop`` answered True).
    clock: Callable[[], float] = time.monotonic
    scope: ScopeProgress = field(init=False)
    # The local menu can read this immutable triple without walking the items or
    # advancing the estimate. It includes carried and cached work, unlike the pace.
    local_counts: tuple[int | None, int | None, int | None] = (None, None, None)
    stop_observed: bool = False
    # Single writes stop only before this boundary. For identified Review, the
    # boundary also closes the durable "no write yet" evidence before any mutation.
    write_started: bool = False
    playlist_parts: bool = False
    record_review_boundary: Callable[[_RunState], None] | None = None
    # 0.8.61: how the segment ends, once its operation has returned and that was decided (a
    # Pause or Cancel asked for after that comes too late and is answered so).
    ending: str | None = None
    # 0.8.64: who asked the Pause in ``control`` (``pause_origin_of``): ``user`` (None too),
    # ``schedule_window``, ``schedule_disabled`` or ``closing`` (``pause_live_runs``); the
    # segment's stop reason says it.
    pause_origin: str | None = None
    # 0.8.64 review (T1013d): who asked the segment's Pause was read for its stop reason; a
    # stronger Pause asked from now on is applied to the paused run instead (``_take_pause``).
    pause_decided: bool = False
    # T1013e: the user's in-memory Pause (``pause_live``) acknowledged after that, before the
    # pause was made in memory: the pause being written becomes the user's.
    take_after_finish: bool = False
    # T1013e: the writer lease this segment runs under (its holder; None without a lease), kept
    # in the progress document: who owns the run is its lease, not its process number.
    writer: str | None = None
    # T1013f: the writer permit the operation took when its segment started (a measurement:
    # ``write_under``); the run's progress and end are written only while it holds.
    permit: Any = None
    # 0.8.x (unreleased, ruling ds): what the run's earlier segments did, for the ETA over the
    # whole run: their active seconds (None: unknown, a segment of before 0.8.x) and the done
    # count, total and unit ("position" or "items") the last one reached.
    carried_seconds: float | None = None
    carried_done: int | None = None
    carried_total: int | None = None
    carried_unit: str | None = None
    # 0.8.x (unreleased): whether the segment's first count set what its estimate builds on.
    scope_based: bool = False
    persisted: bool = True
    # T1013h: a lease-bound run's end kept here (refused by the lease); the flusher writes it
    # once this process holds the lease the run recorded again (``_retry_kept_ends``). Whether
    # its failure to be written was said already.
    end_pending: bool = False
    end_reported: bool = False
    # T1013i: a kept end refused under a writer lease acquisition (``writer_epoch``) is tried
    # again under it only from ``end_retry_at`` on (:data:`KEPT_END_RETRY_SECONDS`).
    end_refused_epoch: object = None
    end_retry_at: float = 0.0
    foreground: bool = False
    resumed_from: str | None = None
    # 0.8.67: a person pressed Continue for this segment (not the server, a schedule or an app).
    continued_by_person: bool = False
    # 0.8.59: the position an operation with checkpoint hooks saved last (handed back on
    # Continue), and whether the flusher still has to write it.
    checkpoint: dict[str, Any] | None = None
    checkpoint_dirty: bool = False
    lock: threading.Lock = field(default_factory=threading.Lock)
    # Held while one snapshot of the state is written, so writes of one run never cross.
    write_lock: threading.Lock = field(default_factory=threading.Lock)
    changed: threading.Condition = field(init=False)

    def __post_init__(self) -> None:
        self.changed = threading.Condition(self.lock)
        self.scope = ScopeProgress(clock=self.clock)
        if self.transport == "desktop_review" and self.operation in BROWSER_APPLY_OPERATIONS:
            confirmation = self.arguments.get("confirmation_id")
            if isinstance(confirmation, str) and len(confirmation) == 64:
                # A history-only confirmation is a digest of the full-backup ID. The two
                # choices overlap here, but dispatch always verifies the exact choice.
                self.review_confirmations = (confirmation, backup_confirmation(confirmation, False))
        if not self.item_states:
            self.item_states = [_Item() for _ in self.items]
        self.index = {}
        for position, item in enumerate(self.items):
            self.index.setdefault(_key(item), position)
            self.index.setdefault(item, position)

    # ---- hooks (called from the operation's threads; in memory only) --------------------------
    def should_stop(self) -> bool:
        if self.control is not None:
            self.stop_observed = True
            return True
        return False

    def waiting(self, note: Mapping[str, Any] | None) -> None:
        """0.8.64 review (T1013d): what the running operation waits for (its progress document's
        ``waiting_for``: read lanes held by reads still finishing), or None once it goes on."""

        with self.lock:
            self.waiting_for = None if note is None else dict(note)
            self._track_wait()
            self.progress_dirty = True
            self.changed.notify_all()

    def _track_wait(self) -> None:
        """A repeated admission check must not reset the wait's clock."""
        if not self.scope.started:
            self.scope.start(None)
        note = self.waiting_for or {}
        reason = ""
        if self.status == "queued" or note:
            reason = str(note.get("message") or "Waiting to start")
            for conflict in note.get("conflicts") or ():
                if isinstance(conflict, dict) and conflict.get("operation"):
                    name = run_kind(str(conflict["operation"])).name
                    reason = f"Waiting for {name}"
                    break
        self.scope.wait(reason)

    def write_under(self, permit: Any) -> None:
        """0.8.64 review (T1013f): the writer permit (``automation/writer_permit``) the operation
        commits this segment under: the run's own progress and end are written under it too,
        each checked in its transaction (``WriterPermit.holds_lease_in``). Once the lease is
        another process's, nothing more of the segment lands; the run is left to the writer."""

        with self.lock:
            self.permit = permit

    def playlist_progress(self, message: str) -> None:
        with self.lock:
            self._touch(None, message)

    def require_desktop_writer(self) -> None:
        if self.transport == "desktop_review" and self.permit is not None and not self.permit():
            raise WriterPermitRefused("The Review writer changed. Open a fresh preview.")

    def review_should_stop(self) -> bool:
        self.require_desktop_writer()
        return self.should_stop()

    def allow_playlist_stop(self) -> None:
        with self.lock:
            self.playlist_parts = True
            self.progress_dirty = True

    def begin_playlist_write(self, message: str) -> bool:
        """Verify the writer, then settle Cancel and entry into the write under the same lock."""
        self.require_desktop_writer()
        with self.lock:
            if self.should_stop():
                return False
            self.write_started = True
            self._touch("writing", message)
        if self.record_review_boundary is not None:
            self.record_review_boundary(self)
        return True

    def before_review_write(self) -> None:
        """A multi-file job still accepts Stop between files after this point."""
        self.require_desktop_writer()
        if self.record_review_boundary is not None:
            with self.lock:
                self.write_started = True
                self.progress_dirty = True
            self.record_review_boundary(self)

    def hooks(self, kind: str) -> dict[str, Any]:
        """The keyword callbacks of one handler kind (see ``RunSpec.hooks``)."""

        if kind == "full_auto":
            return {
                "is_cancelled": self.should_stop,
                "event_callback": self.full_auto_event,
                "progress": self.position_progress,
            }
        if kind == "artwork_undo":
            return {"require_writer": self.before_review_write}
        if kind == "album_undo" and self.operation != "review.stopped_batch_undo.execute":
            return {
                "is_cancelled": self.review_should_stop,
                "progress": self.position_progress,
                "operation_run_id": self.run_id,
            }
        if kind in {"duplicate_batches", "checkup", "album_undo"}:
            previous = next(
                (
                    segment["result"]
                    for segment in reversed(self.segments)
                    if isinstance(segment, Mapping) and isinstance(segment.get("result"), Mapping)
                ),
                None,
            )
            details = {
                "is_cancelled": self.should_stop,
                "progress": self.position_progress,
                "previous_result": previous,
            }
            if kind in {"duplicate_batches", "album_undo"}:
                details["operation_run_id"] = self.run_id
            if kind == "album_undo":
                details["is_cancelled"] = self.review_should_stop
                if self.record_review_boundary is not None:
                    details["before_write"] = self.before_review_write
            return details
        if kind == "decode_verify":
            from beatneat.automation.decode_verify_runs import (
                MAX_SKIPPED,
                DecodeAuditContinuation,
            )

            continuation = None
            if self.segment > 1 and self.started_at is not None:
                processed = 0
                through: str | None = None
                # 0.8.64 (review T1008j): Continue chooses again from the saved results (a file
                # left waiting or unsaved is taken again); the files a part failed on or left to a
                # newer scan or result are not taken again (the latest, when more).
                skipped: dict[str, None] = {}
                for segment in self.segments:
                    result = segment.get("result") if isinstance(segment, Mapping) else None
                    count = result.get("processed") if isinstance(result, Mapping) else None
                    if type(count) is int and count > 0:
                        processed += count
                    last = result.get("attempted_through") if isinstance(result, Mapping) else None
                    if isinstance(last, str) and last:
                        through = last
                    left = result.get("skipped") if isinstance(result, Mapping) else None
                    for key in left if isinstance(left, list) else ():
                        if isinstance(key, str):
                            skipped.pop(key, None)
                            skipped[key] = None
                continuation = DecodeAuditContinuation(
                    self.started_at,
                    processed,
                    through,
                    skipped=tuple(skipped)[-MAX_SKIPPED:],
                )
            # 0.8.64 (review T1008k): the run's position, saved with each of its saves (handed
            # back after a Pause, and to the run that continues an interrupted one): its key,
            # start, files done over all its parts, files left out and read tries.
            position = decode_position(self.checkpoint)
            if position is not None:
                continuation = DecodeAuditContinuation(
                    position.started_at or self.started_at or utc_now(),
                    position.processed,
                    None if continuation is None else continuation.attempted_through,
                    skipped=position.skipped,
                    unread=position.unread,
                    run=position.run,
                )
            run_id = self.run_id

            def keep_position(session: Any, document: Mapping[str, Any]) -> None:
                OperationRunRepository(session.connection()).update(
                    run_id, result={CHECKPOINT_KEY: dict(document)}
                )

            return {
                "is_cancelled": self.should_stop,
                "progress": self.position_progress,
                "continuation": continuation,
                "run_key": continuation.run if continuation and continuation.run else run_id,
                "position": keep_position,
            }
        if kind == "process":
            return {"is_cancelled": self.should_stop, "progress": self.process_progress}
        if kind == "research":
            return {"is_cancelled": self.should_stop, "progress": self.item_outcome}
        if kind in {"plex_sync", "dedupe"}:
            return {"is_cancelled": self.should_stop, "progress": self.position_progress}
        if kind == "progress":
            return {"progress": self.position_progress}
        if kind == "stop":
            # 0.8.22: an operation that stops between items without a progress callback
            # (plex.regroup.execute asked for this kind since 0.7.96; it got nothing until now).
            return {"is_cancelled": self.should_stop}
        if kind == "media_server_send":
            return {
                "is_cancelled": self.should_stop,
                "progress": self.position_progress,
                "continuing": self.segment > 1 or self.resumed_from is not None,
            }
        if kind == "review_approvals":
            return {
                "progress": self.playlist_progress,
                "begin_write": self.begin_playlist_write,
                "is_cancelled": self.should_stop,
            }
        if kind == "m3u":
            return {
                "progress": self.playlist_progress,
                "begin_write": self.begin_playlist_write,
                "position": self.position_progress,
                "is_cancelled": self.should_stop,
            }
        if kind == "playlist_preview":
            return {
                "progress": self.playlist_progress,
                "begin_write": self.begin_playlist_write,
                "is_cancelled": self.should_stop,
                "position": self.position_progress,
            }
        if kind == "playlist_recipe" and self.operation in {
            "plex.playlists.recipes.execute",
            "plex.playlists.recipes.undo",
        }:
            return {
                "progress": self.playlist_progress,
                "begin_write": self.begin_playlist_write,
                "is_cancelled": self.review_should_stop,
                "position": self.position_progress,
                "allow_stop": self.allow_playlist_stop,
            }
        if kind == "playlist_recipe":
            return {"progress": self.playlist_progress, "begin_write": self.begin_playlist_write}
        if kind == "items" and self.operation == "library.tags.undo":
            return {"is_cancelled": self.review_should_stop, "progress": self.position_progress}
        if kind == "items":
            # 0.7.82: a read-only pass over items (library.full_auto.plan) that stops between them.
            return {"is_cancelled": self.should_stop, "progress": self.position_progress}
        if kind == "decided_items":
            # 0.8.65 second verification: as ``items``, and the operation says how each item
            # ended (``decided``), so a Continue runs only the ones not decided yet.
            return {
                "is_cancelled": self.should_stop,
                "progress": self.position_progress,
                "decided": self.item_decided,
            }
        if kind == "checkpoint":
            # 0.8.59: as ``items``, and the operation saves its position after each finished
            # step; Continue hands the last one back (None: it starts at the beginning).
            with self.lock:
                saved = copy.deepcopy(self.checkpoint)
            return {
                "is_cancelled": self.should_stop,
                "progress": self.position_progress,
                "checkpoint": saved,
                "save_checkpoint": self.save_checkpoint,
                "restart_count": self.restart_count,
            }
        if kind == "saved_view_export":
            return {
                "is_cancelled": self.should_stop,
                "progress": self.position_progress,
                "checkpoint_id": self.arguments["_csv_checkpoint_id"],
                "target_parent": tuple(self.arguments["_csv_destination_parent"]),
            }
        if kind == "recycled_folders":
            return {
                "is_cancelled": self.should_stop,
                "progress": self.recycled_folder_progress,
                "run_root": self.arguments.get("_interrupted_stage_root"),
            }
        if kind == "tranche":
            # 0.7.82: a tranche job (library.tranche.execute) stops between items (tracks,
            # batches, records, checked files; see RUN_SPECS).
            return {
                "is_cancelled": self.review_should_stop,
                "progress": self.position_progress,
                **(
                    {"before_write": self.before_review_write}
                    if self.operation == "review.apply.bulk_execute"
                    and self.record_review_boundary is not None
                    else {}
                ),
            }
        return {}

    def _locate(self, path: object) -> int | None:
        if not isinstance(path, str | Path) or not str(path):
            return None
        text = str(path)
        found = self.index.get(text)
        return found if found is not None else self.index.get(_key(text))

    def _set_item(
        self,
        position: int | None,
        state: str,
        *,
        stage: str | None = None,
        outcome: str | None = None,
        detail: Mapping[str, Any] | None = None,
    ) -> None:
        if position is None or not 0 <= position < len(self.item_states):
            return
        item = self.item_states[position]
        item.state = state
        if stage is not None:
            item.stage = stage[:64]
        if outcome is not None:
            item.outcome = outcome[:128]
        if detail is not None:
            item.detail = {key: value for key, value in detail.items() if value is not None}
        self.dirty.add(position)

    def _touch(self, stage: str | None, message: object = None) -> None:
        self.events += 1
        self.last_event_at = utc_now()
        if stage:
            self.stage = stage[:64]
        if isinstance(message, str) and message:
            self.message = message[:500]
        self.scope.report(self.message or "")
        self.progress_dirty = True
        self.changed.notify_all()

    def file_read_progress(self, position: dict[str, int], message: str) -> None:
        """Use measured throughput for file comparisons, including inside a long file."""
        with self.lock:
            self.position = position
            self._touch(None, message)

    def position_progress(
        self, done: object, total: object, current: object = None, *, pace_done: int | None = None
    ) -> None:
        """Report the whole position and optionally count only this segment's new work for ETA."""

        with self.lock:
            if isinstance(done, int) and (total is None or isinstance(total, int)):
                self.position = {"done": done, "total": total or 0}
                self.position_pace_done = pace_done
            self._touch(None, current if isinstance(current, str) else None)

    def save_checkpoint(self, document: Mapping[str, Any]) -> None:
        """0.8.59: the operation's position after a finished step (a JSON object); the flusher
        writes it into the run's result with the progress."""

        if not isinstance(document, Mapping):
            raise ValueError("A run's checkpoint must be a JSON object.")
        copied = json.loads(json.dumps(dict(document)))
        with self.lock:
            self.checkpoint = copied
            self.checkpoint_dirty = True
            self.progress_dirty = True
            self.changed.notify_all()

    def restart_count(self) -> None:
        """0.8.59: the operation could not use its saved position and counts from the start
        again: the earlier segments' count and time no longer apply to its percentage and its
        estimate (they would hold the line where the earlier segment stopped)."""

        with self.lock:
            self.carried_done = self.carried_total = None
            self.carried_unit = None
            self.carried_seconds = None
            if self.scope.started:
                self.scope.rebase(0)
                self.scope_based = True
            self.progress_dirty = True
            self.changed.notify_all()

    def recycled_folder_progress(self, done: int, total: int, operation_id: str) -> None:
        with self.lock:
            if operation_id:
                self._set_item(self._locate(operation_id), "completed", outcome="recycled")
            self.position = {"done": done, "total": total}
            self._touch("recycling folders", None)

    def process_progress(self, update: Any) -> None:
        """``library.process``'s ``LibraryProcessingProgress``."""

        with self.lock:
            stage = str(getattr(update, "stage", "") or "") or None
            completed = getattr(update, "completed", None)
            total = getattr(update, "total", None)
            if isinstance(completed, int) and isinstance(total, int):
                self.position = {"done": completed, "total": total}
            position = self._locate(getattr(update, "path", None))
            if position is not None and self.item_states[position].state == "pending":
                self._set_item(position, "running", stage=stage)
            elif position is not None:
                self._set_item(position, self.item_states[position].state, stage=stage)
            self._touch(stage, getattr(update, "message", None))

    def item_decided(self, path: object, outcome: str) -> None:
        """One item an operation with ``decided_items`` hooks has decided (``outcome``, for
        example ``approved`` or ``left_out``): it is done, and a Continue does not run it."""

        with self.lock:
            self._set_item(self._locate(path), "completed", stage="decided", outcome=outcome)
            self._touch("decided", None)

    def item_outcome(self, _index: int, path: object, outcome: object) -> None:
        """One researched track (``library.deep_research`` / ``library.identify``)."""

        with self.lock:
            document = outcome if isinstance(outcome, Mapping) else {}
            disposition = str(document.get("disposition") or "") or None
            detail = {
                "run_id": document.get("run_id"),
                "candidate_count": document.get("candidate_count"),
                "summary": str(document.get("summary") or "")[:300] or None,
                "timed_out": document.get("timed_out") or None,
            }
            self._set_item(
                self._locate(path),
                # 0.9.10: a track whose lookups were switched off is left for the next run.
                "skipped"
                if document.get("lookups_off")
                else "failed"
                if disposition == "failed"
                else "completed",
                stage="researched",
                outcome=disposition,
                detail=detail,
            )
            self._touch("research", None)

    def full_auto_event(self, event: Mapping[str, Any]) -> None:
        """One Full Auto event: the per-track receipts come from ``track_*`` events."""

        with self.lock:
            name = str(event.get("event") or "") or None
            position = self._locate(event.get("path"))
            detail = {key: event.get(key) for key in _DETAIL_FIELDS if key in event}
            if name == "track_started":
                self._set_item(position, "running", stage="deciding")
            elif name == "track_completed":
                self._set_item(
                    position,
                    "completed",
                    stage="done",
                    outcome=str(event.get("outcome") or "completed"),
                    detail=detail,
                )
            elif name == "track_failed":
                self._set_item(position, "failed", stage="failed", outcome="failed", detail=detail)
            elif name == "track_deferred":
                outcome = str(event.get("outcome") or "deferred")
                # A track stopped before any write (recovery capacity) is run again on resume.
                state = "skipped" if outcome == "recovery_capacity_required" else "completed"
                self._set_item(position, state, stage="deferred", outcome=outcome, detail=detail)
            elif (
                name is not None
                and position is not None
                and self.item_states[position].state in {"pending", "running"}
            ):
                self._set_item(position, self.item_states[position].state, stage=name)
            completed = event.get("completed")
            total = event.get("total")
            if isinstance(completed, int) and isinstance(total, int):
                self.position = {"done": completed, "total": total}
            self._touch(name, event.get("message"))

    # ---- documents -------------------------------------------------------------------------------
    def counts(self) -> dict[str, int]:
        counts = dict.fromkeys(("pending", "running", "completed", "failed", "skipped"), 0)
        for item in self.item_states:
            counts[item.state] = counts.get(item.state, 0) + 1
        return counts

    def progress_document(self) -> dict[str, Any]:
        counts = self.counts()
        total = len(self.item_states)
        finished = counts["completed"] + counts["failed"]
        current = [
            self.items[index]
            for index, item in enumerate(self.item_states)
            if item.state == "running"
        ][:_CURRENT_LIMIT]
        elapsed = (
            None
            if self.started_monotonic is None
            else round(max(0.0, self.clock() - self.started_monotonic), 1)
        )
        # 0.8.22: the whole scope: the operation's own position when it reports one
        # (finer than items, and the only measure of a run without items), else the items.
        scope_done: int | None = None
        scope_total: int | None = None
        unit: str | None = None
        position = self.position
        if isinstance(position, dict) and int(position.get("total") or 0) > 0:
            scope_done = max(0, int(position.get("done") or 0))
            scope_total = int(position["total"])
            unit = "position"
        elif total:
            scope_done, scope_total = finished, total
            unit = "items"
        elif position and "done" in position:
            scope_done = max(0, position["done"])
            unit = "position"
        carried = self.carried_done if unit is not None and unit == self.carried_unit else None
        # Deep check-up's checkpoint owns its absolute scope, even when a new mirror listing
        # changes the count after Continue.
        deep_position = (
            unit == "position"
            and self.operation == "library.checkup.run"
            and self.arguments.get("deep") is True
        )
        if (
            not deep_position
            and carried is not None
            and scope_done is not None
            and scope_total is not None
        ):
            # 0.8.x (unreleased): consistent counts across segments. The same total: the
            # operation goes over the whole scope again (its finished items fast), so the count
            # never falls below the earlier segments'. Another total: the operation counts only
            # the work left, which follows what the earlier segments did.
            if unit == "position" and self.carried_total not in (None, scope_total):
                scope_done += carried
                scope_total += carried
            else:
                scope_done = max(scope_done, carried)
        eta_seconds: int | None = None
        live = self.status in {"running", "queued"}
        if live:
            self._track_wait()
        if self.status == "running" and scope_total is not None and scope_done is not None:
            pace_done = self.position_pace_done
            if not self.scope_based:
                # 0.8.x (unreleased): the segment's first count says what it builds on. Until
                # 0.8.26 it was decided when the clock started, before the operation had counted
                # anything (no unit yet), so a continued run started at 0 done without the
                # earlier time: its own clock against the whole run's count (14 s for 28,000
                # files). With the earlier segments' active time the estimate covers the whole
                # run; without it, what they did is this segment's baseline (its own pace).
                self.scope_based = True
                if pace_done is not None:
                    self.scope.rebase(0)
                elif carried is not None:
                    self.scope.rebase(carried, carried_seconds=self.carried_seconds)
                elif self.segment > 1:
                    # Earlier segments of before 0.8.24 recorded no count: the items they
                    # finished, or this segment's first count.
                    self.scope.rebase(finished if unit == "items" else scope_done)
                elif self.resumed_from is not None and scope_done > 0:
                    # 0.8.59: a run that continues an interrupted one starts where its
                    # checkpoint was; that work is not this run's pace.
                    self.scope.rebase(scope_done)
            elif deep_position and (
                self.scope.total != scope_total or scope_done < self.scope.floor
            ):
                self.scope.rebase(scope_done)
            if pace_done is None:
                self.scope.advance(scope_done, scope_total)
            else:
                # Cached work still counts toward the displayed position. A checkpoint can be
                # ahead of the previous run's recorded position and timing after interruption.
                self.scope.advance(pace_done, pace_done + max(0, scope_total - scope_done))
            eta = self.scope.eta_seconds()
            eta_seconds = None if eta is None else round(eta)
        running = self.status == "running"
        if (
            running
            and self.operation in {"library.changed_files.run", "library.rename.batch.execute"}
            and position
        ):
            eta_seconds = position.get("eta_seconds")
        kind = run_kind(self.operation, release_fill=self.arguments.get("_release_fill") is True)
        unit_name = kind.unit
        snapshot = self.scope.snapshot()
        blocking = phase_timing.blocking_phase_of_run(self.run_id) if running else None
        if snapshot.waiting or snapshot.silent or self.control:
            eta_seconds = None
        estimating = bool(
            running
            and not self.control
            and snapshot.estimating
            and scope_total
            and eta_seconds is None
            and (scope_done or 0) < scope_total
        )
        count_line = run_line(
            scope_done,
            scope_total,
            unit=unit_name,
            eta_seconds=eta_seconds,
            live=live,
            running=running and (estimating or eta_seconds is not None or scope_total is None),
            clock=False,
        )
        parts = [kind.name]
        if self.control and live:
            parts.append(
                "Cancelling at the next safe point"
                if self.control == "cancel"
                else "Pausing at the next safe point"
            )
        if count_line:
            parts.append(count_line)
        if live:
            detail = self.message or (current[0] if current else "")
            if self.spec.hooks == "plex_sync" and self.position:
                detail = plex_detail(detail, self.position["done"], self.position["total"])
            if self.operation == "plex.artists.audit" and detail == "track_membership_page":
                detail = "Reading the tracks for each artist"
            if blocking and blocking.get("label"):
                detail = str(blocking["label"])
            if detail:
                parts.append(detail)
            parts.append(snapshot.detail())
        elif self.status in {
            "paused",
            "interrupted",
            "cancelled",
            "failed",
            "completed",
            "refused",
        }:
            parts.append(self.status.capitalize())
            if (
                self.status != "completed"
                and scope_done is not None
                and scope_total
                and scope_done < scope_total
            ):
                parts.append(f"{scope_total - scope_done:,} {unit_name} left")
        self.local_counts = (scope_done, scope_total, eta_seconds)
        return {
            **(
                {"review_before_write": True}
                if self.record_review_boundary is not None and not self.write_started
                else {}
            ),
            "items_total": total,
            **{f"items_{name}": value for name, value in counts.items()},
            "done": scope_done,
            "total": scope_total,
            "unit": unit,
            "percent": (
                None
                if not scope_total or scope_done is None
                else 99.0
                if live and scope_done * 100 >= scope_total * 99
                else 100.0
                if scope_done >= scope_total
                else min(99.9, round(100.0 * scope_done / scope_total, 1))
            ),
            "eta_seconds": eta_seconds,
            "position": self.position,
            "stage": self.stage,
            "message": self.message,
            "current_items": current,
            "events": self.events,
            "last_event_at": self.last_event_at,
            "elapsed_seconds": elapsed,
            "quiet_seconds": snapshot.quiet if live and not snapshot.waiting else None,
            "waiting_seconds": snapshot.waited if live and snapshot.waiting else None,
            "waiting_reason": snapshot.waiting if live and snapshot.waiting else None,
            "retry_in_seconds": snapshot.retry_in if live else None,
            "stop_requested": self.control,
            "waiting_for": self.waiting_for,
            # T1013e: the writer lease the segment runs under (``automation/run_owners``).
            "writer": self.writer,
            # 0.7.94 (part A, F9): the phase the run's batch has been blocked in for a while
            # ("recovery_wait" 74 s: a recovery walk; "plex_tail": the regroup settle ...).
            "blocking_phase": blocking,
            "foreground": self.foreground or None,
            "resumed_from": self.resumed_from,
            # 0.8.61: the plain unit and the line every surface shows ("524 of 845 files done ·
            # 62% · about 8 min left"; "Estimating…" until about 3% or 20 items are done).
            "unit_name": unit_name,
            "line": " · ".join(parts),
            "estimating": estimating,
        }

    def item_rows(self, offset: int, limit: int) -> list[dict[str, Any]]:
        rows = []
        for index in range(offset, min(len(self.items), offset + limit)):
            item = self.item_states[index]
            rows.append(
                {
                    "index": index,
                    "item": self.items[index],
                    "state": item.state,
                    "stage": item.stage,
                    "outcome": item.outcome,
                    "detail": item.detail,
                    "segment": self.segment,
                    "updated_at": None,
                }
            )
        return rows


def _segment_progress(state: _RunState) -> dict[str, Any]:
    """A finishing segment's active seconds and where its count stood (0.8.x unreleased); the
    run's whole active time (the earlier segments' included) when every segment recorded it."""

    document = state.progress_document()
    active = state.scope.active_seconds() if state.scope.started else 0.0
    if not state.scope.started and state.started_monotonic is not None:
        active = max(0.0, state.clock() - state.started_monotonic)
    known = state.carried_seconds is not None or state.segment == 1
    return {
        "active_seconds": round(active, 3),
        "run_active_seconds": (
            round((state.carried_seconds or 0.0) + active, 3) if known else None
        ),
        "progress": {
            "done": document.get("done"),
            "total": document.get("total"),
            "unit": document.get("unit"),
        },
    }


def _number(value: object) -> float | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool) and value >= 0:
        return float(value)
    return None


# A first segment's derived active time is believed up to this long (a week); longer is a
# record to distrust, and the estimate measures its own pace instead.
_LEGACY_SEGMENT_MAX_SECONDS = 7 * 24 * 3600


def _legacy_first_segment_seconds(record: Mapping[str, Any]) -> float | None:
    """A first segment of before 0.8.24 recorded no active time; its own timestamps give it
    when that is safe (0.8.x unreleased). Only the first segment: every record's ``started_at``
    is the run's start (when it first ran), so a later segment's span would hold the paused
    time before it. A segment runs without a pause inside it (a pause ends it), so the first
    one's span from the run's start to its end is its active time."""

    if record.get("segment") != 1 or record.get("status") != "paused":
        return None
    try:
        started = datetime.fromisoformat(str(record.get("started_at")))
        finished = datetime.fromisoformat(str(record.get("finished_at")))
    except ValueError:
        return None
    if started.tzinfo is None or finished.tzinfo is None:
        return None
    seconds = (finished - started).total_seconds()
    return seconds if 0 < seconds < _LEGACY_SEGMENT_MAX_SECONDS else None


def _run_active_seconds(segments: Sequence[Any]) -> float | None:
    """The run's active seconds over its finished segments: the newest record that knows the
    whole run's, plus the later segments' own; a first segment of before 0.8.24 from its
    timestamps (``_legacy_first_segment_seconds``). None when a segment's time is unknown."""

    later = 0.0
    for record in reversed(segments):
        if not isinstance(record, dict):
            return None
        whole = _number(record.get("run_active_seconds"))
        if whole is not None:
            return whole + later
        own = _number(record.get("active_seconds"))
        if own is None:
            own = _legacy_first_segment_seconds(record)
        if own is None:
            return None
        later += own
        if record.get("segment") == 1:
            return later
    return None


def _carried_progress(
    segments: Sequence[Any],
) -> tuple[float | None, int | None, int | None, str | None]:
    """(the run's active seconds, done, total, unit) the finished segments recorded; the
    seconds are None when a segment of before 0.8.24 left them unknown (0.8.x unreleased: a
    first segment's from its timestamps, see ``_run_active_seconds``)."""

    if not segments or not isinstance(segments[-1], dict):
        return None, None, None, None
    last = segments[-1]
    progress = last.get("progress")
    if not isinstance(progress, dict):
        progress = {}
    done = progress.get("done")
    total = progress.get("total")
    unit = progress.get("unit")
    return (
        _run_active_seconds(segments),
        int(done) if isinstance(done, int) and not isinstance(done, bool) else None,
        int(total) if isinstance(total, int) and not isinstance(total, bool) else None,
        str(unit) if isinstance(unit, str) else None,
    )


def _remaining(spec: RunSpec, states: Sequence[str]) -> list[int]:
    """The items a resume runs again."""

    if spec.resume in {"all", "all_new_confirmation"}:
        return list(range(len(states)))
    return [
        index for index, state in enumerate(states) if state in {"pending", "running", "skipped"}
    ]


type DiscardHook = Callable[[Connection, Mapping[str, Any], object], object]


class OperationRunManager:
    """Submit, run, observe and control the operation runs of one process (see the module)."""

    def __init__(
        self,
        *,
        engine: Engine,
        activity: ActivityRegistry,
        invoke: Callable[..., dict[str, Any]],
        catalog: Callable[[], frozenset[str]],
        retention_days: Callable[[], int | None] = lambda: DEFAULT_RETENTION_DAYS,
        refresh_lanes: Callable[[], None] = lambda: None,
        interrupted_progress: Callable[[dict[str, Any]], None] = lambda _document: None,
        clock: Callable[[], float] = time.monotonic,
        flush_seconds: float = FLUSH_SECONDS,
        process_exists: Callable[[int], bool] | None = None,
        writes_accepted: Callable[[], bool] = lambda: True,
        resume_policy: Callable[[], str] = lambda: "automatic",
        outage_resume_policy: Callable[[], str] = lambda: "automatic",
        volume_probe: Callable[[Path], bool] = volume_answers,
        outage_poll_seconds: float = OUTAGE_POLL_SECONDS,
        plex_probe: Callable[[], bool] = lambda: True,
        cover_plans_held: Callable[[str], bool] = lambda _run_id: False,
        discard_hooks: Mapping[str, DiscardHook] | None = None,
        start_problem: Callable[[str, str, Mapping[str, Any]], str | None] = (
            lambda _operation, _transport, _arguments: None
        ),
        continue_problem: Callable[[str, Mapping[str, Any]], str | None] = (
            lambda _operation, _arguments: None
        ),
    ) -> None:
        self._engine = engine
        # 0.8.67: why a run of this operation, started through this transport with these
        # arguments, may not start or go on now: a connected AI app's run after the person took
        # back the permission to apply.
        self._start_problem = start_problem
        # 0.9.10: why a run of this operation can't go on now: a drive that is away, a setting
        # that changed. Asked before the run that goes on is stored, so that it stays possible.
        self._continue_problem = continue_problem
        self._activity = activity
        self._invoke = invoke
        self._catalog = catalog
        self._retention_days = retention_days
        self._refresh_lanes = refresh_lanes
        self._interrupted_progress = interrupted_progress
        self._clock = clock
        # 0.7.92: whether this server accepts writes now (its writer readiness:
        # lease held, startup recovery finished, not draining) and
        # operation_runs_resume_after_restart ("automatic" or "manual").
        self._writes_accepted = writes_accepted
        self._resume_policy = resume_policy
        self._resume_after_restart = False
        self._restart_resume_pending = False
        self._restart_resume_lock = threading.Lock()
        self._restart_resume: dict[str, Any] | None = None
        # 0.7.93: runs a storage outage paused are resumed when their
        # volumes answer again (operation_runs_resume_after_outage).
        self._outage_resume_policy = outage_resume_policy
        self._volume_probe = volume_probe
        self._plex_probe = plex_probe
        self._cover_plans_held = cover_plans_held
        self._discard_hooks = dict(discard_hooks or {})
        self._outage_poll_seconds = max(0.0, float(outage_poll_seconds))
        self._last_outage_poll = float("-inf")
        self._outage_resume_running = threading.Lock()
        self._outage_resume: dict[str, Any] | None = None
        self._flush_seconds = max(0.01, float(flush_seconds))
        if process_exists is None:
            from beatneat.db.writer_lease import _process_exists

            process_exists = _process_exists
        self._process_exists = process_exists
        self.owner = run_owners.new_owner()
        # T1013d: this process runs the runs this owner names (a run of this process's number
        # under another owner is an earlier program's).
        run_owners.register(self.owner)
        # T1013e: the holder of this process's writer lease while it holds it (the service
        # sets it), recorded with each segment; and the schedule's changes fenced to it.
        self.writer_identity: Callable[[], str | None] = _no_writer
        # T1013i: this process's lease acquisition while its writes are admitted, None while
        # they are not (not held, its writer recovering); the service sets it.
        self.writer_epoch: Callable[[], object | None] = _any_epoch
        self._fence = threading.local()
        self._lock = threading.Lock()
        self._request_lock = threading.Lock()
        self._unarrived_review_requests: set[str] = set()
        self._applying: dict[str, str] = {}
        self._wake = threading.Condition(self._lock)
        self._states: dict[str, _RunState] = {}
        # Persisted pauses leave _states. Retain only the compact local display, never
        # arguments, items or a writer permit. Authority stays in the segment claim.
        self._local_pauses: dict[str, Work] = {}
        self._flusher: threading.Thread | None = None
        self._stopping = False
        # A server executes runs on threads that outlive the call; elsewhere they run in front.
        self.background = False
        self._last_prune = float("-inf")
        self._last_control_poll = float("-inf")
        self._last_lane_refresh = float("-inf")
        # T1013e: Activity reads a finished run's user-hold note from the run itself.
        if isinstance(activity, ActivityRegistry):
            activity.finished_note = self._user_hold_note

    # ---- lifecycle -------------------------------------------------------------------------------
    def serve(self, *, resume_after_restart: bool = False) -> None:
        """A server's runs (0.7.78): background execution, the flusher, retention at once.

        ``resume_after_restart`` (0.7.92, the API server): after each startup recovery
        (``request_restart_resume``) the flusher resumes the runs a drain paused, once this
        server accepts writes (``resume_drained_runs``).
        """

        self.background = True
        self._resume_after_restart = bool(resume_after_restart)
        self._ensure_flusher()
        try:
            self.prune()
        except Exception as error:
            _report(f"retention failed: {type(error).__name__}")

    def stop(self, timeout: float = 5.0) -> None:
        with self._wake:
            self._stopping = True
            self._wake.notify_all()
        thread = self._flusher
        if thread is not None:
            thread.join(timeout=max(0.0, timeout))
        self._flush_all()
        # T1013i: a kept end (a decided interruption, a Cancel, the user's Pause) is written
        # one last time if this process holds the lease the run recorded: one attempt each.
        try:
            self._retry_kept_ends(final=True)
        except Exception as error:  # the close goes on
            _report(f"kept run ends not saved at close: {type(error).__name__}: {error}")

    def _ensure_flusher(self) -> None:
        with self._lock:
            if self._flusher is not None and self._flusher.is_alive():
                return
            self._stopping = False
            self._flusher = threading.Thread(
                target=self._flush_loop, name="mp3-cleaner-run-flusher", daemon=True
            )
            self._flusher.start()

    def _flush_loop(self) -> None:
        while True:
            with self._wake:
                if not self._stopping:
                    self._wake.wait(timeout=self._flush_seconds)
                stopping = self._stopping
            if stopping:
                return
            try:
                self._flush_all()
                self._retry_kept_ends()
                now = self._clock()
                if now - self._last_control_poll >= CONTROL_POLL_SECONDS:
                    self._last_control_poll = now
                    self._poll_controls()
                self._start_restart_resume_when_ready()
                if now - self._last_outage_poll >= self._outage_poll_seconds:
                    self._last_outage_poll = now
                    self._start_outage_resume()
                if now - self._last_lane_refresh >= 30.0:
                    self._last_lane_refresh = now
                    self._refresh_lanes()
                if self.background and now - self._last_prune >= PRUNE_SECONDS:
                    self.prune()
            except Exception as error:  # the flusher must keep running
                _report(f"background step failed: {type(error).__name__}: {error}")

    # ---- persistence -----------------------------------------------------------------------------
    def _write(
        self,
        call: Callable[[OperationRunRepository], Any],
        *,
        permit: Any = None,
        run_writer: str | None = None,
        attempts: int | None = None,
    ) -> Any:
        """One write transaction (again while SQLite is busy, up to ``attempts`` times when
        given; T1013i: the close's last write of a kept end tries once). In the schedule's fence
        (:meth:`fenced`) it first checks that this process holds the writer lease; with a run's
        ``permit`` (T1013f, :meth:`_RunState.write_under`) that the permit still holds; without
        one, with the lease the run recorded (``run_writer``, T1013g) that the lease row still
        names it. Any refusal raises :class:`NotWriterError` and nothing is written."""

        fenced = bool(getattr(self._fence, "active", 0))

        def transaction() -> Any:
            with self._engine.begin() as connection:
                repository = OperationRunRepository(connection)
                if fenced and not self._holds_writer(repository):
                    raise NotWriterError(NOT_WRITER)
                if permit is not None:
                    if not permit.holds_lease_in(connection):
                        raise NotWriterError(RUN_NOT_WRITER)
                elif run_writer is not None and not self._lease_names(repository, run_writer):
                    raise NotWriterError(RUN_NOT_WRITER)
                return call(repository)

        # 0.9.13: while a moved music folder is taken over (one long change), the state of a run
        # waits for its end. Everything else is refused at once.
        with patient_writes(self._engine):
            if attempts is not None:
                return retry_when_busy(transaction, attempts=attempts)
            return retry_when_busy(transaction)

    def _run_write(self, state: Any, call: Callable[[OperationRunRepository], Any]) -> Any:
        """A run's own write (its start, progress and end): under its segment's writer permit
        once its operation took one (T1013f); before that, for a lease-bound run
        (``RunSpec.lease_bound``: a measurement), under the lease it recorded (``state.writer``,
        T1013g: the lease row must still name that holder). A run recorded without a lease (a
        one-shot command) writes as before."""

        bound = state.spec.lease_bound or state.transport == "desktop_review"
        return self._write(call, permit=state.permit, run_writer=state.writer if bound else None)

    @staticmethod
    def _lease_names(repository: OperationRunRepository, writer: str) -> bool:
        """T1013g: inside a write transaction, whether the lease row names ``writer`` (a lease
        holder, its token new with every lease), read after taking the write lock."""

        try:
            return repository.lease_holder_locked() == writer
        except WriterLeaseUnavailableError:
            return False

    @contextmanager
    def fenced(self, permit: Any = None) -> Iterator[None]:
        """T1013e: the schedule's changes made in this thread (its Pause, its Continue, a run it
        marks interrupted, its state file: :meth:`while_writer`) apply only while this process
        holds the writer lease, checked in each change's own transaction
        (:meth:`_holds_writer`); else :class:`NotWriterError` and nothing changes. T1013f:
        ``permit`` is the writer permit the look was admitted under (``automation/
        writer_permit``); a fence inside another keeps the outer one's. The run a Continue
        executes here is not fenced."""

        outer = getattr(self._fence, "permit", None)
        self._fence.active = getattr(self._fence, "active", 0) + 1
        self._fence.permit = outer if permit is None else permit
        try:
            yield
        finally:
            self._fence.active -= 1
            self._fence.permit = outer

    def while_writer[T](self, call: Callable[[], T]) -> T:
        """T1013f: ``call`` (a write outside the database: the overnight schedule's state file)
        made inside a fenced transaction, so it happens only while this process holds the writer
        lease; else :class:`NotWriterError` and ``call`` is not made. Under a writer lease the
        fence's check is a write, so the transaction holds SQLite's write lock while ``call``
        runs and no other process can take the lease over meanwhile. A process without a writer
        lease (a one-shot command: the fence's permit has no holder) takes no lock: it has no
        lease to fence (T1013g)."""

        with self.fenced():
            return cast("T", self._write(lambda _repository: call()))

    def _holds_writer(self, repository: OperationRunRepository) -> bool:
        """T1013e: inside a write transaction, whether this process holds the writer lease. Its
        first statement takes SQLite's write lock (``WriterPermit``'s fence), so no other
        process takes the lease over before the transaction ends. T1013f: the lease is known by
        its identity: the fence's permit (its holder and the ``acquired_at`` of its claim,
        ``WriterPermit.holds_lease_in``), else this process's lease holder (its token is new
        with every lease), never by host and process number. No lease row: no writer lease is
        in use, as a one-shot command writes. A busy database raises, for ``retry_when_busy``
        to wait out; a process whose lease is gone is refused by its own guard."""

        permit = getattr(self._fence, "permit", None)
        if permit is not None:
            return bool(permit.holds_lease_in(repository.connection))
        try:
            holder = repository.lease_holder_locked()
        except WriterLeaseUnavailableError:
            return False
        return holder is None or holder == self._current_writer()

    def _current_writer(self) -> str | None:
        try:
            writer = self.writer_identity()
        except Exception:
            return None
        return None if writer is None else str(writer)

    def _read(self, call: Callable[[OperationRunRepository], Any]) -> Any:
        with self._engine.connect() as connection:
            try:
                return call(OperationRunRepository(connection))
            finally:
                connection.rollback()

    def _snapshot_for_write(self, state: _RunState) -> tuple[dict[str, Any], list[ItemUpdate]]:
        with state.lock:
            progress = state.progress_document()
            updates = [
                ItemUpdate(
                    index=index,
                    state=state.item_states[index].state,
                    stage=state.item_states[index].stage,
                    outcome=state.item_states[index].outcome,
                    detail=state.item_states[index].detail,
                )
                for index in sorted(state.dirty)
            ]
            state.dirty.clear()
            state.progress_dirty = False
        return progress, updates

    @staticmethod
    def _checkpoint_for_write(state: _RunState) -> dict[str, Any] | None:
        """0.8.59: the position saved since the last write (None: nothing new to write)."""

        with state.lock:
            if not state.checkpoint_dirty or state.checkpoint is None:
                return None
            state.checkpoint_dirty = False
            return state.checkpoint

    def _record_review_boundary(self, state: _RunState) -> None:
        # Under the same write lock as periodic progress. A delayed flush can never
        # reassert that a write has not started after we have let it proceed.
        try:
            self._flush(state, required=True)
        except NotWriterError as error:
            raise WriterPermitRefused("The Review writer changed. Open a fresh preview.") from error

    def _flush(self, state: _RunState, *, required: bool = False) -> None:
        with state.write_lock:
            with state.lock:
                if not state.dirty and not state.progress_dirty:
                    return
                if state.status in TERMINAL_STATUSES or state.status == "paused":
                    return  # its end was written by _finish
            progress, updates = self._snapshot_for_write(state)
            checkpoint = self._checkpoint_for_write(state)
            with state.lock:
                segment = state.segment
                start = (
                    {"status": "running", "started_at": state.started_at}
                    if state.transport == "desktop_review" and state.status == "running"
                    else {}
                )

            def write(repository: OperationRunRepository) -> None:
                if checkpoint is None:
                    repository.update(state.run_id, progress=progress, **start)
                else:
                    # While it runs, the result holds only the saved position: a run whose
                    # process ends is left interrupted with it, for Continue.
                    repository.update(
                        state.run_id,
                        progress=progress,
                        result={CHECKPOINT_KEY: checkpoint},
                        **start,
                    )
                repository.update_items(state.run_id, updates, segment=segment)

            try:
                # T1013f: under the segment's writer permit, if its operation took one (T1013g:
                # before that, under the lease the run recorded).
                self._run_write(state, write)
            except Exception as error:
                with state.lock:
                    state.dirty.update(update.index for update in updates)
                    state.progress_dirty = True
                    if checkpoint is not None:
                        state.checkpoint_dirty = True
                if required:
                    raise
                _report(f"progress of run {state.run_id} not saved yet: {type(error).__name__}")

    def _flush_all(self) -> None:
        if long_write_refusal(self._engine) is not None:
            return  # 0.9.13: who asks for the progress gets it from memory meanwhile.
        with self._lock:
            states = list(self._states.values())
        for state in states:
            self._flush(state)

    def _poll_controls(self) -> None:
        """Apply a cancel or pause another process stored for a run this process executes.

        0.8.61: a run this process already pauses is still read, so a Cancel another client
        stored meanwhile replaces the Pause (Cancel wins; its end checks again, ``claim_pause``).
        """

        with self._lock:
            live = [
                state
                for state in self._states.values()
                if state.status in ACTIVE_STATUSES
                and state.control != "cancel"
                and state.ending is None
            ]
        if not live:
            return
        for state in live:
            row = self._row(state.run_id)
            if row is None or row.segment != state.segment:
                continue
            if row.control in {"cancel", "pause", "drain"}:
                with state.lock:
                    if state.ending is not None or state.control == "cancel":
                        continue
                    stored = pause_origin_of(row.control, row.pause_origin)
                    # 0.8.64 review: a stored Pause also replaces a weaker one held here (the
                    # user's over the schedule's, either over a writer's way out).
                    if row.control == "cancel" or _stronger(
                        stored, pause_origin_of(state.control, state.pause_origin)
                    ):
                        state.control = row.control
                        state.pause_origin = row.pause_origin if row.control == "pause" else None
                        state.progress_dirty = True
                        state.changed.notify_all()

    def prune(self, *, now: datetime | None = None) -> int:
        """Delete finished runs older than ``operation_run_retention_days``."""

        self._last_prune = self._clock()
        days = self._retention_days()
        if days is None:
            return 0
        cutoff = ((now or datetime.now(UTC)) - timedelta(days=int(days))).isoformat()
        removed = 0
        for _round in range(20):
            batch = int(
                self._write(lambda repository: repository.prune_finished(finished_before=cutoff))
            )
            removed += batch
            if batch < 500:
                break
        return removed

    def recover_interrupted(self) -> list[str]:
        """End abandoned runs at startup, honouring stored Cancels in the same transaction."""

        def recover(repository: OperationRunRepository) -> list[str]:
            cancelled = repository.claim_abandoned_cancellations(keep_owner=self.owner)
            for run_id, operation in cancelled.items():
                if (discard := self._discard_hooks.get(operation)) is not None:
                    # Keep the receipt and Undo for any entries sent before the crash.
                    row = repository.get(run_id)
                    if row is None:
                        raise LookupError(f"Unknown operation run: {run_id}")
                    receipt = discard(
                        repository.connection, row.arguments, public_result(operation, row.result)
                    )
                    repository.update(run_id, result=receipt)
            interrupted = repository.mark_interrupted(keep_owner=self.owner)
            for run_id, operation in cancelled.items():
                if operation == "library.changed_files.run":
                    discard_comparison_progress(repository.connection, run_id)
            return interrupted

        return list(self._write(recover))

    # ---- resume after a restart (0.7.92) ---------------------------------------------------------
    def request_restart_resume(self) -> None:
        """Startup recovery ran (the writer lease was taken): resume drained runs when ready.

        Nothing happens here: the flusher of a server started with ``resume_after_restart``
        runs :meth:`resume_drained_runs` once this server accepts writes.
        """

        self._restart_resume_pending = True

    def _start_restart_resume_when_ready(self) -> None:
        if not (self.background and self._resume_after_restart and self._restart_resume_pending):
            return
        try:
            ready = bool(self._writes_accepted())
        except Exception:
            ready = False
        if not ready:
            return  # read-only, recovering or draining: the next tick looks again
        self._restart_resume_pending = False
        threading.Thread(
            target=self._resume_drained_runs_safely,
            name="mp3-cleaner-run-restart-resume",
            daemon=True,
        ).start()

    def _resume_drained_runs_safely(self) -> None:
        try:
            self.resume_drained_runs()
        except Exception as error:  # a failed pass leaves the runs paused for the operator
            _report(f"resuming the runs a drain paused failed: {type(error).__name__}: {error}")

    def resume_drained_runs(self) -> dict[str, Any]:
        """Resume the runs a previous process's drain paused (0.7.92; see the module).

        A run is resumed when it is ``paused`` with ``stop_reason`` ``drain``, another process
        paused it, its operation resumes without a new preview (``RunSpec.resume`` ``remaining``
        or ``all``), ``operation_runs_resume_after_restart`` is ``automatic`` and no schedule
        continues it (0.8.64: :data:`SCHEDULED_BY`, ``scheduled``); the others stay paused and
        are listed with the reason. Each resume is ``operations.runs.resume`` without
        arguments (the same arguments, so the same lane scope; admitted like a submit). Returns
        and keeps the pass's document (``system.activity``'s ``runs.restart_resume``).
        """

        with self._restart_resume_lock:
            policy = str(self._resume_policy() or "manual")
            rows: list[RunRow] = []
            offset = 0
            while True:

                def paused_page(
                    repository: OperationRunRepository, start: int = offset
                ) -> tuple[list[RunRow], int]:
                    return repository.list_runs(statuses=["paused"], limit=500, offset=start)

                page, total = self._read(paused_page)
                rows.extend(page)
                offset += len(page)
                if not page or offset >= total:
                    break
            drained = sorted(
                (row for row in rows if row.stop_reason == "drain" and row.owner != self.owner),
                key=lambda row: (row.submitted_at, row.run_id),
            )
            resumed: list[dict[str, Any]] = []
            left: list[dict[str, Any]] = []
            for row in drained:
                entry: dict[str, Any] = {"run_id": row.run_id, "operation": row.operation}
                spec = spec_of(row.operation)
                # A restart may count earlier failures in the journal. Opening their
                # files again needs the person's explicit Continue even after a drain.
                if (
                    policy != "automatic"
                    or row.operation == "library.changed_files.run"
                    or (
                        row.operation == "history.recovery_attention"
                        and row.arguments.get("earlier_failures") is True
                    )
                ):
                    left.append({**entry, "reason": "manual"})
                    continue
                schedule = row.arguments.get(SCHEDULED_BY)
                if isinstance(schedule, str) and schedule:
                    # 0.8.64: its schedule continues it in its own window, never this pass.
                    left.append({**entry, "reason": "scheduled", "schedule": schedule})
                    continue
                if spec.resume not in {"remaining", "all"}:
                    left.append({**entry, "reason": "needs_confirmation", "preview": spec.preview})
                    continue
                if not self._writes_accepted():
                    left.append({**entry, "reason": "writes_not_accepted"})
                    continue
                try:
                    document = self.resume(row.run_id, automatic=True)
                except Exception as error:  # one refused run never keeps the others paused
                    left.append(
                        {
                            **entry,
                            "reason": "refused",
                            "message": f"{type(error).__name__}: {error}"[:500],
                        }
                    )
                    continue
                resumed.append({**entry, "status": document.get("status")})
            report = {
                "at": utc_now(),
                "policy": policy,
                "resumed": resumed,
                "left_paused": left,
            }
            self._restart_resume = report
        if resumed:
            _report(
                f"resumed {len(resumed)} run(s) a drain paused before the restart: "
                + ", ".join(f"{item['run_id']} ({item['operation']})" for item in resumed)
            )
        if left:
            _report(
                f"left {len(left)} run(s) paused after handing over writing. Use Continue: "
                + ", ".join(f"{item['run_id']} ({item['reason']})" for item in left)
            )
        return report

    # ---- resume after a storage outage (0.7.93) --------------------------------------------------
    def _start_outage_resume(self) -> None:
        """Look at the runs an outage paused on a thread of its own (a probe of an unreachable
        volume can take seconds); never two passes at once."""

        if not self.background:
            return
        if not self._outage_resume_running.acquire(blocking=False):
            return

        def run() -> None:
            try:
                self.resume_unreachable_runs()
            except Exception as error:  # a failed pass leaves the runs paused for the next one
                _report(f"resuming the runs an outage paused failed: {type(error).__name__}")
            finally:
                self._outage_resume_running.release()

        threading.Thread(target=run, name="mp3-cleaner-run-outage-resume", daemon=True).start()

    def resume_unreachable_runs(self) -> dict[str, Any]:
        """Resume the runs a storage outage paused whose volumes answer again (0.7.93).

        A run is resumed when it is ``paused`` with ``stop_reason`` ``source_unreachable``, every
        volume root its result names answers (``volume_probe``), this server accepts writes and
        ``operation_runs_resume_after_outage`` is ``automatic``; each resume is
        ``operations.runs.resume`` without arguments, once (``claim_paused``). Returns and keeps
        the pass's document (``system.activity``'s ``runs.outage_resume``)."""

        policy = str(self._outage_resume_policy() or "manual")
        rows: list[RunRow] = []
        offset = 0
        while True:

            def paused_page(
                repository: OperationRunRepository, start: int = offset
            ) -> tuple[list[RunRow], int]:
                return repository.list_runs(statuses=["paused"], limit=500, offset=start)

            page, total = self._read(paused_page)
            rows.extend(page)
            offset += len(page)
            if not page or offset >= total:
                break
        waiting = sorted(
            (row for row in rows if row.stop_reason in {SOURCE_UNREACHABLE, PLEX_UNREACHABLE}),
            key=lambda row: (row.submitted_at, row.run_id),
        )
        resumed: list[dict[str, Any]] = []
        left: list[dict[str, Any]] = []
        answered: dict[str, bool] = {}
        plex_answers: bool | None = None
        for row in waiting:
            entry: dict[str, Any] = {"run_id": row.run_id, "operation": row.operation}
            if row.stop_reason == PLEX_UNREACHABLE:
                # 0.7.94 (part A, F8): a run Plex's outage paused waits for Plex only.
                if policy != "automatic":
                    left.append({**entry, "reason": "manual", "plex": True})
                    continue
                if plex_answers is None:
                    plex_answers = bool(self._plex_probe())
                if not plex_answers:
                    left.append({**entry, "reason": "plex_unreachable", "plex": True})
                    continue
                if not self._writes_accepted():
                    left.append({**entry, "reason": "writes_not_accepted", "plex": True})
                    continue
                try:
                    document = self.resume(row.run_id, after_outage=True)
                except Exception as error:  # one refused run never keeps the others paused
                    left.append(
                        {
                            **entry,
                            "reason": "refused",
                            "message": f"{type(error).__name__}: {error}"[:500],
                        }
                    )
                    continue
                resumed.append({**entry, "status": document.get("status"), "plex": True})
                continue
            roots = unreachable_roots(row.result)
            if policy != "automatic":
                left.append({**entry, "reason": "manual", "roots": roots})
                continue
            if spec_of(row.operation).resume not in {"remaining", "all"}:
                left.append({**entry, "reason": "needs_confirmation", "roots": roots})
                continue
            silent = []
            for root in roots:
                if root not in answered:
                    answered[root] = bool(self._volume_probe(Path(root)))
                if not answered[root]:
                    silent.append(root)
            if silent:
                left.append({**entry, "reason": "unreachable", "roots": silent})
                continue
            if not self._writes_accepted():
                left.append({**entry, "reason": "writes_not_accepted", "roots": roots})
                continue
            try:
                document = self.resume(row.run_id, after_outage=True)
            except Exception as error:  # one refused run never keeps the others paused
                left.append(
                    {
                        **entry,
                        "reason": "refused",
                        "message": f"{type(error).__name__}: {error}"[:500],
                    }
                )
                continue
            resumed.append({**entry, "status": document.get("status"), "roots": roots})
        report = {"at": utc_now(), "policy": policy, "resumed": resumed, "waiting": left}
        self._outage_resume = report
        if resumed:
            _report(
                f"resumed {len(resumed)} run(s) a storage outage paused: "
                + ", ".join(f"{item['run_id']} ({item['operation']})" for item in resumed)
            )
        return report

    @staticmethod
    def _display_work(state: _RunState, *, paused: bool = False) -> Work:
        kind = run_kind(state.operation, release_fill=state.arguments.get("_release_fill") is True)
        between = state.spec.stop == "between_items"
        control = None
        if (
            state.operation in RUN_KINDS
            and len(state.run_id) == 32
            and all(c in "0123456789abcdef" for c in state.run_id)
            and (
                paused
                or (
                    state.status == "running"
                    and state.control is None
                    and state.ending is None
                    and (
                        between
                        or state.playlist_parts
                        or (state.spec.stop == "before_write" and not state.write_started)
                    )
                )
            )
        ):
            control = Job(
                state.run_id,
                state.segment,
                paused,
                between and not paused,
                paused
                and state.transport != BROWSER_APPLY
                and state.spec.resume in {"all", "remaining"},
                kind.unit,
                kind.writes,
            )
        done, total, eta = state.local_counts
        return Work(
            job=kind.name,
            done=done,
            total=total,
            eta_seconds=None if paused else eta,
            control=control,
        )

    def local_progress(self) -> Work:
        """Counters, current job and two waiting names, with no database or track scan."""
        with self._lock:
            counts = {"queued": 0, "running": 0, "paused": len(self._local_pauses)}
            first = None
            upcoming: list[Waiting] = []
            for state in self._states.values():
                status = state.status
                if status in counts:
                    counts[status] += 1
                    if status == "running" and first is None:
                        first = state
                    elif status == "queued" and len(upcoming) < 2:
                        kind = run_kind(
                            state.operation,
                            release_fill=state.arguments.get("_release_fill") is True,
                        )
                        total = state.local_counts[1]
                        if total is None and state.spec.items is not None:
                            total = len(state.items) or None
                        upcoming.append(Waiting(kind.name, total, kind.unit))
            if first is not None:
                work = self._display_work(first)
            elif counts["paused"] == 1 and self._local_pauses:
                work = next(iter(self._local_pauses.values()))
            else:
                work = Work()
            return replace(
                work,
                running=counts["running"],
                waiting=counts["queued"],
                paused=counts["paused"],
                upcoming=tuple(upcoming),
            )

    def activity_document(self) -> dict[str, Any]:
        """``system.activity``'s ``runs``: this process's runs, from memory only."""

        with self._lock:
            states = list(self._states.values())
        counts = {"queued": 0, "running": 0, "paused": 0}
        runs = []
        for state in states:
            status = state.status
            if status not in counts:
                continue
            counts[status] += 1
            finished = sum(item.state in {"completed", "failed"} for item in state.item_states)
            runs.append(
                {
                    "run_id": state.run_id,
                    "operation": state.operation,
                    "status": status,
                    "lane": state.lane,
                    "items_total": len(state.item_states),
                    "items_finished": finished,
                    "stage": state.stage,
                    "stop_requested": state.control,
                }
            )
        return {
            "background": self.background,
            **counts,
            "runs": runs[:20],
            # 0.7.92: the last resume after a restart (resume_drained_runs), or None.
            "restart_resume": self._restart_resume,
            # 0.7.93: the last look at the runs a storage outage paused, or None.
            "outage_resume": self._outage_resume,
        }

    # ---- submit ----------------------------------------------------------------------------------
    @staticmethod
    def _check_request_id(request_id: str) -> None:
        if len(request_id) != 32 or any(
            character not in "0123456789abcdef" for character in request_id
        ):
            raise ValueError("A desktop request ID must be 32 lowercase hexadecimal characters.")

    def submit_identified(
        self,
        operation: str,
        arguments: Mapping[str, Any] | None,
        *,
        transport: str,
        request_id: str,
        writer_permit: Any = None,
    ) -> dict[str, Any]:
        """Admit the desktop's run identity once, before invoking its operation."""
        self._check_request_id(request_id)
        with self._request_lock:
            if request_id in self._unarrived_review_requests:
                raise ValueError("The Review request never arrived. Open a fresh preview.")
            existing = self._row(request_id)
            if existing is not None:
                if (
                    existing.operation != operation
                    or existing.arguments != dict(arguments or {})
                    or existing.transport != transport
                ):
                    raise ValueError("This desktop request ID belongs to a different request.")
                return self.document(request_id, items_limit=0)
            return self.submit(
                operation,
                arguments,
                transport=transport,
                desktop_request_id=request_id,
                desktop_writer_permit=writer_permit,
            )

    def desktop_request(self, request_id: str) -> dict[str, Any]:
        self._check_request_id(request_id)
        with self._request_lock:
            row = self._row(request_id)
            if row is None or row.transport != "desktop_review":
                # Close admission for this ID before answering. A delayed POST can arrive
                # after the GET on a separate connection, even when the first socket closed.
                self._unarrived_review_requests.add(request_id)
                return {"request_state": "never_arrived"}
            return {"request_state": "started", **self.document(request_id, items_limit=0)}

    def submit(
        self,
        operation: str,
        arguments: Mapping[str, Any] | None,
        *,
        transport: str,
        resumed_from: str | None = None,
        continued_by_person: bool = False,
        checkpoint: Mapping[str, Any] | None = None,
        browser_apply: BrowserApplyAdmission | None = None,
        desktop_request_id: str | None = None,
        desktop_writer_permit: Any = None,
    ) -> dict[str, Any]:
        """Start (or queue) one run and return its document (see the module).

        ``checkpoint`` (0.8.59): the position an interrupted run ``resumed_from`` saved, handed
        to an operation with checkpoint hooks so it goes on from there. 0.8.61: a run that
        continues ``resumed_from`` is stored only while no other run continues (or cancelled)
        it, in the same statement; else :class:`_AlreadyContinued` names the one that did.
        Browser Apply must have live admission callbacks and a free lane. It never enters the
        retry queue.
        """

        if (transport == BROWSER_APPLY) != (browser_apply is not None) or (
            browser_apply is not None and operation not in BROWSER_APPLY_OPERATIONS
        ):
            raise ValueError("Browser Apply requires its own write admission.")
        if not isinstance(operation, str) or operation not in self._catalog():
            raise ValueError(f"Operation is not available through this build: {operation}")
        if operation in NOT_RUNNABLE:
            raise ValueError("This action is not run as an operation run. Call it directly.")
        if arguments is not None and not isinstance(arguments, Mapping):
            raise ValueError("arguments must be a JSON object.")
        values = dict(arguments or {})
        problem = _submit_problem(operation, values)
        if problem is not None:
            # 0.7.85: refused before a run exists, as a direct call would be at once.
            raise ValueError(problem)
        spec = spec_of(operation)
        items = _items_of(spec, values)
        run_id = desktop_request_id if desktop_request_id is not None else uuid.uuid4().hex
        effect = self._activity.effect_of(operation)
        policy = self._activity.lanes
        lane = lane_of(operation, effect) if policy is not None else None
        if policy is not None and lane is not None:
            policy.refresh()
        activity_id: str | None = None
        waiting: dict[str, Any] | None = None

        authorize = None if browser_apply is None else partial(browser_apply.consume, run_id)
        if desktop_request_id is not None:
            gate = self._activity.write_gate
            if gate is not None:
                gate(operation)
        else:
            try:
                activity_id = self._activity.begin(
                    operation,
                    transport=transport,
                    arguments=values,
                    run_id=run_id,
                    authorize=authorize,
                    exact_scope=None if browser_apply is None else browser_apply.scope,
                )
            except LaneUnavailableError as error:
                if browser_apply is not None:
                    raise
                waiting = error.document()
        state = _RunState(
            run_id=run_id,
            operation=operation,
            spec=spec,
            lane=lane,
            transport=transport,
            arguments=values,
            items=items,
            segment=1,
            submitted_at=utc_now(),
            status="running" if activity_id is not None else "queued",
            waiting_for=waiting,
            activity_id=activity_id,
            foreground=not self.background,
            resumed_from=resumed_from,
            continued_by_person=continued_by_person,
            clock=self._clock,
            checkpoint=(
                copy.deepcopy(dict(checkpoint))
                if checkpoint is not None and spec.hooks in _POSITION_HOOKS
                else None
            ),
            writer=(
                self._current_writer()
                if desktop_writer_permit is None
                else desktop_writer_permit.holder
            ),
            permit=desktop_writer_permit,
            # A tool's own journal says what it wrote; its run makes no claim about that.
            record_review_boundary=(
                self._record_review_boundary
                if desktop_request_id is not None
                and transport == "desktop_review"
                and operation not in DESKTOP_TOOL_REQUESTS
                else None
            ),
        )
        if activity_id is not None:
            state.started_at = state.submitted_at
            state.started_monotonic = self._clock()
        try:
            progress = state.progress_document()
            kept = state.checkpoint

            def insert(repository: OperationRunRepository) -> None:
                if not repository.insert(
                    run_id=run_id,
                    operation=operation,
                    lane=lane,
                    status=state.status,
                    transport=transport,
                    arguments=values,
                    items=items,
                    owner=self.owner,
                    owner_process_id=os.getpid(),
                    progress=progress,
                    now=state.submitted_at,
                    continues=resumed_from,
                ):
                    # The parent could have disappeared before the claim. Only report a
                    # competing Continue or Cancel for the exact run of this operation.
                    previous = repository.get(str(resumed_from))
                    if previous is None or previous.operation != operation:
                        raise ValueError(
                            f"Operation run {resumed_from} changed while it was being continued. "
                            "Try again."
                        )
                    raise _AlreadyContinued(repository.continuation_of(previous))
                if browser_apply is not None:
                    consents = repository.browser_apply_consents
                    consents.record(run_id, browser_apply.consent)
                    if browser_apply.continuation_of is not None:
                        consents.consume_for_continue(browser_apply.continuation_of, run_id)
                if kept is not None:
                    # The position it continues from, kept until it saves its own.
                    repository.update(run_id, now=state.submitted_at, result={CHECKPOINT_KEY: kept})

            self._write(insert, permit=desktop_writer_permit)
        except _AlreadyContinued as claimed:
            if activity_id is not None:
                self._activity.end(activity_id, outcome="cancelled")
            if browser_apply is not None:
                # 0.8.62: a browser Apply's Continue answers in plain words when a Cancel (or
                # another Continue) claimed the interrupted Apply first.
                cancelled = claimed.successor is not None and claimed.successor[1]
                raise ValueError(
                    CONTINUE_AFTER_CANCEL if cancelled else BROWSER_APPLY_ALREADY_CONTINUED
                ) from None
            raise
        except BaseException:
            if activity_id is not None:
                self._activity.end(activity_id, outcome="failed")
            raise
        with self._lock:
            self._states[run_id] = state
        self._ensure_flusher()
        if self.background:
            thread = threading.Thread(
                target=self._execute,
                args=(state, browser_apply),
                name=f"mp3-cleaner-run-{run_id[:8]}",
                daemon=True,
            )
            thread.start()
            return self.document(run_id)
        self._execute(state, browser_apply)
        return self.document(run_id, items_limit=DEFAULT_ITEMS_PAGE)

    def browser_apply_consent(self, run_id: str) -> BrowserApplyConsent | None:
        """Read a browser admission separately from its Activity evidence.

        0.8.62: an interrupted Apply the shared Cancel ended (a cancelled record claims it,
        :meth:`_cancel_interrupted`) reads as ``cancelled``, so it is no longer resumable."""

        def read(repository: OperationRunRepository) -> BrowserApplyConsent | None:
            consent: BrowserApplyConsent | None = repository.browser_apply_consents.get(run_id)
            if consent is None or consent.run_status != "interrupted" or consent.continued_by:
                return consent
            row = repository.get(run_id)
            claimed = None if row is None else repository.continuation_of(row)
            if claimed is None:
                return consent
            successor, cancelled = claimed
            return replace(consent, continued_by=successor, cancelled=cancelled)

        return self._read(read)  # type: ignore[no-any-return]

    # ---- execution -------------------------------------------------------------------------------
    def _claim_review_apply(self, state: _RunState) -> bool:
        """Reserve only this Apply until its end is recorded. Other writes can run beside it."""

        with self._lock:
            if any(
                self._applying.get(key, state.run_id) != state.run_id
                for key in state.review_confirmations
            ):
                return False
            for key in state.review_confirmations:
                self._applying[key] = state.run_id
            return True

    def _review_already_applied(self, state: _RunState, *, recent: bool) -> bool:
        def matches(previous: str) -> bool:
            keys = state.review_confirmations
            return len(previous) == 64 and (
                previous in keys or backup_confirmation(previous, False) == keys[0]
            )

        return bool(
            self._read(
                lambda repository: repository.completed_review_apply(
                    state.operation, matches, recent=recent
                )
            )
        )

    def _admit(self, state: _RunState) -> bool:
        """Wait until the run's lane takes it; ``False`` when it was stopped meanwhile."""

        while state.activity_id is None:
            with state.lock:
                control = state.control
                if control is not None:
                    state.ending = "cancelled" if control == "cancel" else "paused"
            if control is not None:
                self._finish_stopped(state, control, result=None)
                return False
            if state.review_confirmations and not self._claim_review_apply(state):
                with state.lock:
                    state.waited_for_apply = True
                    state.waiting_for = {
                        "error": "lane_conflict",
                        "message": "Waiting for the other window's Apply to finish.",
                    }
                    state.progress_dirty = True
                self._activity.wait_for_change(QUEUE_WAIT_SECONDS)
                continue
            policy = self._activity.lanes
            if policy is not None:
                policy.refresh()  # research_lane_concurrent, at most every 30 s
            try:
                activity_id = self._activity.begin(
                    state.operation,
                    transport=state.transport,
                    arguments=state.arguments,
                    run_id=state.run_id,
                )
            except LaneUnavailableError as error:
                with state.lock:
                    state.waiting_for = error.document()
                    state.progress_dirty = True
                self._activity.wait_for_change(QUEUE_WAIT_SECONDS)
                continue
            except WriterDrainingError:
                with state.lock:
                    state.ending = "cancelled" if state.control == "cancel" else "paused"
                    control = "cancel" if state.control == "cancel" else "drain"
                self._finish_stopped(state, control, result=None)
                return False
            except WriterLeaseUnavailableError as error:
                # Read-only or recovering: wait for the server to accept writes again.
                with state.lock:
                    state.waiting_for = {
                        "error": str(getattr(error, "code", "writer_lease_unavailable")),
                        "message": str(error),
                    }
                    state.progress_dirty = True
                time.sleep(QUEUE_WAIT_SECONDS)
                continue
            with state.lock:
                state.activity_id = activity_id
                state.status = "running"
                state.waiting_for = None
                state.scope.wait(None)
                state.started_at = state.started_at or utc_now()
                state.started_monotonic = self._clock()
                state.progress_dirty = True
            # Identified Review records its start with progress or when it reaches
            # the first write, whichever comes first.
            if state.transport != "desktop_review":
                self._mark_running(state)
        return True

    def _mark_running(self, state: _RunState) -> None:
        run_id, started_at = state.run_id, state.started_at

        def write(repository: OperationRunRepository) -> None:
            repository.update(run_id, status="running", started_at=started_at)

        # T1013g: under the lease the run recorded (its permit is taken later, by its operation).
        self._run_write(state, write)

    def _execute(
        self, state: _RunState, browser_apply: BrowserApplyAdmission | None = None
    ) -> None:
        # T1013e: a run continued in front executes outside the schedule's fence.
        fenced = getattr(self._fence, "active", 0)
        permit = getattr(self._fence, "permit", None)
        self._fence.active, self._fence.permit = 0, None
        try:
            self._execute_run(state, browser_apply)
        finally:
            self._fence.active, self._fence.permit = fenced, permit
            if state.review_confirmations:
                with self._lock:
                    for key in state.review_confirmations:
                        if self._applying.get(key) == state.run_id:
                            del self._applying[key]
                self._activity.notify_change()

    def _refuse_start(self, operation: str, transport: str, arguments: Mapping[str, Any]) -> None:
        if problem := self._start_problem(operation, transport, arguments):
            raise ValueError(problem)

    def _execute_run(
        self, state: _RunState, browser_apply: BrowserApplyAdmission | None = None
    ) -> None:
        try:
            if not self._admit(state):
                return
            dispatched = False
            try:
                if not state.continued_by_person:
                    # It may have waited for its turn since the app submitted it or the server
                    # continued it. A run the person continued in BeatNeat goes on.
                    self._refuse_start(state.operation, state.transport, state.arguments)
                state.require_desktop_writer()
                # A long-running competitor could have been submitted before many other
                # successful writes. The ordinary path only needs the recent receipt check.
                if state.review_confirmations and self._review_already_applied(
                    state, recent=not state.waited_for_apply
                ):
                    raise ValueError(_CONFIRMATION_USED)
                if browser_apply is not None:
                    browser_apply.before_dispatch(state.run_id)
                    self._write(
                        lambda repository: repository.browser_apply_consents.fence_dispatch(
                            state.run_id
                        )
                    )
                dispatched = True
                # 0.7.94 (part A, F9): a batch's timing is found from its run (progress).
                with (
                    phase_timing.run_scope(state.run_id),
                    state.scope.waits.observe(),
                    batch_failures.continuation(state.segments),
                ):
                    result = self._invoke(state.operation, state.arguments, controls=state)
            except BaseException as error:
                with state.lock:
                    state.ending = "failed"
                if isinstance(error, WriterPermitRefused) and (
                    state.spec.lease_bound or state.transport == "desktop_review"
                ):
                    # T1013h (I1): the lease moved before the segment took its permit: not a
                    # failure of the run (nor tonight's finished pass); interrupted.
                    self._finish_lease_lost(state)
                    return
                if (
                    dispatched
                    and state.review_confirmations
                    and not state.write_started
                    and isinstance(error, ValueError)
                ):
                    # A stale Apply may outlive the recent set. Use older evidence to explain
                    # a pre-write refusal only. Never replace a transaction's recovery evidence.
                    with suppress(Exception):
                        if self._review_already_applied(state, recent=False):
                            error = ValueError(_CONFIRMATION_USED)
                document = error_document(error)
                if not dispatched and state.transport == BROWSER_APPLY:
                    document["browser_apply_refused"] = True
                self._finish(
                    state,
                    "failed",
                    result=None,
                    error=document,
                    stop_reason=REFUSED if _refused_before_work(state, document) else None,
                )
                if not isinstance(error, Exception):
                    raise
                return
            paused_by_itself = self_paused(result)
            incomplete = (
                result.get("continue_error")
                if state.operation == "library.full_auto.batches.execute"
                and isinstance(result, Mapping)
                else None
            )
            discards = state.operation in self._discard_hooks
            with state.lock:
                control = state.control
                observed = state.stop_observed
                # 0.8.22: an operation that saw the request (or says so) stopped early.
                stopped = control is not None and (
                    _stopped(result) or observed or (discards and control == "cancel")
                )
                # 0.8.61: decided with the request read, so one asked for from now on is too
                # late (its answer says so) and one asked for before is never lost.
                if stopped:
                    state.ending = "cancelled" if control == "cancel" else "paused"
                elif incomplete:
                    state.ending = "failed"
                else:
                    state.ending = "paused" if paused_by_itself is not None else "completed"
            if stopped and control is not None:
                self._finish_stopped(state, control, result=result)
            elif incomplete:
                self._finish(
                    state, "failed", result=result, error=error_document(ValueError(incomplete))
                )
            elif paused_by_itself is not None:
                # 0.7.93: the operation paused its own run (its storage stopped answering).
                # 0.8.61: unless a Cancel was stored for it meanwhile.
                try:
                    self._finish(
                        state,
                        "paused",
                        result=result,
                        error=None,
                        stop_reason=paused_by_itself,
                        unless_cancelled=True,
                    )
                except _CancelArrived:
                    self._finish_stopped(state, "cancel", result=result)
            else:
                try:
                    self._finish(
                        state, "completed", result=result, error=None, unless_cancelled=discards
                    )
                except _CancelArrived:
                    self._finish_stopped(state, "cancel", result=result)
        except Exception as error:  # never leave a run without a final state
            failure = type(error).__name__
            if state.transport != BROWSER_APPLY:
                failure += f": {error}"
            _report(f"run {state.run_id} failed unexpectedly: {failure}")
            with suppress(Exception):
                self._finish(state, "failed", result=None, error=error_document(error))

    def _reconcile_items(self, state: _RunState, status: str, result: object) -> None:
        """The items' final states from the operation's result (called with the lock held)."""

        document = result if isinstance(result, Mapping) else {}
        if state.operation == "library.full_auto.execute":
            for item in document.get("items") or []:
                if not isinstance(item, Mapping):
                    continue
                position = state._locate(item.get("path"))
                if position is None:
                    continue
                saved = state.item_states[position]
                if saved.state in {"failed", "skipped"}:
                    continue
                # A delayed move can be held after the tag receipt was emitted.
                # Keep the receipt and add the final review paths to the saved item.
                if saved.state == "completed" and not (
                    item.get("companion_review") or item.get("cue_sheet_hold")
                ):
                    continue
                detail = {key: item.get(key) for key in _DETAIL_FIELDS if key in item}
                failed = "error" in item
                state._set_item(
                    position,
                    "failed" if failed else "completed",
                    stage="done",
                    outcome=str(item.get("outcome") or ("failed" if failed else "completed")),
                    detail={**(saved.detail or {}), **detail}
                    if saved.state == "completed"
                    else detail,
                )
        elif state.operation in {"library.loudness_tags.audit", "library.loudness_tags.execute"}:
            for item in document.get("items") or []:
                if not isinstance(item, Mapping):
                    continue
                disposition = str(item.get("status") or "checked")
                state._set_item(
                    state._locate(item.get("path")),
                    "failed" if disposition == "failed" else "completed",
                    outcome=disposition,
                    detail={
                        key: item.get(key) for key in ("operation_id", "message") if key in item
                    },
                )
        elif state.operation == "library.process" and status == "completed":
            failures = {
                str(entry.get("path")): entry
                for entry in document.get("track_failures") or []
                if isinstance(entry, Mapping)
            }
            for path, entry in failures.items():
                state._set_item(
                    state._locate(path),
                    "failed",
                    stage=str(entry.get("stage") or "failed"),
                    outcome="failed",
                    detail={"reason": str(entry.get("reason") or "")[:500] or None},
                )
        elif state.operation == "library.delete.execute":
            # 0.9.10: a paused removal counted every file as left, and its Continue asked again
            # for the ones that were moved.
            remaining = {_key(str(path)) for path in document.get("remaining") or []}
            failures = {
                _key(str(entry.get("path"))): entry
                for entry in document.get("failed") or []
                if isinstance(entry, Mapping)
            }
            for position, item in enumerate(state.item_states if "completed" in document else ()):
                key = _key(str(state.items[position]))
                if key not in remaining and item.state in {"pending", "running"}:
                    failure = failures.get(key)
                    state._set_item(
                        position,
                        "completed" if failure is None else "failed",
                        detail=failure and {"message": failure.get("message")},
                    )
        elif state.operation in _LOSSLESS_REPAIRS:
            # 0.9.1: a song that was refused, or failed and stayed as it was, is not "completed".
            known = (
                _REPAIR_FILES_STATES
                if state.operation == "audio.repair_files.execute"
                else _REPAIR_ITEM_STATES
            )
            for item in [*(document.get("results") or []), *(document.get("not_ready") or [])]:
                if not isinstance(item, Mapping):
                    continue
                ended = str(item.get("state") or item.get("status") or "").lower()
                state._set_item(
                    state._locate(item.get("path")),
                    known.get(ended, "failed"),
                    outcome=ended,
                    detail={
                        "reason": item.get("reason") or item.get("code"),
                        "message": item.get("error"),
                        "operation_id": item.get("repair_id"),
                    },
                )
        if status == "completed":
            # What the operation finished without reporting it item by item.
            for position, item in enumerate(state.item_states):
                if item.state in {"pending", "running"}:
                    state._set_item(position, "completed", outcome=item.outcome)
        elif status in {"cancelled", "failed"}:
            for position, item in enumerate(state.item_states):
                if item.state == "running":
                    state._set_item(position, "skipped")
        elif status == "paused":
            for position, item in enumerate(state.item_states):
                if item.state == "running":
                    state._set_item(position, "pending")

    def _finish_stopped(self, state: _RunState, control: str, *, result: object) -> None:
        if control != "cancel":
            with state.lock:
                asked = state.pause_origin if control == state.control else None
            # 0.8.64 review: the stop reason says who asked (``_PAUSE_REASON``).
            reason = _PAUSE_REASON[pause_origin_of(control, asked) or USER_PAUSE_ORIGIN]
            try:
                # 0.8.61: a Cancel another client stored while this process held the Pause
                # wins: the segment ends cancelled, its saved position discarded.
                self._finish(
                    state,
                    "paused",
                    result=result,
                    error=None,
                    stop_reason=reason,
                    unless_cancelled=True,
                )
                return
            except _CancelArrived:
                control = "cancel"
        if control == "cancel":
            # 0.8.61: Cancel discards the saved position (the operation's own result stays: it
            # says what was done before the Cancel).
            with state.lock:
                state.ending = "cancelled"
                # A second client may have replaced this process's Pause. Show the
                # winning request while the send's remaining entries are discarded.
                if state.operation in self._discard_hooks:
                    state.control, state.pause_origin = "cancel", None
                state.checkpoint = None
                state.checkpoint_dirty = False
            self._finish(
                state,
                "cancelled",
                result=public_result(state.operation, result),
                error=None,
                stop_reason="cancelled",
            )

    def _finish(
        self,
        state: _RunState,
        status: str,
        *,
        result: object,
        error: dict[str, Any] | None,
        stop_reason: str | None = None,
        unless_cancelled: bool = False,
    ) -> None:
        """Store the run's end (or pause), then let it leave the activity registry.

        ``unless_cancelled`` (0.8.61, a paused end): the pause is written only while no Cancel
        is stored for the segment, checked in the same transaction (``claim_pause``); else
        :class:`_CancelArrived` is raised and the run is left as it was, to end cancelled.
        """

        with state.write_lock:
            ended: dict[str, Any] = {}
            discard = self._discard_hooks.get(state.operation) if status == "cancelled" else None
            # 0.8.64: the stop reason, settled in the write's transaction: a stopped pause names
            # the strongest of who asked it here and who asked the Pause stored for the segment
            # (a drain or a closing window gives way to the user's or the schedule's Pause).
            reason: list[str | None] = [stop_reason]

            def publish_end(target: _RunState, end: dict[str, Any]) -> None:
                # Called with the run lock held. The media send's receipt and waiting
                # list must become visible together, even to a reader in this process.
                target.segments = end["segments"]
                target.status = status
                target.result = end["result"]
                target.error = error
                target.stop_reason = reason[0]
                target.finished_at = end["finished_at"]
                target.control = None
                target.pause_origin = None
                target.waiting_for = None

            def end_in_memory(kept_result: object) -> dict[str, Any]:
                # Once: a retried transaction writes the same end.
                if ended:
                    return ended
                with state.lock:
                    if status == "paused" and state.take_after_finish:
                        # T1013e: the user's in-memory Pause came after who asked was read: the
                        # pause being written is the user's (from here on it is refused).
                        # T1013f: over any weaker asker (the user's over the schedule's, over a
                        # drain's or a closing window's).
                        state.take_after_finish = False
                        asker = _REASON_ORIGIN.get(reason[0] or "")
                        if asker is not None and (
                            _PAUSE_RANK[asker] < _PAUSE_RANK[USER_PAUSE_ORIGIN]
                        ):
                            reason[0] = _PAUSE_REASON[USER_PAUSE_ORIGIN]
                    if status == "paused" and state.checkpoint is not None:
                        # 0.8.59: a paused or stopped run keeps its saved position for Continue.
                        # 0.8.64 (review T1008k): the Full decode check's own result names the
                        # position its saves reached (newer than the one it was handed).
                        kept = dict(result) if isinstance(result, Mapping) else {}
                        if state.spec.hooks == "decode_verify" and isinstance(
                            kept.get(CHECKPOINT_KEY), Mapping
                        ):
                            kept_result = kept
                        else:
                            kept_result = {**kept, CHECKPOINT_KEY: state.checkpoint}
                        state.checkpoint_dirty = False
                    self._reconcile_items(state, status, kept_result)
                    now = utc_now()
                    # The segment's own result is ``result``; a resume moves it into its record.
                    segment_record = {
                        "segment": state.segment,
                        "status": status,
                        "started_at": state.started_at,
                        "finished_at": now,
                        "stop_reason": reason[0],
                        "arguments": state.arguments if state.segment > 1 else None,
                        "error": error,
                        # 0.8.x (unreleased, ruling ds): what a Continue's ETA builds on.
                        **_segment_progress(state),
                    }
                    end: dict[str, Any] = {
                        "now": now,
                        "result": kept_result,
                        "segment": state.segment,
                        "segments": [*state.segments, segment_record],
                        "finished_at": now if status in TERMINAL_STATUSES else None,
                    }
                    # A discard hook changes the waiting list in this transaction. Prepare
                    # final progress on a private copy without holding the run lock over I/O.
                    target = state if discard is None else copy.copy(state)
                    publish_end(target, end)
                progress, updates = self._snapshot_for_write(target)
                ended.update(end, progress=progress, updates=updates)
                return ended

            def write(repository: OperationRunRepository) -> None:
                if state.transport == "desktop_review" and state.started_at is not None:
                    # A short run can finish before its first periodic progress update.
                    repository.record_start_if_queued(state.run_id, state.started_at)
                if unless_cancelled and not repository.claim_pause(
                    state.run_id, segment=state.segment
                ):
                    raise _CancelArrived
                current = reason[0]
                if (
                    not ended
                    and status == "paused"
                    and current is not None
                    and current in _REASON_ORIGIN
                ):
                    # T1013d: the stored asker is read first; the one held here is read as the
                    # window for a stronger Pause here closes (``pause_decided``), so a Pause
                    # the user was told was asked for is never lost: one asked after it is
                    # applied to the paused run (``_take_pause``). A Cancel still wins.
                    stored = repository.stored_pause_origin(state.run_id, segment=state.segment)
                    with state.lock:
                        held = pause_origin_of(state.control, state.pause_origin)
                        state.pause_decided = True
                    origin = _REASON_ORIGIN[current]
                    for other in (held, stored):
                        if _stronger(other, origin):
                            origin = str(other)
                    reason[0] = _PAUSE_REASON[origin]
                kept = (
                    result
                    if discard is None
                    else discard(repository.connection, state.arguments, result)
                )
                end = end_in_memory(kept)
                repository.update_items(
                    state.run_id, end["updates"], segment=end["segment"], now=end["now"]
                )
                repository.update(
                    state.run_id,
                    now=end["now"],
                    status=status,
                    control=None,
                    progress=end["progress"],
                    result=end["result"],
                    error=error,
                    segments=end["segments"],
                    stop_reason=reason[0],
                    finished_at=end["finished_at"],
                )
                if state.operation == "library.changed_files.run" and status in {
                    "completed",
                    "cancelled",
                    "failed",
                }:
                    discard_comparison_progress(repository.connection, state.run_id)

            try:
                # T1013f: under the segment's writer permit, if its operation took one (T1013g:
                # before that, under the lease the run recorded): once the lease is another
                # process's, the end is kept here only (the run is the writer's to recover).
                self._run_write(state, write)
                if discard is not None:
                    with state.lock:
                        publish_end(state, ended)
                        state.progress_dirty = False
                persisted = True
            except _CancelArrived:
                if ended:
                    # A retried transaction found the Cancel after the pause was made in
                    # memory: that pause never reached the database.
                    with state.lock:
                        state.segments = state.segments[:-1]
                        state.dirty.update(update.index for update in ended["updates"])
                        state.progress_dirty = True
                raise
            except Exception as write_error:
                if discard is not None:
                    with state.lock:
                        if ended:
                            state.dirty.update(update.index for update in ended["updates"])
                        state.ending = "failed"
                    raise
                if isinstance(write_error, NotWriterError) and (
                    state.spec.lease_bound or state.transport == "desktop_review"
                ):
                    # T1013g/T1013h: the lease refused the end: the segment ends interrupted
                    # (cancelled if a Cancel was asked; a Pause of the user's kept), written now
                    # if this process holds the lease the run recorded again, else kept here
                    # until it does (the flusher writes it), or left to the row the writer
                    # already ended.
                    if ended:
                        with state.lock:
                            state.segments = state.segments[:-1]
                    persisted = self._end_interrupted(
                        state,
                        user_pause=status == "paused"
                        and reason[0] == _PAUSE_REASON[USER_PAUSE_ORIGIN],
                        cancel=status == "cancelled",
                    )
                    status, stop_reason = state.status, state.stop_reason
                else:
                    end_in_memory(result)
                    persisted = False
                    failure = type(write_error).__name__
                    if state.transport != BROWSER_APPLY:
                        failure += f": {write_error}"
                    _report(
                        f"the end of run {state.run_id} ({status}) could not be saved: "
                        f"{failure}; it is kept in this process"
                    )
            activity_id = state.activity_id
        self._close_end(
            state,
            activity_id,
            persisted=persisted,
            outcome="completed" if status == "completed" else shown_status(status, stop_reason),
        )

    def _close_end(
        self, state: _RunState, activity_id: str | None, *, persisted: bool, outcome: str
    ) -> None:
        """The run's end is stored (or kept here): it leaves the activity registry (its lane
        goes) and, stored, this process's runs (its documents read the row from now on)."""

        with state.lock:
            state.persisted = persisted
            state.activity_id = None
            state.changed.notify_all()
        if activity_id is not None:
            self._activity.end(activity_id, outcome=outcome)
        if persisted:
            with self._lock:
                if self._states.get(state.run_id) is state:
                    if state.status == "paused":
                        if len(self._local_pauses) >= 64:
                            del self._local_pauses[next(iter(self._local_pauses))]
                        self._local_pauses[state.run_id] = self._display_work(state, paused=True)
                    del self._states[state.run_id]

    def _finish_lease_lost(self, state: _RunState) -> None:
        """T1013h (I1): a lease-bound run whose operation was refused its writer permit (the
        lease moved before the segment took it) ends interrupted, not failed, so the schedule
        does not count tonight as done for its kind (``_end_interrupted``)."""

        with state.write_lock:
            persisted = self._end_interrupted(state, user_pause=False)
            activity_id = state.activity_id
        self._close_end(state, activity_id, persisted=persisted, outcome=state.status)

    def _end_interrupted(self, state: _RunState, *, user_pause: bool, cancel: bool = False) -> bool:
        """0.8.64 review (T1013g, T1013h): the end of a lease-bound segment the lease refused
        (its writer permit no longer holds, or before the permit the lease row names another
        holder). Decided once, in one locked step that also makes it the run's in memory (so a
        Pause asked from then on is refused): ``cancelled`` when a Cancel was asked, else
        ``interrupted`` (stop reason ``writer_lease_lost``), keeping a Pause of the user's
        (``user_pause``: one the end was for; or asked of the run, in memory or late). ``cancel``:
        the end was a Cancel's. Then
        written (:meth:`_write_kept_end`); one that cannot be written now is kept here and the
        flusher writes it once this process holds the lease the run recorded again. True when
        the row now speaks for the run (written, or already ended by the writer)."""

        with state.lock:
            cancelled = cancel or state.control == "cancel"
            users = (
                user_pause
                or state.take_after_finish
                or pause_origin_of(state.control, state.pause_origin) == USER_PAUSE_ORIGIN
            )
            state.status = "cancelled" if cancelled else "interrupted"
            state.stop_reason = "cancelled" if cancelled else WRITER_LEASE_LOST
            state.finished_at = utc_now()
            state.control = None
            state.pause_origin = USER_PAUSE_ORIGIN if users and not cancelled else None
            state.waiting_for = None
            state.take_after_finish = False
            state.progress_dirty = False
            state.end_pending = True
            state.changed.notify_all()
        return self._write_kept_end(state)

    def _write_kept_end(self, state: _RunState, *, attempts: int | None = None) -> bool:
        """T1013h: write the end :meth:`_end_interrupted` decided, in the schedule's fence (the
        lease row must name this process's lease) and under the lease the run recorded (a lease
        another process holds refuses it: the run is left to that writer, or written here
        later). A stored Cancel also ends it cancelled. When the row is no longer that segment's
        running row (the writer ended it meanwhile), the end kept here is dropped and the row
        answers for the run. Any failure is said once and the end stays kept (False)."""

        with state.lock:
            cancel = state.status == "cancelled"
            user_pause = state.pause_origin == USER_PAUSE_ORIGIN

        def write(repository: OperationRunRepository) -> str | None:
            written = repository.interrupt_segment(
                state.run_id,
                segment=state.segment,
                reason=WRITER_LEASE_LOST,
                user_pause=user_pause,
                cancel=cancel,
            )
            if state.operation == "library.changed_files.run" and written == "cancelled":
                discard_comparison_progress(repository.connection, state.run_id)
            return written

        try:
            with self.fenced():
                written = self._write(write, run_writer=state.writer, attempts=attempts)
        except Exception as error:  # NotWriterError, or the database failing: kept, said once
            with state.lock:
                said, state.end_reported = state.end_reported, True
            if not said:
                _report(
                    f"the end of run {state.run_id} ({state.status}) could not be saved: "
                    f"{type(error).__name__}: {error}; it is kept in this process and written "
                    "once it holds the writer lease again"
                )
            return False
        with state.lock:
            state.end_pending = False
            if written == "cancelled":
                state.status, state.stop_reason = "cancelled", "cancelled"
                state.pause_origin = None
            state.changed.notify_all()
        return True

    def _retry_kept_ends(self, *, final: bool = False) -> None:
        """T1013h: at the flusher's cadence, the kept ends of lease-bound runs are written once
        this process holds the lease each run recorded again (``_current_writer``). T1013i: only
        while this process's writes are admitted (``writer_epoch``: none while its writer is
        still recovering, so the end is written at the first pass after recovery, within about
        a second); one refused under the same acquisition is tried again only every
        :data:`KEPT_END_RETRY_SECONDS`, and at once under a new acquisition. ``final`` (the
        close): one attempt each, whatever the wait."""

        with self._lock:
            kept = [state for state in self._states.values() if state.end_pending]
        if not kept:
            return
        writer = self._current_writer()
        try:
            epoch = self.writer_epoch()
        except Exception:
            epoch = None
        if epoch is None:
            return
        now = self._clock()
        for state in kept:
            if state.writer is not None and writer != state.writer:
                continue
            if not final and state.end_refused_epoch == epoch and now < state.end_retry_at:
                continue
            with state.write_lock:
                if not state.end_pending:
                    continue
                settled = self._write_kept_end(state, attempts=1 if final else None)
            if not settled:
                state.end_refused_epoch = epoch
                state.end_retry_at = now + KEPT_END_RETRY_SECONDS
                continue
            with state.lock:
                state.persisted = True
                state.changed.notify_all()
            with self._lock:
                if self._states.get(state.run_id) is state:
                    del self._states[state.run_id]

    # ---- control ---------------------------------------------------------------------------------
    def _live(self, run_id: str) -> _RunState | None:
        with self._lock:
            return self._states.get(run_id)

    def _settle(self, run_id: str) -> None:
        """Wait until a write of this run's state that is under way has finished."""

        state = self._live(run_id)
        if state is not None:
            with state.write_lock:
                pass

    def _row(self, run_id: str) -> RunRow | None:
        return self._read(lambda repository: repository.get(run_id))  # type: ignore[no-any-return]

    def started_by(self, run_id: str) -> tuple[str, str] | None:
        """A run's operation and the transport that started it (0.8.67), ``None`` without one."""

        live = self._live(run_id)
        if live is not None:
            return live.operation, live.transport
        row = self._row(run_id)
        return None if row is None else (row.operation, row.transport)

    def _require_row(self, run_id: str) -> RunRow:
        if not isinstance(run_id, str) or len(run_id) != 32:
            raise ValueError("run_id must be a run's 32-character id.")
        row = self._row(run_id)
        if row is None:
            raise ValueError(f"Unknown operation run: {run_id}")
        return row

    def _effective_status(self, row: RunRow) -> tuple[str, str | None]:
        """The stored status, or ``interrupted`` when the process running it has ended."""

        if row.status not in ACTIVE_STATUSES or row.owner == self.owner:
            return row.status, None
        holder = (row.owner or "").split(":")
        if (
            row.owner_process_id
            and holder
            and holder[0] == socket.gethostname()
            and (
                not program_still_runs(
                    str(row.owner), int(row.owner_process_id), self._process_exists
                )
                # T1013d: this process's number under an owner that is none of its run
                # managers: an earlier program's, whose number this process reuses.
                or (
                    int(row.owner_process_id) == os.getpid()
                    and not run_owners.local(str(row.owner))
                )
            )
        ):
            if row.control == "cancel":
                return "cancelled", "cancelled"
            return "interrupted", "process_ended"
        return row.status, None

    def _control(
        self,
        run_id: str,
        control: Literal["cancel", "pause"],
        *,
        paused_segment: int | None = None,
        origin: str = USER_PAUSE_ORIGIN,
        expected_segment: int | None = None,
        running_segment: int | None = None,
    ) -> dict[str, Any]:
        """Ask a run to pause or cancel; its document with ``outcome`` and ``message`` (0.8.61):
        ``requested`` (at its next safe point), ``cancelled`` (at once), ``already_cancelling``
        (a Pause after a Cancel: Cancel wins), ``already_completed`` or ``already_finished``
        (too late: it reached the run after its last item, while it was finishing). A run
        that had finished before is refused, as before. ``origin`` (0.8.64 review): who asks a
        Pause; it replaces a weaker Pause not reached yet, never a stronger one. T1013d: a Pause
        of the user's that comes once the schedule's pause was decided makes that pause theirs
        (``paused_by_you``); ``expected_segment`` (the schedule's) refuses a run that moved on to
        another segment since it was looked at."""

        verb = "cancelled" if control == "cancel" else "paused"
        if getattr(self._fence, "active", 0):
            # T1013e: the schedule's Pause, only while this process holds the writer lease.
            self._write(lambda _repository: None)
        state = self._live(run_id) if paused_segment is None else None
        outcome = ""
        if state is not None:
            with state.lock:
                if running_segment is not None and (
                    state.segment != running_segment
                    or state.status != "running"
                    or state.ending is not None
                    or state.control is not None
                ):
                    raise ValueError("The displayed job has changed.")
                if expected_segment is not None and state.segment != expected_segment:
                    raise ValueError(_moved_on(run_id, state.segment, expected_segment))
                if state.status not in ACTIVE_STATUSES:
                    state = None
                elif state.ending is not None:
                    # 0.8.61: its operation has returned and how it ends is decided.
                    if state.ending == "paused" and control == "cancel":
                        # Its pause is being written: the stored request (below) still wins
                        # (``claim_pause``), or cancels the paused run once it is written.
                        state = None
                    elif state.ending == "completed":
                        outcome = f"{control}_already_completed"
                    elif state.ending == "failed":
                        outcome = f"{control}_already_finished"
                    elif state.ending == "cancelled" and control == "pause":
                        outcome = "already_cancelling"
                    elif (
                        state.ending == "paused"
                        and state.pause_decided
                        and _stronger(origin, pause_origin_of(state.control, state.pause_origin))
                    ):
                        # T1013d: too late to name the pause being written: once it is, the
                        # stronger asker takes it over (below).
                        state = None
                    else:
                        if state.ending == "paused" and _stronger(
                            origin, pause_origin_of(state.control, state.pause_origin)
                        ):
                            # Read again as its pause is written (the stronger asker names it).
                            state.control, state.pause_origin = "pause", origin
                        outcome = f"{control}_requested"
                else:
                    running = state.activity_id is not None
                    if running and state.spec.stop == "before_write":
                        if state.write_started and not state.playlist_parts:
                            raise ValueError("Writing has already begun. The write will finish.")
                        if control == "pause":
                            raise ValueError("This run offers Cancel before writing.")
                    elif running and state.spec.stop != "between_items":
                        raise ValueError(
                            f"{state.operation} cannot pause or be cancelled between items; it "
                            f"finishes on its own (a run is {verb} only before it starts)."
                        )
                    if state.control == "cancel" and control == "pause":
                        outcome = "already_cancelling"  # 0.8.61: Cancel wins over a Pause
                    else:
                        if control == "cancel":
                            state.control, state.pause_origin = "cancel", None
                        elif _stronger(origin, pause_origin_of(state.control, state.pause_origin)):
                            # 0.8.64 review: the user's Pause replaces the schedule's, either
                            # replaces a writer's way out; never the reverse.
                            state.control, state.pause_origin = "pause", origin
                        outcome = f"{control}_requested"
                    state.progress_dirty = True
                    state.changed.notify_all()
        if state is not None:
            if outcome == "cancel_requested":
                # Keep the local signal immediate, including for a before-write boundary.
                # Never wait for SQLite holding the worker's lock. Acknowledge only after
                # the request or its terminal outcome is durable for this exact segment.
                outcome = self._store_live_cancel(run_id, state.segment)
            self._activity.notify_change()  # wake a queued run's wait
            return _answer(self.document(run_id), outcome)
        if running_segment is not None:
            # A click on a live job cannot fall through to a stored or interrupted run.
            raise ValueError("The displayed job has ended.")
        self._settle(run_id)
        for _attempt in range(5):
            row = self._require_row(run_id)
            status, _reason = self._effective_status(row)
            if paused_segment is not None and (status != "paused" or row.segment != paused_segment):
                raise ValueError(
                    f"Operation run {run_id} is no longer on paused segment {paused_segment}."
                )
            if expected_segment is not None and row.segment != expected_segment:
                raise ValueError(_moved_on(run_id, row.segment, expected_segment))
            if status == "interrupted" and control == "cancel" and paused_segment is None:
                # 0.8.61: an interrupted run never changes; its Cancel is a cancelled record that
                # continues it, so it is no longer offered for Continue.
                return self._cancel_interrupted(row)
            if status == "completed":
                # 0.8.61: said in plain words (a request that reached it while it was finishing
                # is answered ``already_completed``, above).
                raise ValueError(
                    f"Operation run {run_id} has already finished (completed): it had done all "
                    f"its work, so it was not {verb}."
                )
            if status in TERMINAL_STATUSES:
                raise ValueError(f"Operation run {run_id} has already finished ({status}).")
            if status == "paused":
                if control == "pause":
                    if (
                        origin == USER_PAUSE_ORIGIN
                        and row.stop_reason in SCHEDULE_PAUSE_ORIGINS
                        and expected_segment is None
                    ):
                        # T1013d: the schedule paused it; the user's Pause makes it theirs.
                        if self._take_pause(row):
                            return _answer(self.document(run_id), "paused_by_you")
                        continue  # it changed meanwhile: look again
                    raise ValueError(f"Operation run {run_id} is already paused.")
                if self._cancel_paused(row):
                    return _answer(self.document(run_id), "cancelled")
                continue  # it changed meanwhile (a Continue came first): look again
            if row.status == "running" and spec_of(row.operation).stop == "before_write":
                raise ValueError("Cancel this run on the server that is running it.")
            if row.status == "running" and spec_of(row.operation).stop != "between_items":
                raise ValueError(
                    f"{run_kind(row.operation).done_title} cannot pause or be cancelled between "
                    "items. It finishes on its own."
                )
            # Another process executes it (or this one is writing its pause): it applies the
            # request at its next check. 0.8.61: bound to the segment it runs, and a Pause never
            # replaces a stored Cancel.
            segment = row.segment if expected_segment is None else expected_segment
            if self._request_control(
                run_id, control, segment, origin if control == "pause" else None
            ):
                return _answer(self.document(run_id), f"{control}_requested")
            current = self._require_row(run_id)
            if (
                current.status in ACTIVE_STATUSES
                and current.segment == segment
                and current.control is not None
            ):
                if current.control == "cancel" and control == "pause":
                    return _answer(self.document(run_id), "already_cancelling")
                # The same request (or a drain's pause) is stored already.
                return _answer(self.document(run_id), f"{control}_requested")
        raise ValueError(f"Operation run {run_id} changed while it was being {verb}. Try again.")

    def _store_live_cancel(self, run_id: str, segment: int) -> str:
        if self._request_control(run_id, "cancel", segment):
            return "cancel_requested"
        # Another client stored Cancel first, or the worker reached a boundary while
        # the request was being saved. Never carry that request into a new segment.
        row = self._require_row(run_id)
        if row.segment == segment:
            if row.control == "cancel" or row.status == "cancelled":
                return "cancel_requested"
            if row.status == "completed":
                return "cancel_already_completed"
            if row.status == "failed":
                return "cancel_already_finished"
            if row.status == "paused" and self._cancel_paused(row):
                return "cancelled"
        raise ValueError(f"Operation run {run_id} changed while it was being cancelled. Try again.")

    def _take_pause(self, row: RunRow) -> bool:
        """T1013d: the user's Pause of a run its schedule paused: the paused segment's stop
        reason becomes the user's (``paused``), so the schedule leaves it for their Continue.
        False when the run is no longer that paused segment."""

        reason = _PAUSE_REASON[USER_PAUSE_ORIGIN]
        segments = list(row.segments)
        if segments and isinstance(segments[-1], Mapping):
            segments[-1] = {**segments[-1], "stop_reason": reason}

        def write(repository: OperationRunRepository) -> bool:
            return repository.take_schedule_pause(
                row.run_id, segment=row.segment, segments=segments
            )

        if not self._write(write):
            return False
        state = self._live(row.run_id)
        if state is not None:
            with state.lock:
                if state.status == "paused" and state.segment == row.segment:
                    state.stop_reason = reason
                    if state.segments and isinstance(state.segments[-1], Mapping):
                        state.segments[-1] = {**state.segments[-1], "stop_reason": reason}
                    state.changed.notify_all()
        return True

    def _request_control(
        self, run_id: str, control: str, segment: int, origin: str | None = None
    ) -> bool:
        """Store a Pause or Cancel for the process running ``segment`` (False: not stored);
        ``origin``: who asks a Pause (the user when None)."""

        def write(repository: OperationRunRepository) -> bool:
            return repository.request_control(run_id, control, segment=segment, origin=origin)

        return bool(self._write(write))

    def _cancel_paused(self, row: RunRow) -> bool:
        """Cancel the paused segment ``row`` shows (its saved position discarded); False when
        it is no longer that paused segment."""

        now = utc_now()
        # 0.8.61: Cancel discards the paused run's saved position.
        kept = public_result(row.operation, row.result)
        discard = self._discard_hooks.get(row.operation)

        def write(repository: OperationRunRepository) -> tuple[bool, object]:
            receipt = kept
            if discard is not None:
                if not repository.claim_paused_cancellation(
                    row.run_id, segment=row.segment, now=now
                ):
                    return False, None
                receipt = discard(repository.connection, row.arguments, kept)
            changed = repository.cancel_paused(
                row.run_id, segment=row.segment, now=now, result=receipt
            )
            if changed and row.operation == "library.changed_files.run":
                discard_comparison_progress(repository.connection, row.run_id)
            return changed, receipt

        changed, kept = self._write(write)
        if not changed:
            return False
        state = self._live(row.run_id)
        if state is not None:
            with state.lock:
                # A completed pause can still be leaving the in-process registry.
                if state.status == "paused" and state.segment == row.segment:
                    state.status = "cancelled"
                    state.stop_reason = "cancelled"
                    state.finished_at = now
                    state.checkpoint = None
                    state.result = kept
                    state.changed.notify_all()
        with self._lock:
            cached = self._local_pauses.get(row.run_id)
            if cached is not None and (
                cached.control is None or cached.control.segment == row.segment
            ):
                del self._local_pauses[row.run_id]
        return True

    def _claimed(self, successor: tuple[str, bool], *, cancel: bool) -> dict[str, Any]:
        """0.8.61: the answer when another run already continued (or cancelled) an interrupted
        run: a second Continue gets the run that continues it; Continue after a Cancel, Cancel
        after a Continue and a second Cancel are refused in plain words."""

        run_id, cancelled = successor
        if cancel:
            raise ValueError(ALREADY_CANCELLED if cancelled else CANCEL_AFTER_CONTINUE)
        if cancelled:
            raise ValueError(CONTINUE_AFTER_CANCEL)
        return _answer(self.document(run_id), "already_continued")

    def _cancel_interrupted(self, row: RunRow) -> dict[str, Any]:
        """0.8.61: Cancel an interrupted run: a cancelled record continues it (``resumed_from``),
        so Home and Continue no longer offer it and its saved position is never handed on.

        The record is stored only while no other run continues it (one statement decides, so
        a Cancel and a Continue never both claim it); a second Cancel is refused. 0.8.62: an
        interrupted browser Apply too, a single-track one included; its consent then reads as
        cancelled and never continues (:meth:`browser_apply_consent`)."""

        if spec_of(row.operation).resume is None and row.transport != BROWSER_APPLY:
            raise ValueError(f"Operation run {row.run_id} has already finished (interrupted).")
        existing = self._read(lambda repository: repository.continuation_of(row))
        if existing is not None:
            return self._claimed(existing, cancel=True)
        run_id = uuid.uuid4().hex
        now = utc_now()
        progress = {"resumed_from": row.run_id, "cancelled_from": row.run_id}

        def write(repository: OperationRunRepository) -> bool:
            if not repository.insert(
                run_id=run_id,
                operation=row.operation,
                lane=row.lane,
                status="queued",
                transport=row.transport,
                arguments={},
                items=[],
                owner=self.owner,
                owner_process_id=os.getpid(),
                progress=progress,
                now=now,
                continues=row.run_id,
            ):
                return False
            receipt: object = {"cancelled_run_id": row.run_id}
            if (discard := self._discard_hooks.get(row.operation)) is not None:
                receipt = discard(repository.connection, row.arguments, receipt)
            repository.update(
                run_id,
                now=now,
                status="cancelled",
                stop_reason="cancelled",
                finished_at=now,
                result=receipt,
            )
            if row.operation == "library.changed_files.run":
                discard_comparison_progress(repository.connection, run_id)
            return True

        if not self._write(write):
            existing = self._read(lambda repository: repository.continuation_of(row))
            if existing is None:
                raise ValueError(
                    f"Operation run {row.run_id} changed while it was being cancelled. Try again."
                )
            return self._claimed(existing, cancel=True)
        return _answer(self.document(run_id), "cancelled")

    def cancel(
        self, run_id: str, *, paused_segment: int | None = None, running_segment: int | None = None
    ) -> dict[str, Any]:
        """0.8.61: Cancel a run (see the module): it ends ``cancelled`` at its next safe point (a
        queued or paused run at once, an interrupted one by a cancelled record) and its saved
        position is discarded."""

        if paused_segment is not None and (type(paused_segment) is not int or paused_segment < 1):
            raise ValueError("paused_segment must be a positive integer.")
        return self._control(
            run_id, "cancel", paused_segment=paused_segment, running_segment=running_segment
        )

    def pause(
        self,
        run_id: str,
        *,
        origin: str = USER_PAUSE_ORIGIN,
        segment: int | None = None,
        running_segment: int | None = None,
    ) -> dict[str, Any]:
        """Ask a run to pause at its next safe point. ``origin`` (0.8.64 review): who asks,
        ``user`` (Activity, a client) or the overnight schedule (``schedule_window``,
        ``schedule_disabled``); the run's paused segment says it in its stop reason.
        ``segment`` (T1013d, the schedule's): the segment it looked at; a run that moved on
        since (the user paused and continued it) is refused. A Pause of the user's on a run its
        schedule paused makes the pause theirs (outcome ``paused_by_you``)."""

        if origin != USER_PAUSE_ORIGIN and origin not in SCHEDULE_PAUSE_ORIGINS:
            raise ValueError(f"Unknown pause origin: {origin}")
        if segment is not None and (type(segment) is not int or segment < 1):
            raise ValueError("segment must be a positive integer.")
        return self._control(
            run_id,
            "pause",
            origin=origin,
            expected_segment=segment,
            running_segment=running_segment,
        )

    def pause_live(self, run_id: str, *, closing: bool = False) -> bool:
        """Ask a run of this process to pause at its next safe boundary, in memory only (no
        database read or write: a closing desktop asks it on its GUI thread, 0.8.61). False
        when the run is not live here, has finished, or cannot stop between items.
        ``closing`` (0.8.64): the closing desktop asks, so the pause is stored ``closing``
        unless a Pause was asked for before."""

        state = self._live(run_id)
        if state is None:
            return False
        origin = CLOSING if closing else USER_PAUSE_ORIGIN
        with state.lock:
            if state.status not in ACTIVE_STATUSES or state.spec.stop != "between_items":
                return False
            current = pause_origin_of(state.control, state.pause_origin)
            if (
                state.ending == "paused"
                and state.pause_decided
                and origin == USER_PAUSE_ORIGIN
                and _stronger(origin, current)
            ):
                # T1013e: too late for who asked (no database work here): the pause being
                # written is made the user's as it is made in memory; once it is, a Pause here
                # is refused (the run is no longer running). T1013f: over whichever weaker
                # asker it was (the schedule, a drain, a closing window).
                state.take_after_finish = True
            elif state.control != "cancel" and _stronger(origin, current):
                state.control, state.pause_origin = "pause", origin
            state.progress_dirty = True
            state.changed.notify_all()
        self._activity.notify_change()
        return True

    def pause_live_runs(self) -> list[str]:
        """0.8.62: the desktop window that owns this process is closing: every run of this
        process that can stop between items is asked to pause at its next safe boundary (in
        memory only, like ``pause_live``; a Cancel already asked for stays). Returns the runs
        asked, which ``wait_live`` can wait for."""

        with self._lock:
            run_ids = list(self._states)
        return [run_id for run_id in run_ids if self.pause_live(run_id, closing=True)]

    def live_run_count(self, *, include_background: bool = True) -> int:
        """0.8.64: how many runs of this process are queued or running (in memory only; the
        playlist checks wait while any is). 0.9.7: ``include_background`` False leaves out the
        background runs (``activity.BACKGROUND_SCHEDULES``)."""

        with self._lock:
            states = list(self._states.values())
        return sum(
            include_background or state.arguments.get(SCHEDULED_BY) not in BACKGROUND_SCHEDULES
            for state in states
        )

    def writes_in_flight(self) -> tuple[str, ...]:
        """0.9.11: the operations of this process that write now, oldest first (in memory only):
        a program that closes waits for them before it gives writing back."""

        return self._activity.writing_operations()

    def wait_live(self, run_id: str, wait_seconds: float) -> bool:
        """Wait up to ``wait_seconds`` for a run of this process to leave ``queued`` and
        ``running`` (in memory only); True when it did or is not live here."""

        state = self._live(run_id)
        if state is None:
            return True
        deadline = self._clock() + max(0.0, float(wait_seconds))
        with state.lock:
            while state.status in ACTIVE_STATUSES:
                remaining = deadline - self._clock()
                if remaining <= 0:
                    return False
                state.changed.wait(timeout=min(remaining, 0.2))
        return True

    def stop_all_for_drain(
        self, *, requested: dict[str, int] | None = None, background_only: bool = False
    ) -> list[str]:
        """``system.drain`` with ``stop_runs``: every run here stops at its next safe boundary.
        0.9.7: ``background_only`` (every drain): only the background runs
        (``activity.BACKGROUND_SCHEDULES``), which no drain waits for."""

        stopped = []
        with self._lock:
            states = list(self._states.values())
        for state in states:
            if background_only and state.arguments.get(SCHEDULED_BY) not in BACKGROUND_SCHEDULES:
                continue
            with state.lock:
                if state.status not in ACTIVE_STATUSES:
                    continue
                if state.activity_id is not None and state.spec.stop != "between_items":
                    continue  # it finishes on its own; the drain waits for it
                if state.control is None:
                    # 0.7.92: an operator's pause or cancel requested before the drain stays
                    # theirs (a drain's pause is resumed after the restart, theirs is not).
                    state.control, state.pause_origin = "drain", None
                    # Keep running may continue only this request's exact pauses.
                    if (
                        requested is not None
                        and state.spec.resume in {"all", "remaining"}
                        and not state.arguments.get(SCHEDULED_BY)
                    ):
                        requested[state.run_id] = state.segment
                state.progress_dirty = True
                state.changed.notify_all()
                stopped.append(state.run_id)
        self._activity.notify_change()
        return stopped

    def resume(
        self,
        run_id: str,
        overrides: Mapping[str, Any] | None = None,
        *,
        automatic: bool = False,
        after_outage: bool = False,
        segment: int | None = None,
        stop_reasons: Collection[str | None] | None = None,
        paused_segment: int | None = None,
    ) -> dict[str, Any]:
        """Continue a paused run, or an interrupted one as a new run (see the module).

        ``automatic`` (0.7.92): the restarted server's own resume of a run a drain paused
        (:meth:`resume_drained_runs`); the paused segment's record says so. ``after_outage``
        (0.7.93): the server's own resume of a run a storage outage paused
        (:meth:`resume_unreachable_runs`), recorded the same way.

        ``segment`` and ``stop_reasons`` (0.8.64 review, T1013d): a schedule's Continue of the
        segment it looked at and of the stop reasons it may continue (never the user's Pause,
        ``paused``, nor an interrupted run that kept the user's Pause it never reached): a run
        that moved on since is refused, checked again in the claim of the paused segment.
        """

        if overrides is not None and not isinstance(overrides, Mapping):
            raise ValueError("arguments must be a JSON object.")
        self._settle(run_id)
        kept = self._live(run_id)
        if kept is not None and kept.end_pending:
            # T1013i: its end is decided here but not saved yet (the writer lease moved).
            raise ValueError(
                f"The end of run {run_id} is still being saved (this program lost the database "
                "writer lease while it ran). Try Continue again in a moment."
            )
        row = self._require_row(run_id)
        check_arguments(row.operation, overrides)
        by_person = not (
            automatic
            or after_outage
            or segment is not None
            or stop_reasons is not None
            or AI_APP_CALL.get()
        )
        if not by_person:
            # Nobody pressed Continue: an AI app's run stays paused once it may not apply.
            self._refuse_start(row.operation, row.transport, row.arguments)
        status, _reason = self._effective_status(row)
        if paused_segment is not None and (
            type(paused_segment) is not int
            or row.segment != paused_segment
            or status != "paused"
            or row.transport == BROWSER_APPLY
            or spec_of(row.operation).resume not in {"all", "remaining"}
            or overrides is not None
            or not by_person
        ):
            raise ValueError("This job cannot continue from the displayed pause.")
        failed_measurement = _failed_measurement(row)
        if failed_measurement and (reason := measurement_restart_message(row.error)):
            raise ValueError(reason)
        eligible: frozenset[str | None] | None = None
        if segment is not None or stop_reasons is not None:
            eligible = frozenset(stop_reasons or ()) - {_PAUSE_REASON[USER_PAUSE_ORIGIN]}
            observed = (_reason or row.stop_reason) if status == "interrupted" else row.stop_reason
            if (
                (segment is not None and row.segment != segment)
                or (stop_reasons is not None and observed not in eligible)
                or (status == "interrupted" and _keeps_users_pause(row))
            ):
                raise ValueError(_moved_on(run_id, row.segment, segment))
        if row.transport == BROWSER_APPLY:
            # 0.8.62: never through the shared Continue. An Apply interrupted before it wrote
            # continues in the browser Review session that confirmed it, under that same consent;
            # anything else needs a new confirmation, in desktop Review.
            if status not in {"paused", "interrupted"}:
                raise ValueError(
                    f"Only a paused or interrupted run can be resumed; {run_id} is {status}."
                )
            consent = self.browser_apply_consent(run_id)
            if consent is not None and consent.cancelled:
                raise ValueError(CONTINUE_AFTER_CANCEL)
            if consent is not None and consent.resumable:
                raise ValueError(
                    "Continue this Apply in the browser Review session that confirmed it: "
                    "its original confirmation still covers it."
                )
            raise ValueError(
                "This Apply was confirmed in browser Review and needs a new confirmation to "
                "continue. Preview the tracks again in desktop Review and apply them there."
            )
        is_stage_clear = row.operation == "maintenance.interrupted_stage.clear"
        if row.operation == "library.leveling.execute" and status == "interrupted":
            raise ValueError("Check recovered leveling results, then measure and preview again.")
        if row.operation == "artwork.cover_only_batch.execute" and (
            status == "interrupted" or not self._cover_plans_held(run_id)
        ):
            raise ValueError("Check Activity and preview the remaining covers again.")
        if status not in {"paused", "interrupted"} and not failed_measurement:
            raise ValueError(
                f"Only a paused or interrupted run can be resumed; {run_id} is {status} "
                "(submit the operation again instead)."
            )
        if status == "interrupted" or failed_measurement:
            # 0.8.61: an interrupted run is continued once. A second Continue gets the run that
            # continues it; after its Cancel (which discarded its progress) it is refused.
            existing = self._read(lambda repository: repository.continuation_of(row))
            if existing is not None:
                return self._claimed(existing, cancel=False)
        spec = spec_of(row.operation)
        if spec.resume is None:
            raise ValueError(f"Start {run_kind(row.operation).done_title} again to run more items.")
        items = self._read(
            lambda repository: repository.items(run_id, offset=0, limit=row.item_count or 1)
        )
        states = [item.state for item in items]
        remaining = _remaining(spec, states)
        if spec.items is not None and items and not remaining:
            raise ValueError(f"Operation run {run_id} has no item left to run.")
        arguments = dict(row.arguments)
        # A planned run (0.7.82) keeps its batches: a batch that already ran re-plans as changed
        # and is skipped, so the run goes on with the batches left.
        if spec.items is not None and items and spec.items not in {"batches", *_OBJECT_ITEMS}:
            arguments[spec.items] = [items[index].item for index in remaining]
            choices = arguments.get("artwork_choices")
            if isinstance(choices, Mapping):
                wanted = {_key(items[index].item) for index in remaining}
                arguments["artwork_choices"] = {
                    key: value for key, value in choices.items() if _key(str(key)) in wanted
                }
        elif spec.items == "selections" and spec.resume == "remaining" and items:
            # 0.8.65 second verification: a Continue runs only the selections not decided yet,
            # each with its own candidate.
            wanted = {_key(items[index].item) for index in remaining}
            arguments["selections"] = [
                selection
                for selection in arguments.get("selections") or []
                if isinstance(selection, Mapping)
                and isinstance(selection.get("path"), str)
                and _key(selection["path"]) in wanted
            ]
        extra = dict(overrides or {})
        if SCHEDULED_BY in extra:
            # 0.8.64: only the schedule that started a run names itself in its arguments.
            raise ValueError("Continue cannot name a schedule for the run.")
        if row.operation in {"library.leveling.measure", "library.leveling.execute"} and extra:
            raise ValueError("Continue uses the original leveling scope and settings.")
        if row.operation in {"library.sound.execute", "library.sound.undo"} and extra:
            raise ValueError("Continue uses the songs that were confirmed.")
        if (
            row.operation in {"library.tempo_key.batch.measure", "library.mood.batch.measure"}
            and extra
        ):
            label = "mood" if row.operation == "library.mood.batch.measure" else "tempo and key"
            raise ValueError(f"Continue uses the original {label} scope and settings.")
        if row.operation == "library.lyrics.batch.lookup" and extra:
            raise ValueError("Continue uses the original lyrics scope and settings.")
        if row.operation == "library.musicbrainz_recheck.start" and extra:
            raise ValueError("Continue uses the original tracks and match age of the check.")
        if row.operation == "library.plugins.run" and extra:
            raise ValueError("Continue uses the run's own plugin, tracks and options.")
        if row.operation == "library.checkup.run" and extra:
            raise ValueError("Continue uses the original Library check-up options.")
        if row.operation == "library.changed_files.run" and extra:
            raise ValueError("Continue uses the original folder and file check options.")
        if row.operation == "library.changed_files.undo.execute" and extra:
            raise ValueError("Continue uses the original decision of this Undo.")
        if row.operation == "history.recovery_attention" and extra:
            raise ValueError("Continue uses the original recovery check and page.")
        if row.operation == "library.saved_views.export" and extra:
            raise ValueError("Continue uses the original saved view and CSV destination.")
        if row.operation == "library.decode_verify.audit" and extra:
            raise ValueError("Continue uses the original Full decode check scope and options.")
        if (
            row.operation in {"library.rename.batch.preview", "library.rename.batch.execute"}
            and extra
        ):
            raise ValueError("Continue uses the original Rename scope and copy choice.")
        if row.operation == "library.tempo_key.batch.execute" and extra:
            raise ValueError("Continue uses the original BPM and key confirmation and tracks.")
        if row.operation == "library.mood.batch.execute" and extra:
            raise ValueError("Continue uses the original mood confirmation and songs.")
        if row.operation in {"library.mood.batch.undo", "library.tempo_key.batch.undo"} and extra:
            raise ValueError("Continue undoes the songs originally chosen.")
        if row.operation == "audio.repair_files.undo" and extra:
            raise ValueError("Continue undoes the repairs originally chosen.")
        if (
            row.operation
            in {
                "library.tags.batch.preview",
                "library.tags.batch.apply",
                "library.tags.release.preview",
            }
            and extra
        ):
            raise ValueError("Continue uses the original tag edit, tracks and confirmation.")
        if row.operation == "library.full_auto.album_undo.execute" and extra:
            raise ValueError("Continue uses the original album Undo group and confirmation.")
        if row.operation == "review.stopped_batch_undo.execute" and extra:
            raise ValueError("Continue uses the original group of files and confirmation.")
        if row.operation == "artwork.cover_only_batch.execute" and extra:
            raise ValueError("Continue uses the original cover plans and settings.")
        if row.operation == "library.duplicates.remove.batches.execute" and extra:
            raise ValueError("Continue uses the original duplicate removal plan and confirmation.")
        if is_stage_clear and set(extra) - {"confirmation_id"}:
            raise ValueError(
                "Continue keeps the original folder scope and Recycle Bin destination."
            )
        if row.stop_reason == batch_failures.THRESHOLD and set(extra) - (
            {"confirmation_id"} if row.operation == "library.recovery.restore.execute" else set()
        ):
            from beatneat.ui.messages_write_safety import FILE_SCOPE

            raise ValueError(FILE_SCOPE())
        if row.stop_reason == GATE_FAILED and extra.get("continue_after_gate") is not True:
            # 0.7.94 (part A, P1): the job would stop at its gate again.
            raise ValueError(
                f"Operation run {run_id} stopped at its pilot gate. Open the run to see "
                "the failures. To write the rest, explicitly accept the pilot result and continue."
            )
        if spec.resume in {"remaining_new_confirmation", "all_new_confirmation"}:
            confirmation = extra.get("confirmation_id")
            if not isinstance(confirmation, str) or not confirmation.strip():
                raise ValueError(
                    f"Create a fresh preview for {run_kind(row.operation).done_title}. Open "
                    f"the run to see the {len(remaining)} files left, then confirm the new "
                    "preview to continue."
                )
        arguments.update(extra)
        if problem := self._continue_problem(row.operation, arguments):
            raise ValueError(problem)
        if status == "interrupted" or failed_measurement:
            # A desktop can discover a dead run without performing server startup recovery.
            # Record the observed interruption before the successor reads its checkpoints.
            if (
                row.operation in _CHECKPOINT_ONLY_RUNS
                and row.status in ACTIVE_STATUSES
                and not self._write(lambda repo: repo.persist_interrupted_checkpoint(row))
            ):
                existing = self._read(lambda repository: repository.continuation_of(row))
                if existing is not None:
                    return self._claimed(existing, cancel=False)
                raise ValueError("The measurement run changed. Open its status and try again.")
            try:
                document = self.submit(
                    row.operation,
                    arguments,
                    transport=row.transport,
                    resumed_from=run_id,
                    continued_by_person=by_person,
                    checkpoint=(
                        _interrupted_decode_position(row)
                        if spec_of(row.operation).hooks == "decode_verify"
                        else checkpoint_of(row.operation, row.result)
                    ),
                )
            except _AlreadyContinued as claimed:
                # 0.8.61: another Continue (or a Cancel) claimed it first, in the database.
                if claimed.successor is None:
                    raise ValueError(
                        f"Operation run {run_id} changed while it was being continued. Try again."
                    ) from None
                return self._claimed(claimed.successor, cancel=False)
            return _answer(document, "continued")
        return _answer(
            self._resume_paused(
                row,
                arguments,
                remaining,
                items,
                continued_by_person=by_person,
                automatic=automatic,
                after_outage=after_outage,
                stop_reasons=eligible if stop_reasons is not None else None,
            ),
            "continued",
        )

    def _resume_paused(
        self,
        row: RunRow,
        arguments: dict[str, Any],
        remaining: list[int],
        items: list[ItemRow],
        *,
        continued_by_person: bool,
        automatic: bool = False,
        after_outage: bool = False,
        stop_reasons: Collection[str | None] | None = None,
    ) -> dict[str, Any]:
        segment = row.segment + 1
        spec = spec_of(row.operation)
        item_values = [item.item for item in items]
        # The paused segment's result moves into its record; the new segment starts empty
        # (0.8.59: but for the saved position of an operation with checkpoint hooks, which it
        # is handed again and keeps in its result while it runs).
        checkpoint = checkpoint_of(row.operation, row.result)
        segments = list(row.segments)
        if segments and isinstance(segments[-1], dict):
            segments[-1] = {**segments[-1], "result": public_result(row.operation, row.result)}
            if automatic:
                # 0.7.92: resumed by the restarted server (operation_runs_resume_after_restart).
                segments[-1]["resumed_after_restart"] = True
            if after_outage:
                # 0.7.93: resumed once its volumes answered (operation_runs_resume_after_outage).
                segments[-1]["resumed_after_outage"] = True
        wanted = set(remaining)
        carried = _carried_progress(segments)
        # 0.8.61: a run that continues an interrupted one still names it after its own pause,
        # so that interrupted run is never continued a second time.
        previous = row.progress.get("resumed_from") if isinstance(row.progress, dict) else None
        state = _RunState(
            run_id=row.run_id,
            operation=row.operation,
            spec=spec,
            lane=row.lane,
            transport=row.transport,
            arguments=arguments,
            items=item_values,
            segment=segment,
            submitted_at=row.submitted_at,
            status="queued",
            started_at=row.started_at,
            segments=segments,
            resumed_from=previous if isinstance(previous, str) else None,
            continued_by_person=continued_by_person,
            item_states=[
                _Item(
                    state="pending" if index in wanted else item.state,
                    stage=item.stage,
                    outcome=item.outcome,
                    detail=item.detail,
                )
                for index, item in enumerate(items)
            ],
            foreground=not self.background,
            clock=self._clock,
            carried_seconds=carried[0],
            carried_done=carried[1],
            carried_total=carried[2],
            carried_unit=carried[3],
            checkpoint=checkpoint,
            writer=self._current_writer(),
        )
        try:
            state.activity_id = self._activity.begin(
                row.operation, transport=row.transport, arguments=arguments, run_id=row.run_id
            )
            state.status = "running"
            state.started_monotonic = self._clock()
        except LaneUnavailableError as error:
            state.waiting_for = error.document()
        progress = state.progress_document()
        status = state.status

        def write(repository: OperationRunRepository) -> None:
            # 0.7.92: claim the paused segment first, so two resumes (an operator's and the
            # restarted server's) never both run it; the loser is refused and changes nothing.
            # T1013d: a schedule's claim also names the stop reasons it may continue.
            if not repository.claim_paused(
                row.run_id, segment=row.segment, stop_reasons=stop_reasons
            ):
                if stop_reasons is not None:
                    raise ValueError(_moved_on(row.run_id, None, row.segment))
                raise ValueError(
                    f"Operation run {row.run_id} is no longer paused. Open the run to see "
                    "whether it was resumed or cancelled."
                )
            repository.update(
                row.run_id,
                status="queued",
                segment=segment,
                arguments=arguments,
                control=None,
                stop_reason=None,
                owner=self.owner,
                owner_process_id=os.getpid(),
                progress=progress,
                segments=segments,
                result=None if checkpoint is None else {CHECKPOINT_KEY: checkpoint},
            )
            repository.reset_items(row.run_id, remaining, segment=segment)
            if status == "running":
                repository.update(row.run_id, status="running")

        try:
            self._write(write)
        except BaseException:
            if state.activity_id is not None:
                self._activity.end(state.activity_id, outcome="failed")
            raise
        with self._lock:
            self._local_pauses.pop(row.run_id, None)
            self._states[row.run_id] = state
        self._ensure_flusher()
        if self.background:
            threading.Thread(
                target=self._execute,
                args=(state,),
                name=f"mp3-cleaner-run-{row.run_id[:8]}",
                daemon=True,
            ).start()
            return self.document(row.run_id)
        self._execute(state)
        return self.document(row.run_id, items_limit=DEFAULT_ITEMS_PAGE)

    def reconcile_stale_runs(self, run_ids: Collection[str]) -> list[str]:
        """0.8.64 review (T1013d to T1013f): the writer (a schedule's look) takes for interrupted
        the runs of ``run_ids`` whose owner no longer runs them and whose work has settled
        (``automation/run_owners``: owned by a process here that is gone or whose number is
        reused, or by a writer lease that is not the current one and not written for longer
        than a lease lasts, or, on this computer, since the current acquisition). Settled holds
        because a former writer's commits are fenced to its own lease (T1013f: its checkpoints
        and the run's progress and end), so nothing more of it lands. Only while this process
        holds the writer lease: decided, then checked again inside the write's own transaction,
        which first takes the write lock and finds the lease still this process's
        (:meth:`_holds_writer`). Checkpoint-only runs only (a measurement: its next run carries
        on from its checkpoints); a Pause of the user's it never reached is kept. Returns the
        runs marked."""

        marked: list[str] = []
        for run_id in run_ids:
            row = self._row(run_id)
            if (
                row is None
                or row.status not in ACTIVE_STATUSES
                or row.owner == self.owner
                or row.operation not in _CHECKPOINT_ONLY_RUNS
                or self._live(run_id) is not None
            ):
                continue
            lease = self._read(lambda repository: repository.lease_row())
            if not run_owners.owner_gone(
                row.owner,
                row.owner_process_id,
                row.updated_at,
                writer=_writer_of(row),
                lease=lease,
                process_exists=self._process_exists,
            ):
                continue
            with self.fenced():
                try:
                    if self._write(partial(self._interrupt_if_gone, row=row)):
                        marked.append(run_id)
                except NotWriterError:
                    break
        return marked

    def _interrupt_if_gone(self, repository: OperationRunRepository, *, row: RunRow) -> bool:
        """The run unchanged since ``row`` and, with the lease row read in this transaction,
        still recoverable: marked interrupted (its CAS on the observed row)."""

        if not run_owners.recoverable(
            row.owner,
            row.owner_process_id,
            row.updated_at,
            writer=_writer_of(row),
            lease=repository.lease_row(),
            process_exists=self._process_exists,
        ):
            return False
        return bool(repository.persist_interrupted_checkpoint(row))

    def _user_hold_note(self, run_id: str) -> str | None:
        """T1013e: what Activity says of a paused run its schedule leaves to the user, read from
        the run itself (a Pause of the user's that came late included)."""

        state = self._live(run_id)
        if state is not None:
            with state.lock:
                status, reason, arguments = state.status, state.stop_reason, state.arguments
        else:
            row = self._row(run_id)
            if row is None:
                return None
            status, reason, arguments = row.status, row.stop_reason, row.arguments
        if status != "paused" or reason != _PAUSE_REASON[USER_PAUSE_ORIGIN]:
            return None
        return USER_PAUSE_NOTES.get(str(arguments.get(SCHEDULED_BY)))

    def successor(self, run_id: str) -> str | None:
        """Find the recorded Continue or Cancel of an interrupted run or failed measurement."""

        row = self._row(run_id)
        if row is None or (
            self._effective_status(row)[0] != "interrupted" and not _failed_measurement(row)
        ):
            return None
        found = self._read(lambda repository: repository.continuation_of(row))
        return None if found is None else str(found[0])

    # ---- reads -----------------------------------------------------------------------------------
    def wait(self, run_id: str, wait_seconds: float) -> None:
        """Wait up to ``wait_seconds`` for the run to change status or finish."""

        deadline = self._clock() + min(MAX_WAIT_SECONDS, max(0.0, float(wait_seconds)))
        state = self._live(run_id)
        if state is not None:
            with state.lock:
                initial = state.status
                while state.status == initial and state.status not in TERMINAL_STATUSES:
                    remaining = deadline - self._clock()
                    if remaining <= 0:
                        return
                    state.changed.wait(timeout=min(remaining, 1.0))
            return
        row = self._require_row(run_id)
        initial_status = self._effective_status(row)[0]
        while self._clock() < deadline and initial_status not in TERMINAL_STATUSES:
            time.sleep(min(1.0, max(0.0, deadline - self._clock())))
            current = self._row(run_id)
            if current is None or self._effective_status(current)[0] != initial_status:
                return

    def document(
        self,
        run_id: str,
        *,
        items_offset: int = 0,
        items_limit: int = DEFAULT_ITEMS_PAGE,
        include_result: bool = True,
    ) -> dict[str, Any]:
        """``operations.runs.get``: the run, a page of its items and its result."""

        if int(items_offset) < 0:
            raise ValueError("items_offset must not be negative.")
        if not 0 <= int(items_limit) <= MAX_ITEMS_PAGE:
            raise ValueError(f"items_limit must be between 0 and {MAX_ITEMS_PAGE}.")
        state = self._live(run_id)
        if state is not None:
            with state.lock:
                return self._state_document(
                    state, int(items_offset), int(items_limit), include_result
                )
        row = self._require_row(run_id)
        items, counts = self._read(
            lambda repository: (
                repository.items(run_id, offset=int(items_offset), limit=int(items_limit)),
                repository.item_counts(run_id),
            )
        )
        return self._row_document(
            row,
            [item.document() for item in items],
            counts,
            int(items_offset),
            int(items_limit),
            include_result,
        )

    def _controls(
        self,
        operation: str,
        status: str,
        transport: str | None = None,
        *,
        error: Mapping[str, Any] | None = None,
        before_write: bool = False,
    ) -> dict[str, Any]:
        spec = spec_of(operation)
        between = spec.stop == "between_items"
        resume = (
            (
                status in {"paused", "interrupted"}
                or (
                    status == "failed"
                    and operation in CONTINUABLE_MEASUREMENTS
                    and not measurement_restart_message(error)
                )
            )
            and spec.resume is not None
            and (status != "interrupted" or operation != "library.leveling.execute")
            # 0.8.62: a browser Apply continues only in its browser Review session, under its
            # original consent (:meth:`resume` refuses it); one that needs a new confirmation is
            # previewed again in desktop Review. Pause and Cancel are the shared ones.
            and transport != BROWSER_APPLY
        )
        return {
            "stops": spec.stop,
            # 0.8.22: the user-facing words for the controls, and why a run that can stop
            # only before it starts cannot stop part-way. 0.8.61: Pause, Continue and Cancel.
            "labels": dict(CONTROL_LABELS),
            "note": stop_note(operation),
            # 0.8.61: Cancel ends the run and discards its saved position: a queued or paused
            # run at once, a running one at its next safe point, an interrupted one (that can
            # continue) by a cancelled record.
            "cancel": (
                status in {"queued", "paused"}
                or (status == "running" and (between or before_write))
                or (
                    status == "interrupted"
                    # 0.8.62: an interrupted browser Apply can be cancelled too (it then never
                    # continues under its consent), a single-track one included.
                    and (spec.resume is not None or transport == BROWSER_APPLY)
                )
            ),
            "pause": status == "queued" or (status == "running" and between),
            "resume": resume,
            # 0.8.61: the UI's word for resume.
            "continue": resume,
            "resume_runs": spec.resume,
            "resume_needs": (
                "confirmation_id"
                if spec.resume in {"remaining_new_confirmation", "all_new_confirmation"}
                else None
            ),
            "preview": spec.preview,
        }

    def _state_document(
        self, state: _RunState, offset: int, limit: int, include_result: bool
    ) -> dict[str, Any]:
        document = {
            "run_id": state.run_id,
            "operation": state.operation,
            "lane": state.lane,
            "status": shown_status(state.status, state.stop_reason),
            "transport": state.transport,
            "submitted_at": state.submitted_at,
            "started_at": state.started_at,
            "finished_at": state.finished_at,
            "control": state.control,
            "pause_origin": pause_origin_of(state.control, state.pause_origin),
            "stop_reason": state.stop_reason,
            "paused_at": _paused_at(state.status, state.segments),
            "segment": state.segment,
            "arguments": state.arguments,
            "progress": state.progress_document(),
            "item_count": len(state.items),
            "items_summary": state.counts(),
            "items_offset": offset,
            "items_limit": limit,
            "items": state.item_rows(offset, limit),
            "controls": self._controls(
                state.operation,
                shown_status(state.status, state.stop_reason),
                state.transport,
                error=state.error,
                before_write=state.spec.stop == "before_write"
                and (not state.write_started or state.playlist_parts),
            ),
            "owner": {"this_process": True, "process_id": os.getpid(), "alive": True},
            "persisted": state.persisted,
            "interrupted_reason": None,
        }
        if include_result:
            document["result"] = public_result(state.operation, state.result)
            document["error"] = state.error
            document["segments"] = state.segments
        return document

    def _row_document(
        self,
        row: RunRow,
        items: list[dict[str, Any]],
        counts: Mapping[str, int],
        offset: int,
        limit: int,
        include_result: bool,
    ) -> dict[str, Any]:
        status, reason = self._effective_status(row)
        if status == "interrupted" and row.status == "interrupted":
            reason = row.stop_reason
        document = {
            "run_id": row.run_id,
            "operation": row.operation,
            "lane": row.lane,
            "status": shown_status(status, row.stop_reason),
            "transport": row.transport,
            "submitted_at": row.submitted_at,
            "started_at": row.started_at,
            "finished_at": row.finished_at,
            "control": row.control,
            # T1013d: an interrupted run keeps the user's Pause it never reached.
            "pause_origin": (
                USER_PAUSE_ORIGIN
                if status == "interrupted" and _keeps_users_pause(row)
                else pause_origin_of(row.control, row.pause_origin)
            ),
            "stop_reason": reason if status == "cancelled" and reason else row.stop_reason,
            "paused_at": _paused_at(status, row.segments),
            "segment": row.segment,
            "arguments": row.arguments,
            "progress": row.progress,
            "item_count": row.item_count,
            "items_summary": dict(counts),
            "items_offset": offset,
            "items_limit": limit,
            "items": items,
            "controls": self._controls(
                row.operation,
                shown_status(status, row.stop_reason),
                row.transport,
                error=row.error,
            ),
            "owner": {
                "this_process": row.owner == self.owner,
                "process_id": row.owner_process_id,
                "alive": None if status == row.status else False,
            },
            "persisted": True,
            "interrupted_reason": reason if status == "interrupted" else None,
        }
        if status == "interrupted":
            self._interrupted_progress(document)
        if include_result:
            document["result"] = public_result(row.operation, row.result)
            document["error"] = row.error
            document["segments"] = row.segments
        return document

    def list_runs(
        self,
        *,
        status: str | None = None,
        operation: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        """``operations.runs.list``: the newest runs first, without items and results."""

        if not 1 <= int(limit) <= 500:
            raise ValueError("limit must be between 1 and 500.")
        if int(offset) < 0:
            raise ValueError("offset must not be negative.")
        statuses: list[str] | None = None
        if status is not None:
            statuses = [item.strip() for item in str(status).split(",") if item.strip()]
            unknown = sorted(
                set(statuses) - {*TERMINAL_STATUSES, *ACTIVE_STATUSES, "paused", "active", REFUSED}
            )
            if unknown:
                raise ValueError(f"Unknown run status: {', '.join(unknown)}")
            if "active" in statuses:
                statuses = [item for item in statuses if item != "active"] + [
                    "queued",
                    "running",
                    "paused",
                ]
        rows, total = self._read(
            lambda repository: repository.list_runs(
                statuses=statuses, operation=operation, limit=int(limit), offset=int(offset)
            )
        )
        runs = []
        for row in rows:
            live = self._live(row.run_id)
            if live is not None:
                with live.lock:
                    document = self._state_document(live, 0, 0, include_result=False)
            else:
                document = self._row_document(row, [], {}, 0, 0, include_result=False)
                document["items_summary"] = None
                document["has_result"] = public_result(row.operation, row.result) is not None
                document["error_message"] = None if row.error is None else row.error.get("message")
            document.pop("items", None)
            document.pop("arguments", None)
            runs.append(document)
        return {
            "runs": runs,
            "count": len(runs),
            "total": total,
            "limit": int(limit),
            "offset": int(offset),
            "retention_days": self._retention_days(),
        }
