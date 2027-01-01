"""The full-decode verification audit (0.8.37 part RP): ``library.decode_verify.check``,
``library.decode_verify.audit`` and ``library.decode_verify.findings``.

The integrity audit is structural and bounded; damage inside the frames (bit errors, dropouts, a
FLAC whose audio no longer matches its MD5) was found only for files in duplicate groups, by the
duplicate quality analysis. This audit decodes every Library file from its first frame to its last
(``audio/decode_verify``, the quality analysis's decoder) and judges what it found
(``domain/decode_verify``), so damaged files are found while a good copy still exists in the
mirror folders.

* ``library.decode_verify.check`` verifies the named Library files now and stores their results;
  ``reverify`` ignores a current result. A research operation that only reads files and writes its
  own results (``lanes.CACHE_ONLY_OPERATIONS``), so it runs beside any media write.
* ``library.decode_verify.audit`` verifies the Library: ``mode`` ``missing`` (the default: every
  current file without a current result, so a re-run decodes only new and changed files),
  ``not_verified_since`` (also the files last verified before ``since``, an ISO date) or ``all``
  (every file again); optionally only the named ``paths`` or the files below ``roots``, at most
  ``limit``; ``include_failed`` also takes the files ffmpeg could not decode or that could not be
  checked; ``count_only`` counts. Like ``library.audio_quality.missing`` the run itself is in no
  lane: each chunk of :data:`CHUNK` files is admitted to the research lane as a
  ``library.decode_verify.check`` of exactly its paths. ``decode_verify_workers`` files are decoded
  at once, each in a worker process of the shared pool; after each file on a network share the run
  pauses ``decode_verify_share_pause_ms`` (machine-local pacing, 0 by default). As an operation run
  (``operations.runs.submit``) it reports its position against the counted scope (the percentage
  and the estimated time left), stops between files (Pause and Stop) and Continue selects the files
  still to verify.
* ``library.decode_verify.findings`` (read-only) lists the current Library files by verdict
  (``damaged`` and ``undecodable`` by default) with their findings in plain words, the summary
  (files in scope, verified, by verdict, changed since verified, never verified, the oldest and
  newest verification) and, for a damaged MP3 or FLAC, the ``audio.replace_from_backup.preview``
  that looks for a good copy in the mirror folders. 0.8.64 (review T1008f): it writes nothing. A
  result judged under another sensitivity is shown judged under the chosen one, in memory
  (``rejudged`` says how many); a full decode run saves the new verdicts, so no read puts a file
  on hold.

Nothing here writes media: a file is only read, ffmpeg decodes it to a pipe, and a file that
changes while it is read is not stored. The verdicts follow ``decode_verify_sensitivity``; after
the setting changed, the stored measurements are judged again without a decode. 0.8.64 (review
T1008h): a saved verdict is always judged under the sensitivity chosen when it was saved
(``db/decode_verify_repository``): when another is chosen while a check runs, the judgements made
again and the decodes it saves from then on are judged under the new one (its result names the
sensitivity it saved under), and the stream check alone saves only beside verdicts the new one
judged. Two checks that overlap under different sensitivities cannot leave a verdict of rules no
longer chosen, or clear a hold the chosen rules keep.

0.8.64: a result of the earlier version stays current, except an MP3 whose decode logged
warnings (``DecodeVerifyStore.glitch_recheck_keys``): ``missing`` and ``not_verified_since``
select it again (``glitch_recheck`` counts them), so the stream check (Plays with glitches)
reaches the files of the old encoders without the whole Library being decoded again, and a
named check measures it again rather than reusing it. Likewise an MP3 with CRC mismatch errors
whose checksums were never studied (``crc_recheck_keys``; ``checksum_recheck`` counts them), so
the files whose encoder left the checksums empty stop counting as damaged on those alone.
Earlier Verified WavPack and Matroska results whose headers could not be read also get a
targeted recheck (``duration_recheck_keys``, counted in ``header_recheck``).

A run that failed is no result (``DecodeMeasurement.failed``: ffmpeg missing, not started, stopped
midway, out of time, or the file not read to its end): whatever the mode, it is not stored and never
replaces a result of the same bytes. The file stays to be checked (``not_completed``), or keeps its
earlier result and its due mark (``kept_earlier``); ``failures`` names both. An error in the worker
counts the same. A file that could not be found (``unavailable``) or that changed while it was read
(``changed``) is counted apart. Only what was measured is in ``stored``. A file ffmpeg itself finds
undecodable replaces a result. During a targeted recheck this applies only to Verified and
requires a second matching decode of the same readable file at the Library size and time.
A row an earlier release stored for a file it checked without ffmpeg is no result.

0.8.64 (review T1008j): a file counts as done (``processed``, the progress) once its result is
saved, every :data:`SAVE_BATCH` files, or once it failed or was superseded; a file not saved
because the sensitivity kept changing, or whose decode Cancel cut short, is not done. Continue
chooses again from the saved results, so a file not saved before the pause (or left waiting by
the stream check alone, however many) is taken again; it leaves out the files the run failed on or
that were superseded (``skipped``), so a file that failed is not tried again in the place of one
it has not reached: the next audit selects it. Each decode is saved against what the run saw of
the file just before it read it (``DecodeVerifyStore.observe``; no clock orders two checks): see
``db/decode_verify_repository``. A file changed since the Library scanned it gets no result
(``needs_scan``), and a named check names the scan.

0.8.64 (review T1008k): the header finding a decode is judged with is the one of the Library row
the run saw before its read (``Observed.header_wrong``), and a file an audit chose from the
Library is saved only while it is still there (``library_required``). A named check takes each
file once by its verification key, and answers with the measurement it saved. A file done
(``processed``) is one saved, one whose decode failed or one of which a
newer result came first. A file left unsaved for a cause of its own (not there, unreadable,
changed, needing a scan, scanned again or gone from the Library) is taken again by Continue in up
to :data:`MAX_READ_TRIES` runs (``unread``), then done and ``skipped``. Each saved result carries
the run's key (``run``, :data:`~beatneat.db.decode_verify_repository.RUN_TAG`), and a tracked
run saves its position (``checkpoint``) in the operation run's result in the transaction of each
save, so Continue leaves out what the run saved whatever the clock says, and a run cut off by a
crash goes on from what it saved.

0.8.64 (review T1008l): a result names the latest runs that counted its bytes
(:data:`~beatneat.db.decode_verify_repository.CREDIT_TAG`), kept by every later save of those
bytes, and a file counted because a more cautious or newer result came first is credited too;
Continue (also of mode ``all``) leaves out what the run counted, and only a position without a
run key (an earlier release's) keeps the date rule, whose files are then credited to the run
that goes on. A run that leaves files to read again (under their tries) ends paused
(:data:`READ_AGAIN`, ``read_again``), for Continue. The current results judged with another
header finding than the Library's now are decoded again (``header``,
``DecodeVerifyStore.header_recheck_keys``), and the stream check alone leaves them to it.

0.8.64 (review T1008m): the position saved with a batch counts its credited files too (the
store's ``after_save`` is given the count); a walk refused for a newer decode without a stream
check (``newer_decode``) counts for nothing and is walked again; at most :data:`MAX_SKIPPED`
files' tries are tracked and none gives way to a new file (:func:`_one_more_try`): at that limit
the run pauses (``read_again``) and Continue settles the tracked files first
(:func:`_tracked_first`).

0.8.64 (review T1008n; the coordinator's ruling): the limit is per part. Each Continue checks up
to the run's ``limit`` again (``limit`` in the result; the step says "Continue checks up to N
more files"); the credit, the files left out and the read tries only spare work, so a file
counted before a pause may be read once more. The read tries carried are only those of the files
the part can still choose (a file made current meanwhile, or out of scope, frees its slot). A
walk with no result of its bytes left at all (the file changed while it was walked and a check of
its new bytes saved first) is not counted: ``changed_during_check``
(:data:`~beatneat.db.decode_verify_repository.CHANGED_DURING_CHECK`), walked again in up to
:data:`MAX_READ_TRIES` runs.

0.8.64 (review T1008o): a file counts for a run only while the Library has the bytes it counted
(``DecodeVerifyStore.saved_by``), so Continue checks a file whose bytes changed during the pause.
A run stopped at its limit's boundary with files left past it names Continue in ``next_step``.
The deep check-up is told every file the decode left without a result (``on_failure``), not only
the :data:`MAX_LISTED_FAILURES` its result lists. Files that keep changing between parts may be
taken up again part after part (an accepted limitation); each Continue ends within its limit.

0.8.64 (review T1008p; the coordinator's rulings): before a credit spares a file, Continue checks
the file on disk; a file changed since the run counted it, or one that cannot be found, stays to
do and is read (it fails then with its usual reason). A run's position counts distinct files
(the credits that still apply, and the files left out), never more than its scope. The glitch
check alone tells ``on_file`` each MP3's walk (saved or not), for the deep check-up's accounting.

0.8.64 (review T1008q; the coordinator's rulings): every credit that would make a file count as
current is checked on disk, also one the mode's filter left out (so in every mode a file changed
on disk is read, and needs a scan). The check (:func:`_changed_on_disk`) takes one file at a
time, stops at Pause or Cancel before each, waits at most :data:`STAT_TIMEOUT_SECONDS` for each
(:func:`_stat_within`) and reports its progress. A part after Continue gives the run's totals per
file over all its parts (``run_totals``, ``DecodeVerifyStore.run_totals``), which both desktop
paths show. A run that ends with files changed since the Library scanned them says to scan them
in ``next_step``. :data:`CREDITS_ACROSS_PARTS` switches the credits across parts off (review
T1008r: for testing only, no fallback).

0.8.64 (review T1008r; the coordinator's rulings): the check on disk uses one helper thread at a
time, sees Pause and Cancel within :data:`_STAT_POLL_SECONDS`, and pauses the run with
``share_unavailable`` (``share_not_answering``) when a file does not answer within
:data:`STAT_TIMEOUT_SECONDS`; its progress gives numeric counts. A stream-only Continue checks
the walks the run saved the same way (with the credits on or off): a walk whose file changed on
disk since is walked again first and never counted as current (``run_totals`` leaves it out as
``changed``; a run that ends with one says to scan). ``run_totals`` carries the run's own
denominator, ``in_run``.

0.8.64 (review T1008s; the coordinator's rulings): a helper still blocked on another check is
neither waited for nor joined: a file it cannot check on disk is read normally (only the run's own
check not answering pauses it). ``in_run`` counts every path that entered the run. A stream-only
part names the MP3s it checked that the Library scanned again with other bytes: they need a Full
decode check first (``next_step``).

0.8.64 (``mode`` ``stream_only``): the stream check alone, without a decode, for the MP3 results
that have a whole decode but no stream check (the earlier version's,
``DecodeVerifyStore.stream_check_candidates``). Each file is walked as the full check walks it
after its decode, in ``workers`` worker processes (2 by default, at most the share's read lanes,
``nas_read_lanes``), and what the walk found is recorded beside the decode result: the decode's
verdict and findings stay, and only Plays with glitches (information) or the note that the stream
was checked in part can be added, to the judgement as it was saved (its sensitivity and words:
no other file and no saved verdict is judged again, and a count writes nothing). Review T1008h:
what it saves is judged under the chosen sensitivity, so a file with findings judged under another
waits for the next run of the full check, which judges it again (``waiting_for_full_check``
counts them); it never makes or clears a hold. Nothing is decoded. A file that is not there, is no
plain file, is no longer the scanned one, could not be read or changed while it was read is not
recorded. When the share cannot be reached the run pauses itself with the runner's outage reason
(``source_unreachable``, ``unreachable`` ``roots``: a tracked run is resumed when the share
answers), and the files the outage left unread are not counted as done, so Continue reads them
first. :data:`MAX_UNREAD_IN_A_ROW` files in a row that
could not be read on a share that answers pause it too (``share_unavailable``), for Continue
only, which reads them again (review T1008k: in up to :data:`MAX_READ_TRIES` runs each). Pause,
Continue and Cancel, chunks and the lane are the audit's.

What counts as checked for glitches is only a stream walked whole: ``by_status`` has the others as
``decoded_not_fully_checked``, and ``glitch_recheck`` and ``checksum_recheck`` leave them out
(``recheck_incomplete`` counts them).
"""

from __future__ import annotations

import logging
import math
import os
import threading
import time
from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from functools import partial
from pathlib import Path, PureWindowsPath
from typing import TYPE_CHECKING, Any, Final, overload
from uuid import uuid4

from sqlalchemy import select, text

from beatneat.application.gui_yield import pause_for_gui
from beatneat.application.home_overview import plural
from beatneat.application.parallel_work import WORKER_LOST, ordered_map, read_lanes, read_slot
from beatneat.application.unreadable_files import scan_error_note
from beatneat.audio.decode_verify import (
    check_stream_detached,
    verify_detached,
    with_stream_check,
)
from beatneat.audio.formats import SUPPORTED_MEDIA_SUFFIXES
from beatneat.audio.loudness import LoudnessMeasurement, remember_loudness
from beatneat.audio.mpeg_stream_continuity import StreamContinuity
from beatneat.audio.quality_analysis import resolve_ffmpeg
from beatneat.automation.lanes import LaneUnavailableError
from beatneat.db.decode_verify_repository import (
    CHANGED_DURING_CHECK,
    CREDITED_WHEN_REFUSED,
    DECODED_NOT_FULLY_CHECKED,
    HEADER_CHANGED,
    HEADER_CURRENCY,
    KEPT_MORE_CAUTIOUS,
    LEFT_LIBRARY,
    NEEDS_SCAN,
    NEWER_DECODE,
    NEWER_RESULT,
    NOT_CURRENT,
    OTHER_RULES,
    RESCANNED,
    SENSITIVITY_FREE,
    DecodeVerifyStore,
    Observed,
    SensitivityChanged,
    StoredVerification,
    VerificationEntry,
    current_header_wrong,
    header_wrong_in,
    verification_key,
)
from beatneat.db.inventory_scope import library_sql
from beatneat.db.inventory_selection import InventorySelection, SelectionCancelled
from beatneat.db.left_out_files import (
    UNUSABLE_STATES,
    LeftOut,
    LeftOutFiles,
    left_out_scope,
)
from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import normalize_path
from beatneat.domain.decode_verify import (
    CURRENT_VERSIONS,
    DAMAGE_VERDICTS,
    NO_RESULT,
    VERDICT_LABELS,
    VERDICTS,
    VERIFY_VERSION,
    DecodeMeasurement,
    due_again,
    has_glitches,
    not_fully_checked,
    verdict,
    with_stream_findings,
)

if TYPE_CHECKING:
    from sqlalchemy.orm import Session

    from beatneat.automation.service import AutomationService

CHECK: Final = "library.decode_verify.check"
AUDIT: Final = "library.decode_verify.audit"
FINDINGS: Final = "library.decode_verify.findings"
MODES: Final = ("missing", "not_verified_since", "all", "stream_only")
# 0.8.64: the stream check alone: files read at once by default and at most, and how many files in
# a row that could not be read stop it like a share that cannot be reached.
STREAM_WORKERS: Final = 2
MAX_STREAM_WORKERS: Final = 8
MAX_UNREAD_IN_A_ROW: Final = 8
_NOT_READ: Final = frozenset({"unavailable", "unreadable"})
# 0.8.64: the operation runner's outage reason (automation/runs.SELF_PAUSE_REASONS: a run stored
# paused and resumed when its volume answers), and the stop for files in a row a share that
# answers could not give (paused for Continue only, so no resume reads them again and again).
SOURCE_UNREACHABLE: Final = "source_unreachable"
SHARE_UNAVAILABLE: Final = "share_unavailable"
# Review T1008l: a run that left files to read again (each under MAX_READ_TRIES tries) pauses
# itself with this reason, for Continue only (automation/runs.SELF_PAUSE_REASONS).
READ_AGAIN: Final = "read_again"
# 0.8.64 (review T1008i): why a completed decode has no result: the Library has a newer scan or
# result of the file, or the sensitivity kept changing while it was saved.
SUPERSEDED: Final = "superseded"
NOT_SAVED: Final = "not_saved"
# 0.8.64 (review T1008i): how many times a save refused because another sensitivity was chosen is
# judged again and tried again; and how many walked files left waiting for a judgement made again
# a result lists (``deferred``) so that Continue goes back for them.
MAX_SENSITIVITY_RETRIES: Final = 5
MAX_DEFERRED: Final = 5_000
# 0.8.64 (review T1008j): a run saves (and counts as done) every few files, so the progress moves
# with what is saved; and how many files a paused run lists that Continue does not take again
# (``skipped``: it failed on them, or a newer scan or result came first; the latest are kept,
# and a file past the list is only read again, never skipped).
SAVE_BATCH: Final = 8
MAX_SKIPPED: Final = 10_000
# Review T1008k: how many runs (a run and its Continues) try a file left unsaved for a cause of
# its own (not there, not readable, changed, needing a scan, scanned again meanwhile) before it
# counts as done and is left to the next run: a share or a scan that comes back lets it be read
# again, and a file that never can be is not tried for ever (nor holds a limited run). The run
# keeps the counts of the latest MAX_SKIPPED such files; one past them is only tried again.
MAX_READ_TRIES: Final = 3
# Review T1008q: how long Continue waits for one file on disk to answer when it checks what the
# run counted, and how often that check reports its progress. Review T1008r (the coordinator's
# rulings): a file that does not answer in time pauses the run (``share_unavailable``); the wait
# looks at Pause and Cancel every _STAT_POLL_SECONDS.
STAT_TIMEOUT_SECONDS: Final = 10.0
_STAT_PROGRESS_EVERY: Final = 200
_STAT_POLL_SECONDS: Final = 0.25
# Review T1008q: whether Continue leaves out the files a run counted in its earlier parts (its
# credits). Review T1008r (the coordinator's ruling): for testing only, no fallback: without the
# credits, "Every file again" reads its first files again after each pause.
CREDITS_ACROSS_PARTS: Final = True
# Review T1008k: what a refused save means for the run: the file counts as done (a newer result
# of it came first; review T1008l: the store credits it to the run), or it stays to do and
# Continue takes it again once its cause cleared (a scan, a file back, a setting that holds
# still).
_DONE_WHEN_REFUSED: Final = CREDITED_WHEN_REFUSED
# Review T1008j: why a completed measurement has no result, in words (by the store's reason).
_REFUSED_TEXT: Final[Mapping[str, str]] = {
    NEEDS_SCAN: ("the file changed since the Library last scanned it: scan again, then check it"),
    RESCANNED: "the Library scanned the file again while it was checked",
    LEFT_LIBRARY: "the file left the Library while it was checked",
    KEPT_MORE_CAUTIOUS: "a check that read the file meanwhile found more, and its result is kept",
    NEWER_RESULT: "a newer check of the file saved its result meanwhile",
    NOT_CURRENT: "a full check saved a newer result of the file meanwhile",
    OTHER_RULES: "its decode was judged under another sensitivity",
    HEADER_CHANGED: (
        "the Library's finding about its header length changed since its decode: the next full "
        "check takes it"
    ),
    NEWER_DECODE: (
        "a newer decode of the file was saved meanwhile without a glitch check: Continue walks "
        "it again"
    ),
    CHANGED_DURING_CHECK: (
        "the file changed while it was walked and a check of its new bytes saved first: "
        "Continue walks it again"
    ),
}
NOT_SAVED_TEXT: Final = "the sensitivity kept changing"
WAITING: Final = "waiting_for_full_check"
MAX_ROOTS: Final = 256
MAX_LISTED_FAILURES: Final = 200
MAX_FINDINGS_PAGE: Final = 1_000
CHUNK: Final = 64
LANE_WAIT_SECONDS: Final = 30.0
AUDIO_SUFFIXES: Final = SUPPORTED_MEDIA_SUFFIXES | {".m4p", ".oga", ".wav"}
REPLACEABLE_SUFFIXES: Final = frozenset({".mp3", ".flac"})
_QUERY_CHUNK: Final = 500
_UNAVAILABLE: Final = ("unavailable", "missing", "error")
# 0.8.64: why a file has no measurement though the check itself did not fail (audio/decode_verify).
_GONE: Final = "unavailable"
_CHANGED: Final = "changed_during_verification"
_LOGGER = logging.getLogger(__name__)

# One verified file: (path, measurement, the size and modification time it was measured on, why
# it is not stored: unavailable, not_processed, changed_during_verification or an error).
Verified = tuple[str, DecodeMeasurement | None, tuple[int, int] | None, str | None]


def _stat_identity(path: str) -> tuple[int, int] | None:
    try:
        info = os.stat(path)
    except OSError:
        return None
    return int(info.st_size), int(info.st_mtime_ns)


# Review T1008r: the helper thread of the latest check on disk. At most one is ever alive in the
# process. Review T1008s (the coordinator's ruling): while one is still blocked (another run's
# check, or an earlier file's), no other is started and the file is read normally instead.
_STAT_GUARD = threading.Lock()
_STAT_HELPER: list[threading.Thread] = []
# Review T1008r: how a check on disk ended (_stat_within); review T1008s: or that the helper was
# still busy with another check (_BUSY: the file is not checked on disk).
_ANSWERED: Final = "answered"
_STOPPED: Final = "stopped"
_NOT_ANSWERING: Final = "not_answering"
_BUSY: Final = "busy"


def _helper_wait(helper: threading.Thread, deadline: float, cancelled: Callable[[], bool]) -> str:
    """Review T1008r: wait for ``helper`` until ``deadline``, looking at Pause and Cancel every
    :data:`_STAT_POLL_SECONDS`: :data:`_ANSWERED`, :data:`_STOPPED` or :data:`_NOT_ANSWERING`."""

    while True:
        left = deadline - time.monotonic()
        if left > 0:
            helper.join(min(_STAT_POLL_SECONDS, left))
        if not helper.is_alive():
            return _ANSWERED
        if cancelled():
            return _STOPPED
        if left <= 0:
            return _NOT_ANSWERING


def _stat_within(
    path: str, timeout: float, cancelled: Callable[[], bool] = lambda: False
) -> tuple[str, tuple[int, int] | None]:
    """Review T1008q: :func:`_stat_identity` of ``path`` on a helper thread, so a share that does
    not answer cannot hold the run. Review T1008r (the coordinator's rulings): one helper at a
    time, Pause and Cancel seen every :data:`_STAT_POLL_SECONDS`, and at most ``timeout`` seconds:
    how it ended (:data:`_ANSWERED`, :data:`_STOPPED`, :data:`_NOT_ANSWERING`) and the size and
    modification time (None unless answered, or for a file not found). Review T1008s: a helper
    still blocked on an earlier check (another run's, or another file's) is neither waited for
    nor joined by a second one: :data:`_BUSY` at once, and the caller reads the file normally
    (the read checks it); only this check's own time running out is :data:`_NOT_ANSWERING`."""

    answer: list[tuple[int, int] | None] = []
    with _STAT_GUARD:
        if any(helper.is_alive() for helper in _STAT_HELPER):
            return _BUSY, None
        helper = threading.Thread(
            target=lambda: answer.append(_stat_identity(path)),
            name="decode-verify-stat",
            daemon=True,
        )
        _STAT_HELPER[:] = [helper]
        helper.start()
    ended = _helper_wait(helper, time.monotonic() + timeout, cancelled)
    return ended, (answer[0] if answer and ended == _ANSWERED else None)


# 0.8.65 review: the walk helper of each file or share (``_walk_key``) that may still run: at
# most one, as for the check on disk. A Pause leaves a held walk behind; the next walk there waits
# for it (seeing Pause and Cancel) instead of starting another beside it.
_WALK_GUARD = threading.Lock()
_WALK_HELPERS: dict[str, threading.Thread] = {}


def _walk_key(path: str) -> str:
    """The share or drive of ``path`` on Windows (a network share, or a drive letter), or the
    file itself where there is none (POSIX)."""

    return (os.path.splitdrive(path)[0] or path).casefold()


def _walk_within(
    item: tuple[str, int, int], cancelled: Callable[[], bool]
) -> tuple[str, Any, int, str | None] | None:
    """0.8.65: one MP3's stream check (:func:`check_stream_detached`) on a helper thread, so that
    Pause and Cancel are seen every :data:`_STAT_POLL_SECONDS` while a share that stopped
    answering holds its open or one of its reads; None once they are. The helper is then left to
    end by itself (it is a daemon), and what it finds is dropped. The walk is not timed: a large
    file on a slow share takes as long as it takes. Before, Pause and Cancel acted only once
    that file call returned.

    0.8.65 review: at most one helper per file or share. While one a Pause left behind still
    runs there, the next walk waits for it first; before, each Pause and Continue left one more
    held walk with the file open."""

    answer: list[tuple[str, Any, int, str | None]] = []
    failure: list[Exception] = []
    stopped = threading.Event()

    def walk() -> None:
        try:
            # The helper owns the slot, including while a paused read drains.
            # Holding it on the waiting thread deadlocks a one-lane share.
            with read_slot(stopped.is_set) as acquired:
                if acquired and not stopped.is_set():
                    answer.append(check_stream_detached(*item))
        except Exception as error:  # raised in the run, as when the walk ran there
            failure.append(error)

    key = _walk_key(item[0])
    while True:
        with _WALK_GUARD:
            earlier = _WALK_HELPERS.get(key)
            if earlier is None or not earlier.is_alive():
                for done in [
                    name for name, thread in _WALK_HELPERS.items() if not thread.is_alive()
                ]:
                    del _WALK_HELPERS[done]
                helper = threading.Thread(target=walk, name="decode-verify-walk", daemon=True)
                _WALK_HELPERS[key] = helper
                helper.start()
                break
        if _helper_wait(earlier, math.inf, cancelled) == _STOPPED:
            return None
    if _helper_wait(helper, math.inf, cancelled) == _STOPPED:
        stopped.set()
        return None
    if failure:
        raise failure[0]
    return answer[0]


def _changed_on_disk(
    files: Sequence[_File],
    cancelled: Callable[[], bool],
    progress: Callable[[int, int, str], None] | None,
) -> tuple[frozenset[str], frozenset[str], str | None]:
    """Review T1008p/T1008q (the coordinator's rulings): of the files a run counted, those whose
    file on disk is no longer the bytes the Library recorded (changed or not found), one file at
    a time, with its numeric progress (review T1008r). And why it stopped early, if it did:
    ``cancelled`` (Pause or Cancel, also while a file is checked) or, review T1008r,
    :data:`SHARE_UNAVAILABLE` (a file did not answer within :data:`STAT_TIMEOUT_SECONDS`: the
    share is taken as unavailable and the run pauses). The files not checked then are not read
    in this part. Review T1008s: and those it could not check because the helper was busy with
    another check (:data:`_BUSY`): no credit spares them, and they are read normally."""

    changed: set[str] = set()
    unchecked: set[str] = set()
    total = len(files)
    for index, file in enumerate(files):
        if cancelled():
            return frozenset(changed), frozenset(unchecked), "cancelled"
        if progress is not None and index % _STAT_PROGRESS_EVERY == 0:
            progress(
                index,
                total,
                f"Checking the files this run counted on disk: {index:,} of {total:,}.",
            )
        ended, identity = _stat_within(file.path, STAT_TIMEOUT_SECONDS, cancelled)
        if ended == _BUSY:
            unchecked.add(verification_key(file.path))
            continue
        if ended == _STOPPED:
            return frozenset(changed), frozenset(unchecked), "cancelled"
        if ended == _NOT_ANSWERING:
            return frozenset(changed), frozenset(unchecked), SHARE_UNAVAILABLE
        if identity != (file.size_bytes, file.modified_time_ns):
            changed.add(verification_key(file.path))
    return frozenset(changed), frozenset(unchecked), None


def _not_answering_step(limit: int | None) -> str:
    """Review T1008r: what a run paused because a file on disk did not answer says to do."""

    return (
        _with_limit(
            f"A file on the share did not answer within {STAT_TIMEOUT_SECONDS:g} seconds while the "
            "run checked the files it counted on disk: Continue when the share answers.",
            limit,
        )
        or ""
    )


# The integrity audit found the file's header length wrong (``duration_header_wrong``).
_header_wrong = header_wrong_in

# 0.8.64: the inventory columns that say whether the saved audit is today's, besides the findings
# (``domain/audit_currency.CURRENCY_FIELDS``), in the order ``_inventory`` selects them. Review
# T1008s: and :func:`_current_header_wrong`, the header finding from today's audit only (a
# finding of an older audit version is no hint): the store's one rule, which observing a Library
# row, comparing at a save and finding a header recheck use too.
_CURRENCY: Final = HEADER_CURRENCY
_current_header_wrong = current_header_wrong


def _since(value: str | None) -> str | None:
    """An ISO date or date-time as the UTC text ``verified_at`` is compared with."""

    if value is None:
        return None
    try:
        moment = datetime.fromisoformat(str(value).strip())
    except ValueError as error:
        raise ValueError("since is an ISO date such as 2026-11-01.") from error
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return moment.astimezone(UTC).isoformat()


@dataclass(frozen=True, slots=True)
class _File:
    """One Library file to verify: its path, whether its header length is known wrong, and the
    size and modification time the scan recorded."""

    path: str
    header_wrong: bool
    size_bytes: int
    modified_time_ns: int
    # The stored result: (size, modification time, version, verdict, verified at), or None.
    stored: tuple[int, int, str, str, str] | None = None

    def result_of(self, identity: tuple[int, int] | None) -> str | None:
        """0.8.64: the verdict of the stored result when it is one about these bytes, or None."""

        if self.stored is None or identity != self.stored[:2]:
            return None
        version, status = self.stored[2:4]
        return status if version in CURRENT_VERSIONS and status != NO_RESULT else None


class _NetworkPacer:
    """Pauses after each file read from a network share (``decode_verify_share_pause_ms``)."""

    def __init__(self, pause_ms: int, sleep: Callable[[float], None] = time.sleep) -> None:
        self._seconds = max(0, int(pause_ms)) / 1000.0
        self._sleep = sleep
        self._drives: dict[str, bool] = {}
        self.paused_seconds = 0.0

    def _network(self, path: str) -> bool:
        drive = PureWindowsPath(path).drive.casefold()
        if drive not in self._drives:
            from beatneat.application.duplicate_recycle import is_network_path

            try:
                self._drives[drive] = is_network_path(Path(path))
            except OSError:
                self._drives[drive] = False
        return self._drives[drive]

    def after(self, path: str) -> None:
        if self._seconds and self._network(path):
            self._sleep(self._seconds)
            self.paused_seconds += self._seconds


# Review T1008t: how the read-only decode view marks a saved result that awaits a header recheck.
_HEADER_RECHECK: Final[dict[str, Any]] = {
    "header_recheck": True,
    "header_recheck_note": (
        "Judged with an earlier header finding than the integrity audit's now: the next Full "
        "decode check or Verify measures it again."
    ),
}
_DURATION_RECHECK: Final[dict[str, Any]] = {
    "header_recheck": True,
    "header_recheck_note": (
        "The earlier check could not read the header. The next Full decode check or Verify "
        "will check the playing time again."
    ),
}


def _share_reachable(path: str) -> bool:
    """0.8.64: whether the drive or share of ``path`` answers (its root can be listed)."""

    anchor = Path(path).anchor
    try:
        os.stat(anchor or os.path.dirname(path) or ".")
    except OSError:
        return False
    return True


def _stream_item(item: tuple[str, int, int]) -> tuple[str, Any, int, str | None]:
    """One stream check in a worker process (a module-level function, so it pickles)."""

    return check_stream_detached(*item)


def _judged_under(
    entries: Sequence[VerificationEntry], sensitivity: str
) -> list[VerificationEntry]:
    """Review T1008h: ``entries`` judged again under ``sensitivity`` (from their measurements)."""

    return [
        replace(
            entry,
            judgement=verdict(entry.measurement, sensitivity, header_wrong=entry.header_wrong),
            rules=sensitivity,
        )
        for entry in entries
    ]


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _run_of(continuation: DecodeAuditContinuation | None, run_key: str | None) -> str:
    """Review T1008k: the key a run's saved results carry: its continuation's (the same run
    going on), else the one given, else a new one."""

    if continuation is not None and continuation.run:
        return continuation.run
    return run_key or uuid4().hex


def _read_again_step(count: int, scan: int, noun: str) -> str:
    """Review T1008l: what a run paused for files to read again says to do."""

    them = "it" if count == 1 else "them"
    step = (
        f"{count:,} {noun}{'' if count == 1 else 's'} couldn't be checked yet; Continue tries "
        f"{them} again."
    )
    if scan:
        step += (
            f" {scan:,} of them changed since the Library scanned {them}: scan the Library first."
            if count != 1
            else " It changed since the Library scanned it: scan the Library first."
        )
    return step


def _has_findings(outcomes: Mapping[str, int]) -> bool:
    """Review T1008q: whether a run saved a verdict the findings list shows by default."""

    return bool(outcomes.get("damaged") or outcomes.get("undecodable"))


def _scan_step(count: int, findings: bool) -> str:
    """Review T1008q: what a run that ended with files changed since the Library scanned them
    says to do (and where its findings are)."""

    noun, them = ("file", "it") if count == 1 else ("files", "them")
    step = (
        f"{count:,} {noun} changed since the Library scanned {them}: scan the Library, then "
        f"check {them} again."
    )
    return f"{step} {FINDINGS} lists what the decode found." if findings else step


def _run_totals(
    store: DecodeVerifyStore,
    run: str,
    *,
    leave_out: frozenset[str],
    taken: Iterable[str],
    walks: bool = False,
    unchecked: frozenset[str] = frozenset(),
) -> dict[str, Any]:
    """Review T1008q/T1008r: the run's totals per file (``DecodeVerifyStore.run_totals``, without
    the files in ``leave_out``, whose file on disk changed since the run counted them) and their
    own denominator, ``in_run``: the files of the run over all its parts. Review T1008s: every
    path that entered it: each file a saved result names it for (whatever the file's bytes are
    now), and those of ``taken`` (this part's selection and the files it left out). Review T1008t:
    ``unchecked``, the files it counted that this part could neither check on disk nor read
    again (the helper was busy, then the limit, a Cancel or a failed read came first): counted
    apart, never as checked."""

    totals = store.run_totals(run, walks=walks, leave_out=leave_out, unchecked=unchecked)
    entered = store.saved_by(run, current=False) | set(taken)
    known = int(totals["files"]) + int(totals["changed"]) + int(totals.get("unchecked") or 0)
    totals["in_run"] = max(known, len(entered))
    return totals


def _unchecked_step(count: int, noun: str) -> str:
    """Review T1008t: what a run says of the files it counted before that this part could not
    check again (on disk or by a read): they are not counted as checked until a later part or
    check takes them."""

    plural_noun, they, are = (noun, "it", "is") if count == 1 else (f"{noun}s", "they", "are")
    return (
        f"{count:,} {plural_noun} this run counted before could not be checked again, so {they} "
        f"{are} not counted as checked yet."
    )


def _with_unchecked(step: str | None, count: int, noun: str) -> str | None:
    """Review T1008t: ``step`` with the sentence for the ``count`` files the run counted before
    and could not check again (``step`` alone without any)."""

    return _with_sentence(step, _unchecked_step(count, noun)) if count else step


def _with_sentence(step: str | None, sentence: str) -> str:
    """Review T1008s/T1008t: ``step`` with one more sentence (the sentence alone without one)."""

    return f"{step} {sentence}" if step else sentence


def _redecode_step(count: int) -> str:
    """Review T1008s: what the glitch check alone says of the MP3s it checked that the Library
    scanned again with other bytes since: no decode of their bytes now, so the Full decode check
    comes first."""

    noun, them, needs = ("MP3", "it", "needs") if count == 1 else ("MP3s", "them", "need")
    return (
        f"{count:,} {noun} changed since this run checked {them} and {needs} a Full decode check "
        "first."
    )


def _continue_limit_text(limit: int | None) -> str:
    """Review T1008n (the coordinator's ruling): what a limited run that can go on adds to its
    step: each Continue checks up to the run's limit again ("" without a limit)."""

    if limit is None:
        return ""
    return f"Continue checks up to {limit:,} more file{'' if limit == 1 else 's'}."


def _with_limit(step: str | None, limit: int | None) -> str | None:
    """Review T1008n: ``step`` with :func:`_continue_limit_text` (a run that can go on)."""

    more = _continue_limit_text(limit)
    return step if step is None or not more else f"{step} {more}"


def _one_more_try(tries: dict[str, int], key: str) -> bool | None:
    """Review T1008k: count one more run's try of a file left unsaved for a cause of its own;
    whether it is now done (tried :data:`MAX_READ_TRIES` times). Review T1008m: at most
    :data:`MAX_SKIPPED` files are tracked, and a count still short of its tries never gives way
    to a new file (only a settled one does): None when there is no room, so the run stops taking
    new files and settles those it tracks first (:func:`_tracked_first`)."""

    if key not in tries and len(tries) >= MAX_SKIPPED:
        settled = next((known for known, count in tries.items() if count >= MAX_READ_TRIES), None)
        if settled is None:
            return None
        del tries[settled]
    tries[key] = tries.get(key, 0) + 1
    return tries[key] >= MAX_READ_TRIES


def _tracked_first(keys: Sequence[str], tries: Mapping[str, int]) -> list[int]:
    """Review T1008m: the order Continue takes ``keys`` in (their indexes): the files whose tries
    are not settled yet first, then the others, each in their own order."""

    open_ = [index for index, key in enumerate(keys) if 0 < tries.get(key, 0) < MAX_READ_TRIES]
    taken = set(open_)
    return [*open_, *(index for index in range(len(keys)) if index not in taken)]


def _retry_after_change(retries: int, cancelled: Callable[[], bool]) -> bool:
    """Review T1008i: whether a save the store refused ``retries`` times, another sensitivity
    being chosen, is judged again and tried again: at most :data:`MAX_SENSITIVITY_RETRIES` times,
    and after Cancel or Pause once (what was measured is kept when the setting holds still)."""

    return retries <= MAX_SENSITIVITY_RETRIES and (retries == 1 or not cancelled())


def _put_judged(
    store: DecodeVerifyStore,
    entries: list[VerificationEntry],
    sensitivity: str,
    cancelled: Callable[[], bool],
) -> tuple[list[VerificationEntry], str, bool]:
    """Review T1008h: save decode results judged under ``sensitivity``; when another sensitivity
    was chosen meanwhile the store saves nothing (``SensitivityChanged``), so they are judged
    again under the chosen one and saved (review T1008i: within :func:`_retry_after_change`).
    The entries saved (the store leaves out a result whose file has a newer scan or result), the
    sensitivity they were judged under, and whether it gave up (none saved)."""

    retries = 0
    while True:
        try:
            return store.save_results(entries), sensitivity, False
        except SensitivityChanged as changed:
            retries += 1
            sensitivity = changed.active
            if not _retry_after_change(retries, cancelled):
                return [], sensitivity, True
            entries = _judged_under(entries, sensitivity)


# Review T1008i: one walked MP3: its normalized path, path, size, modification time and what the
# walk found.
_Walked = tuple[str, str, int, int, StreamContinuity]


def _stream_entry(
    item: _Walked, stored: StoredVerification | None, sensitivity: str
) -> VerificationEntry | str:
    """Review T1008h: what the stream check alone saves for one walked file under
    ``sensitivity``, the sensitivity chosen, beside ``stored``, its result as saved now (review
    T1008i: read again before each save, so a judgement made again meanwhile is the one kept):
    the decode's verdict with the stream's findings added, when it was judged under the chosen
    sensitivity or no sensitivity changes it (nothing found). Else why nothing is saved:
    ``waiting``, a verdict with findings judged under other rules (the stream check alone never
    judges a decode, so the file waits for the next run to judge it again: :data:`WAITING`), or
    :data:`NOT_CURRENT`, the walked bytes' decode has a stream check now (a full check saved
    meanwhile). Review T1008n: or :data:`CHANGED_DURING_CHECK`, no result of the walked bytes at
    all (the file changed while it was walked and a check of its new bytes saved first): that
    walk settled nothing, and the file is walked again."""

    _key, path, size, mtime, found = item
    if stored is None or not stored.current_for(size, mtime):
        return CHANGED_DURING_CHECK
    if stored.measurement.stream_state is not None:
        return NOT_CURRENT
    if stored.rules != sensitivity and stored.status not in SENSITIVITY_FREE:
        return WAITING
    measurement = with_stream_check(stored.measurement, found)
    judged = with_stream_findings(stored.judgement, measurement)
    return VerificationEntry(
        path, size, mtime, measurement, judged, sensitivity, stored.header_wrong
    )


@dataclass(frozen=True, slots=True)
class DecodeAuditContinuation:
    """The paused run's original start, the files it already processed and (0.8.64) the last of
    them (its normalized path; the files are taken in that order)."""

    started_at: str
    processed: int
    attempted_through: str | None = None
    # Review T1008i: the walked MP3s the stream check alone left waiting for a judgement made
    # again (normalized paths). Review T1008j: information only: Continue chooses again from the
    # saved results, so it takes them once they are judged, however many.
    deferred: tuple[str, ...] = ()
    # Review T1008j: the files the paused run failed on or left to a newer scan or result
    # (normalized paths): Continue does not take them again (the next run does). Review T1008k:
    # only the files whose decode failed for good, or that could not be read too many times.
    skipped: tuple[str, ...] = ()
    # Review T1008k: how many times each file the stream check alone could not read was tried
    # (normalized path, tries), and the run's key: the files it saved carry it, so Continue
    # spends no turn on them (``DecodeVerifyStore.saved_by``).
    unread: tuple[tuple[str, int], ...] = ()
    run: str | None = None


class DecodeVerifyRuns:
    """The three operations over one service (see the module)."""

    def __init__(self, service: AutomationService) -> None:
        self._service = service

    def _store(self) -> DecodeVerifyStore:
        return DecodeVerifyStore(self._service.session_factory)

    def _sensitivity(self) -> str:
        return str(self._service._settings().decode_verify_sensitivity)

    def _ffmpeg(self) -> str | None:
        return resolve_ffmpeg(self._service._settings().ffmpeg_executable)

    # -- the selection ----------------------------------------------------------------------

    def due_paths(self) -> list[str]:
        """Review T1008s: every Library path the default count (mode ``missing``) chooses, in
        its order (its count's ``sample`` lists the first 20): the deep check-up names the files
        it did not read from them."""

        files, _unknown, _scan_errors = self._inventory(paths=None, roots=None)
        chosen, _left = self._to_verify(
            files,
            mode="missing",
            since=None,
            include_failed=False,
            recheck=self._store().recheck_reasons(),
            dated=[],
        )
        return [file.path for file in chosen]

    def _inventory(
        self,
        *,
        paths: Sequence[Path] | None,
        roots: Sequence[Path] | None,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> tuple[list[_File], int, int]:
        """The library's files (or exactly ``paths``) below ``roots``, in path order, with
        their scanned size and modification time, whether today's integrity audit found their
        header length wrong (0.8.64: an older audit's finding is no hint), and their stored
        result's identity, verdict and time (one statement joining the results by primary key; no
        result document is parsed); with counts of unknown paths and excluded scan errors."""

        # 0.8.64: and the columns that say whether the saved audit is today's (_CURRENCY).
        select_columns = (
            "SELECT i.path, i.normalized_path, i.status, i.audio_integrity_findings, "
            "i.size_bytes, i.modified_time_ns, v.size_bytes, v.modified_time_ns, "
            "v.verify_version, v.status, v.verified_at, i.audio_integrity_state, "
            "i.audio_integrity_version, i.header_duration_seconds, i.duration_seconds, "
            "i.fingerprint_duration_seconds, i.fingerprint_failure_kind "
            "FROM inventory_records AS i "
            "LEFT JOIN decode_verifications AS v ON v.normalized_path = i.normalized_path"
        )
        scope = InventorySelection(paths, is_cancelled)

        def ordered_rows() -> Iterator[Any]:
            with self._service.session_factory() as session:
                order = " ORDER BY i.normalized_path"
                if scope.keys is None:
                    library, values = ("1", {}) if roots else library_sql(session, "i")
                    query = text(f"{select_columns} WHERE {library}{order}")  # nosec B608
                    for part in session.execute(query, values).partitions(_QUERY_CHUNK):
                        scope.check()
                        yield from part
                    return
                for start in range(0, len(scope.keys), _QUERY_CHUNK):
                    scope.check()
                    chunk = scope.keys[start : start + _QUERY_CHUNK]
                    parameters = {f"k{index}": key for index, key in enumerate(chunk)}
                    placeholders = ", ".join(f":k{index}" for index in range(len(chunk)))
                    for row in session.execute(
                        text(
                            f"{select_columns} WHERE i.normalized_path IN ({placeholders}){order}"  # nosec B608 # fixed SQL, bound keys
                        ),
                        parameters,
                    ):
                        scope.unknown -= 1
                        yield row

        prefixes = [normalize_path(Path(root)).rstrip("\\/") + os.sep for root in roots or ()]
        selected: list[_File] = []
        scan_errors = 0
        for row in ordered_rows():
            path, normalized, status, findings, size, mtime = row[:6]
            if os.path.splitext(str(path))[1].casefold() not in AUDIO_SUFFIXES:
                continue
            if prefixes and not any(str(normalized).startswith(prefix) for prefix in prefixes):
                continue
            if status == "error":
                scan_errors += 1
            if (status or "") in _UNAVAILABLE:
                continue
            stored_size, stored_mtime, version, verdict_value, verified_at = row[6:11]
            selected.append(
                _File(
                    str(path),
                    _current_header_wrong(findings, row[11:]),
                    int(size or 0),
                    int(mtime or 0),
                    stored=(
                        None
                        if stored_size is None
                        else (
                            int(stored_size),
                            int(stored_mtime or 0),
                            str(version),
                            str(verdict_value),
                            str(verified_at),
                        )
                    ),
                )
            )
        return selected, scope.unknown, scan_errors

    def _left_out(
        self, *, paths: Sequence[Path] | None, roots: Sequence[Path] | None
    ) -> LeftOutFiles:
        """0.9.9: the audio files of the same choice that the last scan did not find: the check
        never opens them, so its result names them (``db/left_out_files``)."""

        record = InventoryRecordModel
        named = None if paths is None else {normalize_path(Path(path)) for path in paths}
        folders = [normalize_path(Path(root)).rstrip("\\/") + os.sep for root in roots or ()]
        with self._service.session_factory() as session:
            left_out = LeftOut.of(session)
            whole = named is None and not folders
            scope = left_out_scope(session, folders=left_out.folders) if whole else ()
            for key, status, message in session.execute(
                select(record.normalized_path, record.status, record.error_message).where(
                    record.status.in_(UNUSABLE_STATES), record.status != "error", *scope
                )
            ):
                if (
                    os.path.splitext(key)[1].casefold() in AUDIO_SUFFIXES
                    and (named is None or key in named)
                    and (not folders or any(key.startswith(folder) for folder in folders))
                ):
                    left_out.add(key, status, message)
        return left_out.numbers()

    def _to_verify(
        self,
        files: Sequence[_File],
        *,
        mode: str,
        since: str | None,
        include_failed: bool,
        resumed_from: str | None = None,
        recheck: Mapping[str, str] | None = None,
        dated: list[str] | None = None,
    ) -> tuple[list[_File], Counter[str]]:
        """The files ``mode`` selects, and why the others were left (current, failed before).
        A stored result is current while the Library row's scanned size and modification time
        are the ones it was measured on (no file is opened to choose).

        0.8.64: ``recheck`` (normalized path: why, ``DecodeVerifyStore.recheck_reasons``): the
        current results selected again, for the stream check (``glitch``) or the checksum study
        (``checksum``); ``glitch_recheck`` and ``checksum_recheck`` in the counter count them
        (selected, not left)."""

        left: Counter[str] = Counter()
        if mode == "all" and resumed_from is None:
            return list(files), left
        chosen: list[_File] = []
        for file in files:
            stored = file.stored
            if stored is None or not file.result_of((file.size_bytes, file.modified_time_ns)):
                chosen.append(file)
                continue
            reason = recheck.get(verification_key(file.path)) if recheck else None
            if reason is not None and mode != "all":
                left[f"{reason}_recheck"] += 1
                chosen.append(file)
                continue
            if resumed_from is not None and stored[4] >= resumed_from:
                left["current"] += 1
                if dated is not None:  # review T1008l: left out by the date rule
                    dated.append(verification_key(file.path))
                continue
            if mode == "all":
                chosen.append(file)
                continue
            if stored[3] == "undecodable":
                if include_failed:
                    chosen.append(file)
                else:
                    left["failed_before"] += 1
                continue
            if mode == "not_verified_since" and since is not None and stored[4] < since:
                chosen.append(file)
                continue
            left["current"] += 1
        return chosen, left

    # -- library.decode_verify.check --------------------------------------------------------

    def check(self, paths: Sequence[Path], *, reverify: bool = False) -> dict[str, Any]:
        if not paths:
            raise ValueError("Choose at least one file.")
        # Review T1008k: each file once, however its path is spelled (by its key; the first
        # spelling is the one answered).
        by_key: dict[str, str] = {}
        for named in paths:
            by_key.setdefault(verification_key(named), str(Path(named)))
        files = list(by_key.values())
        unsupported = [
            path for path in files if PureWindowsPath(path).suffix.casefold() not in AUDIO_SUFFIXES
        ]
        if unsupported:
            raise ValueError(f"Not an audio file the check decodes: {unsupported[0]}")
        settings = self._service._settings()
        sensitivity = self._sensitivity()
        ffmpeg = self._ffmpeg()
        selected, _unknown, _scan_errors = self._inventory(
            paths=[Path(path) for path in files], roots=None
        )
        wrong = {verification_key(file.path): file.header_wrong for file in selected}
        store = self._store()
        stored = store.get_many(verification_key(path) for path in files)
        started = time.monotonic()
        # Review T1008j: what the check saw of each file just before it read it.
        seen: dict[str, Observed] = {}

        def observe(path: str) -> None:
            key = verification_key(path)
            # Review T1008k: a file chosen from the Library is saved only while it is there.
            seen[path] = store.observe([key], library_required=key in wrong)[key]

        results: dict[str, dict[str, Any]] = {}
        pending: list[tuple[str, bool]] = []
        rechecks: set[str] = set()
        # Review T1008t: a result judged with another header finding than today's audit's is
        # measured again, as the full check does (header_recheck_keys), never served.
        header_due = (
            store.header_recheck_keys(stored.keys()) | store.duration_recheck_keys(stored.keys())
            if stored and not reverify
            else frozenset()
        )
        for path in files:
            key = verification_key(path)
            row = stored.get(key)
            identity = _stat_identity(path)
            again = row is not None and (
                due_again(row.version, row.measurement) or key in header_due
            )
            if (
                not reverify
                and row is not None
                and identity is not None
                and row.current_for(*identity)
                and not again
            ):
                results[path] = {**row.document(), "source": "stored"}
            else:
                pending.append((path, wrong.get(key, False)))
                if not reverify and again:
                    rechecks.add(path)
        entries: list[VerificationEntry] = []
        pacer = _NetworkPacer(int(settings.decode_verify_share_pause_ms))
        with _Verifier(
            workers=min(int(settings.decode_verify_workers), len(pending)),
            ffmpeg=ffmpeg,
            is_cancelled=None,
            loudness_true_peak=(
                settings.loudness_tags_true_peak if settings.loudness_tags_enabled else None
            ),
        ) as verifier:
            for (path, header_wrong), outcome in zip(
                pending, verifier.run([path for path, _wrong in pending], observe), strict=True
            ):
                _path, measurement, measured, reason = outcome
                pacer.after(path)
                earlier = stored.get(verification_key(path))
                document: dict[str, Any] = {"path": path, "status": None}
                if measurement is None or measured is None:  # 0.8.64: also changed meanwhile
                    now = None if reason in {_GONE, _CHANGED} else _stat_identity(path)
                    if earlier is not None and now is not None and earlier.current_for(*now):
                        document = {**earlier.document(), "source": "stored"}
                    results[path] = {**document, "not_stored": reason}
                    continue
                kept = (
                    verifier.kept_reason(
                        path,
                        measurement,
                        measured,
                        earlier.status,
                        seen.get(path),
                        recheck=path in rechecks,
                    )
                    if earlier is not None and earlier.current_for(*measured)
                    else None
                )
                if kept is not None and earlier is not None:
                    results[path] = {**earlier.document(), "source": "stored", "not_stored": kept}
                    continue
                if measurement.failed is not None:
                    results[path] = {**document, "not_stored": measurement.failed}
                    continue
                if path in seen:
                    # Review T1008k: the header finding of the Library row seen before the read.
                    header_wrong = seen[path].header_wrong
                judged = verdict(measurement, sensitivity, header_wrong=header_wrong)
                document = {
                    "path": path,
                    "status": judged.verdict,
                    "summary": judged.summary,
                    "findings": [finding.document() for finding in judged.findings],
                    "measurement": measurement.document(),
                    "sensitivity": sensitivity,
                    "source": "decoded",
                }
                entries.append(
                    VerificationEntry(
                        path,
                        measured[0],
                        measured[1],
                        measurement,
                        judged,
                        sensitivity,
                        header_wrong,
                        seen.get(path),
                    )
                )
                results[path] = document
        saved, sensitivity, gave_up = _put_judged(store, entries, sensitivity, lambda: False)
        refused = {} if gave_up else dict(store.refused)
        saved_by_path = {entry.path: entry for entry in saved}
        kept_rows = store.get_many(key for key, why in refused.items() if why == KEPT_MORE_CAUTIOUS)
        for entry in entries:
            # Review T1008h: what was saved, judged under the sensitivity chosen then. Review
            # T1008i/T1008j: a result the store left out is no result here, with why.
            committed = saved_by_path.get(entry.path)
            if committed is None:
                why = refused.get(verification_key(entry.path), NEWER_RESULT)
                note = NOT_SAVED_TEXT if gave_up else _REFUSED_TEXT[why]
                kept_row = kept_rows.get(verification_key(entry.path))
                left: dict[str, Any] = (
                    {**kept_row.document(), "source": "stored"}
                    if kept_row is not None
                    else {"path": entry.path, "status": None}
                )
                left["not_stored"] = note
                if why == NEEDS_SCAN and not gave_up:
                    left["next_step"] = {
                        "operation": "library.scan",
                        "arguments": {"roots": [], "selected_files": [entry.path]},
                        "note": "Scans the file again, so the next check can save its result.",
                    }
                results[entry.path] = left
                continue
            results[entry.path] = {
                **results[entry.path],
                "status": committed.judgement.verdict,
                "summary": committed.judgement.summary,
                "findings": [finding.document() for finding in committed.judgement.findings],
                # Review T1008k: the measurement saved (an overlapping read's walk joined).
                "measurement": committed.measurement.document(),
                "sensitivity": committed.rules,
            }
        items = [self._with_next_step(results[path]) for path in files if path in results]
        return {
            "results": items,
            "count": len(items),
            "stored": len(saved),
            "decoder_available": ffmpeg is not None,
            "sensitivity": sensitivity,
            "verify_version": VERIFY_VERSION,
            "elapsed_seconds": round(time.monotonic() - started, 3),
        }

    # -- library.decode_verify.audit --------------------------------------------------------

    def audit(
        self,
        *,
        mode: str = "missing",
        since: str | None = None,
        paths: Sequence[Path] | None = None,
        roots: Sequence[Path] | None = None,
        include_failed: bool = False,
        limit: int | None = None,
        count_only: bool = False,
        is_cancelled: Callable[[], bool] | None = None,
        progress: Callable[[int, int, str], None] | None = None,
        continuation: DecodeAuditContinuation | None = None,
        workers: int | None = None,
        on_file: Callable[[str, bool], None] | None = None,
        run_key: str | None = None,
        position: Callable[[Session, Mapping[str, Any]], None] | None = None,
        on_failure: Callable[[str, str], None] | None = None,
    ) -> dict[str, Any]:
        """``library.decode_verify.audit`` (see the module). ``on_file`` (review T1008i, the deep
        check-up's): each file the full decode went through (its normalized path) and whether its
        result was saved, once that is known (review T1008j: after each save of a few files; a
        decode Cancel cut short is not reported; review T1008p: in mode ``stream_only``, each
        MP3's walk, saved or not). ``on_failure`` (review T1008o, the deep
        check-up's): each file the full decode left without a result (its normalized path) and
        its status, also past the :data:`MAX_LISTED_FAILURES` the result lists.

        Review T1008k: ``run_key`` names the run (the continuation's, else this one, else a new
        key): each result it saves carries it. ``position`` (an operation run's) is given the
        run's position (``checkpoint``: its key, start, files done, files left out and read
        tries) inside the transaction of each save, so an interrupted run goes on from it."""

        if mode not in MODES:
            raise ValueError(f"mode is one of: {', '.join(MODES)}.")
        if workers is not None and (
            mode != "stream_only"
            or isinstance(workers, bool)
            or not 1 <= int(workers) <= MAX_STREAM_WORKERS
        ):
            raise ValueError(
                f"workers (files read at once, 1-{MAX_STREAM_WORKERS}) is for mode stream_only."
            )
        if mode == "not_verified_since" and not since:
            raise ValueError("mode not_verified_since needs since (an ISO date).")
        since_text = _since(since) if mode == "not_verified_since" else None
        if paths is not None and not paths:
            raise ValueError("Choose at least one file.")
        if roots is not None and not 1 <= len(roots) <= MAX_ROOTS:
            raise ValueError(f"roots names 1-{MAX_ROOTS} folders.")
        if limit is not None and (isinstance(limit, bool) or int(limit) < 1):
            raise ValueError("Choose a limit of at least one file.")
        if mode == "stream_only":
            return self._stream_pass(
                paths=paths,
                roots=roots,
                limit=limit,
                count_only=count_only,
                is_cancelled=is_cancelled,
                progress=progress,
                continuation=continuation,
                workers=STREAM_WORKERS if workers is None else int(workers),
                run_key=run_key,
                position=position,
                on_file=on_file,
            )
        settings = self._service._settings()
        sensitivity = self._sensitivity()
        started = time.monotonic()
        stop_reason: str | None = None

        def cancelled() -> bool:
            return is_cancelled is not None and is_cancelled()

        # 0.8.64: a count writes nothing (a changed sensitivity is applied by a run).
        rejudged = 0
        retries = 0
        while not count_only:
            try:
                rejudged += self._store().rejudge(sensitivity)
                break
            except SensitivityChanged as changed:
                # Review T1008h: another was chosen meanwhile: the run judges under it. Review
                # T1008i: not after Cancel or Pause, and a few times at most (the next run does).
                rejudged += changed.saved
                sensitivity = changed.active
                retries += 1
                if cancelled():
                    stop_reason = "cancelled"
                    break
                if retries > MAX_SENSITIVITY_RETRIES:
                    break
        pruned = 0 if count_only or stop_reason else self._store().prune()
        try:
            files, unknown, scan_errors = self._inventory(
                paths=paths, roots=roots, is_cancelled=is_cancelled
            )
        except SelectionCancelled:
            return {
                "status": "stopped",
                "cancelled": True,
                "stop_reason": "cancelled",
                "selected": 0,
                "processed": 0,
                "next_step": None,
            }
        in_scope = len(files)
        rechecks = self._store().recheck_reasons() if mode != "all" else {}
        dated: list[str] = []
        chosen, left = self._to_verify(
            files,
            mode=mode,
            since=since_text,
            include_failed=include_failed,
            # Review T1008l: a run with a key leaves out what it counted (below), never by the
            # clock; only a position of an earlier release (no key) keeps the date rule.
            resumed_from=(
                None
                if continuation is None or continuation.run
                else _since(continuation.started_at)
            ),
            recheck=rechecks,
            dated=dated,
        )
        run = _run_of(continuation, run_key)
        if dated and not count_only:
            # Review T1008l: a run of an earlier release goes on under this key: what the date
            # rule left out is counted for it, so a later Continue (by the key) leaves it out too.
            carried = self._store()
            carried.tag = run
            carried.credit(dated)
        # Review T1008p: the files the run counted before whose count still applies.
        counted_before = 0
        # Review T1008r: the files it counted whose file on disk changed since (none saved yet);
        # review T1008s: and those it could not check on disk (read normally).
        moved: frozenset[str] = frozenset()
        unstatted: frozenset[str] = frozenset()
        if continuation is not None:
            # Review T1008j/T1008k: Continue chooses again from the saved results (a file the
            # pause left unsaved is taken again), but not the files whose decode failed for good,
            # nor those this run saved (by its key, so a saved file still due for a recheck, or
            # one that looks older after the clock went back, takes no second turn).
            spared: frozenset[str] = frozenset()
            if continuation.run and CREDITS_ACROSS_PARTS and not count_only:
                by_key = {verification_key(file.path): file for file in files}
                credited = sorted(key for key in self._store().saved_by(run) if key in by_key)
                # Review T1008p/T1008q (the coordinator's rulings): a credit spares a file only
                # while the file on disk is still the counted bytes, checked for every credit
                # that would make a file count as current (also one the mode's filter left out
                # as current): a file changed since, or one that cannot be found or does not
                # answer, stays to do and is read (and needs a scan when it changed).
                moved, unstatted, stopped = _changed_on_disk(
                    [by_key[key] for key in credited], cancelled, progress
                )
                stop_reason = stop_reason or stopped
                # Review T1008s: a credit not checked on disk (the helper was busy) spares
                # nothing either: the file is read, and the read checks it.
                spared = frozenset(credited) - moved - unstatted
                wanted = {verification_key(file.path) for file in chosen} | moved | unstatted
                chosen = [file for file in files if verification_key(file.path) in wanted]
            left_out = frozenset(continuation.skipped) | spared
            chosen = [file for file in chosen if verification_key(file.path) not in left_out]
            scope_keys = {verification_key(file.path) for file in files}
            counted_before = (
                len(left_out & scope_keys)
                if continuation.run
                else min(continuation.processed, in_scope)
            )
        # Review T1008m: the read tries carried; Continue settles the files they track first.
        # Review T1008n: only of the files this part can still choose (a file made current
        # meanwhile, or out of scope, frees its slot).
        eligible = [verification_key(file.path) for file in chosen]
        eligible_keys = set(eligible)
        carried_tries = {
            key: count
            for key, count in (continuation.unread if continuation is not None else ())
            if key in eligible_keys
        }
        if carried_tries:
            order = _tracked_first(eligible, carried_tries)
            chosen = [chosen[index] for index in order]
        # Review T1008o: whether files are left past this part's limit (a stopped run then
        # still has work for Continue, also once this part's files are done).
        beyond = limit is not None and len(chosen) > int(limit)
        if limit is not None:
            # Review T1008n (the coordinator's ruling): the limit is per part: each Continue
            # checks up to the run's limit again. What the run counted is spared (above); a file
            # counted before a pause may be read once more, which costs time, not correctness.
            chosen = chosen[: int(limit)]
        workers = int(settings.decode_verify_workers)
        missed = self._left_out(paths=paths, roots=roots)
        base: dict[str, Any] = {
            "mode": mode,
            "since": since_text,
            "in_scope": in_scope,
            "selected": len(chosen),
            # Review T1008n: the files each part (this one and each Continue) checks at most.
            "limit": None if limit is None else int(limit),
            "already_current": left.get("current", 0),
            "failed_before": left.get("failed_before", 0),
            # 0.8.64: of the selected, the earlier results measured again for the stream check.
            "glitch_recheck": left.get("glitch_recheck", 0),
            # A changed integrity hint or a header the earlier reader could not read.
            "header_recheck": left["header_recheck"] + left["duration_recheck"],
            # 0.8.64: and those measured again for the checksum study.
            "checksum_recheck": left.get("checksum_recheck", 0),
            "not_current_inventory": unknown,
            "scan_errors": scan_errors,
            "scan_error_note": scan_error_note(scan_errors),
            # 0.9.9: the files no check opens: their folder could not be reached at the last scan,
            # or they are gone.
            "not_found": missed.unreachable,
            "gone": missed.gone,
            "sensitivity": sensitivity,
            "rejudged": rejudged,
            "pruned": pruned,
            "chunk_size": CHUNK,
            "workers": workers,
            "share_pause_ms": int(settings.decode_verify_share_pause_ms),
            "verify_version": VERIFY_VERSION,
        }
        if count_only:
            return {
                "read_only": True,
                **base,
                "sample": [file.path for file in chosen[:20]],
                "next_step": (
                    "Start the Full decode check to verify these files as a tracked run."
                    if chosen
                    else None
                ),
            }
        ffmpeg = self._ffmpeg()
        store = self._store()
        begun = continuation.started_at if continuation is not None else _now()
        # Review T1008k: why measured files were not saved (the store's reasons, not_saved).
        unsaved: Counter[str] = Counter()
        outcomes: Counter[str] = Counter()
        failures: list[dict[str, Any]] = []
        damaged: list[str] = []
        glitches = 0
        kept_earlier = 0
        not_completed = 0
        unavailable: Counter[str] = Counter()  # gone or changed, by the reason
        unchecked = 0
        attempted_through = None if continuation is None else continuation.attempted_through
        rechecked: Counter[str] = Counter()  # of the stored, why they were measured again
        # Review T1008j: the files done (saved, or failed for good, or left to a newer scan or
        # result), each counted once its outcome is final; and those Continue does not take.
        done = 0
        # Review T1008p: the files counted before that still count (distinct files, so the
        # position never counts a file twice, nor more files than the scope has).
        done_before = counted_before
        skipped: list[str] = list(continuation.skipped) if continuation is not None else []
        # Review T1008k: how many runs tried each file left unsaved for a cause of its own.
        tries: dict[str, int] = dict(carried_tries)
        # Review T1008m: no room to track another file: the run stops taking new files.
        full = False
        # Review T1008l: those of this part Continue tries again (under their few tries), and
        # of them the files that need a scan first.
        read_again: set[str] = set()
        scan_first: set[str] = set()
        stored_total = 0
        saved_paths: set[str] = set()
        changed_now: set[str] = set()
        # Review T1008t: the files this part verified: saved, credited for the bytes it read, or
        # measured on the very bytes of the result they keep.
        verified_keys: set[str] = set()
        # Review T1008j: what the run saw of each file just before it read it.
        seen: dict[str, Observed] = {}

        def observe(path: str) -> None:
            key = verification_key(path)
            # Review T1008k: chosen from the Library, so saved only while it is still there.
            seen[path] = store.observe([key], library_required=True)[key]

        def checkpoint(saved_now: int = 0) -> dict[str, Any]:
            # Review T1008k: where the run stands (the files done counted over all its parts).
            return {
                "run": run,
                "started_at": begun,
                "processed": done_before + done + saved_now,
                "skipped": skipped[-MAX_SKIPPED:],
                "unread": dict(sorted(tries.items())),
            }

        def keep_position(session: Session, counted: int) -> None:
            # Review T1008m: the files this save counts (saved, or credited without a save).
            if position is not None:
                position(session, checkpoint(counted))

        store.tag = run
        store.after_save = keep_position

        lane_waits = 0
        lane_wait_seconds = 0.0
        pacer = _NetworkPacer(int(settings.decode_verify_share_pause_ms))

        def report(message: str) -> None:
            if progress is not None:
                progress(done, len(chosen), message)

        def without_result(path: str, status: str, reason: str | None) -> None:
            outcomes[status] += 1
            if len(failures) < MAX_LISTED_FAILURES:
                failures.append({"path": path, "status": status, "reason": reason})
            if on_failure is not None:
                on_failure(verification_key(path), status)  # review T1008o: every one

        def count_saved(entry: VerificationEntry) -> None:
            # Review T1008i: the totals and the follow-up count the verdicts saved.
            nonlocal unchecked, glitches
            judged, path = entry.judgement, entry.path
            in_part = not_fully_checked(judged)
            unchecked += in_part
            bucket = judged.verdict
            outcomes[DECODED_NOT_FULLY_CHECKED if in_part and bucket == "verified" else bucket] += 1
            if judged.verdict in DAMAGE_VERDICTS and len(damaged) < MAX_LISTED_FAILURES:
                damaged.append(path)
            glitches += has_glitches(judged)
            if reason_again := rechecks.get(verification_key(path)):
                whole = reason_again == "duration" or entry.measurement.stream_state == "checked"
                rechecked[reason_again if whole else "incomplete"] += 1

        def finished(path: str, saved: bool, *, final: bool = True, skip: bool = False) -> None:
            # Review T1008j: a file done. Review T1008k: only a decode that failed for good, or a
            # file tried MAX_READ_TRIES times, is left out of Continue (``skip``); a file not
            # done (not saved, needing a scan, gone or changed meanwhile) is taken again.
            nonlocal done
            key = verification_key(path)
            seen.pop(path, None)
            if final:
                done += 1
                if not skip:
                    tries.pop(key, None)  # review T1008m: settled; its count makes room
            if skip:
                skipped.append(key)
            if on_file is not None:
                on_file(key, saved)

        def left_unsaved(path: str, *, scan: bool = False) -> None:
            # Review T1008k: a file left unsaved for a cause of its own; done once tried enough.
            # Review T1008l: else the run ends paused for Continue, which tries it again.
            nonlocal full
            key = verification_key(path)
            given_up = _one_more_try(tries, key)
            if given_up is None:
                full = True  # review T1008m: no room: not tracked, and no new file is taken
            if not given_up:
                read_again.add(key)
                if scan:
                    scan_first.add(key)
            finished(path, False, final=bool(given_up), skip=bool(given_up))

        def save(entries: list[VerificationEntry]) -> None:
            # Save a few measured files; each counts as done once its save committed.
            nonlocal sensitivity, stored_total
            if not entries:
                return
            saved, sensitivity, gave_up = _put_judged(store, entries, sensitivity, cancelled)
            refused = {} if gave_up else dict(store.refused)
            stored_total += len(saved)
            for entry in saved:
                count_saved(entry)
            kept_paths = {entry.path for entry in saved}
            saved_paths.update(kept_paths)
            verified_keys.update(verification_key(path) for path in kept_paths)
            for entry in entries:
                if entry.path in kept_paths:
                    finished(entry.path, True)
                elif gave_up:
                    unsaved[NOT_SAVED] += 1
                    without_result(entry.path, NOT_SAVED, NOT_SAVED_TEXT)
                    finished(entry.path, False, final=False)
                else:
                    why = refused.get(verification_key(entry.path), NEWER_RESULT)
                    unsaved[why] += 1
                    bucket = NEEDS_SCAN if why == NEEDS_SCAN else SUPERSEDED
                    without_result(entry.path, bucket, _REFUSED_TEXT[why])
                    if why == NEEDS_SCAN:
                        changed_now.add(verification_key(entry.path))
                    if why in _DONE_WHEN_REFUSED:
                        # Review T1008t: read whole, and credited for the bytes read.
                        verified_keys.add(verification_key(entry.path))
                        finished(entry.path, False)
                    else:
                        left_unsaved(entry.path, scan=why == NEEDS_SCAN)
            entries.clear()
            report(f"Checked {done:,} of {plural(len(chosen), 'file')}.")

        report(f"Verifying {plural(len(chosen), 'file')} by a full decode.")
        with _Verifier(
            workers=min(workers, len(chosen)),
            ffmpeg=ffmpeg,
            is_cancelled=is_cancelled,
            loudness_true_peak=(
                settings.loudness_tags_true_peak if settings.loudness_tags_enabled else None
            ),
        ) as verifier:
            for start in range(0, len(chosen), CHUNK):
                if stop_reason or cancelled():
                    stop_reason = stop_reason or "cancelled"
                    break
                if full:
                    # Review T1008m: the files it tracks are settled first (Continue).
                    stop_reason = READ_AGAIN
                    break
                chunk = chosen[start : start + CHUNK]
                activity_id, waits, waited, why = self._admit(
                    [file.path for file in chunk], cancelled, report
                )
                lane_waits += waits
                lane_wait_seconds += waited
                if activity_id is None:
                    stop_reason = why or "cancelled"
                    break
                entries: list[VerificationEntry] = []
                try:
                    for file, outcome in zip(
                        chunk, verifier.run([file.path for file in chunk], observe), strict=True
                    ):
                        path, header_wrong = file.path, file.header_wrong
                        _path, measurement, measured, reason = outcome
                        if reason == "not_processed":
                            continue
                        if measurement is None and reason not in {_GONE, _CHANGED} and cancelled():
                            # Review T1008j: nothing came back while Cancel or Pause was asked
                            # (its decode was cut short): no file done, and Continue or the next
                            # run measures it. A decode that came back failed counts as done.
                            continue
                        attempted_through = verification_key(path)
                        pacer.after(path)
                        if reason in {_GONE, _CHANGED}:
                            unavailable[reason] += 1
                            without_result(path, reason, reason)
                            left_unsaved(path)
                            continue
                        failed: str | None = reason or "the check ended without a result"
                        kept: str | None = None
                        if measurement is not None and measured is not None:
                            failed = measurement.failed
                            kept = verifier.kept_reason(
                                path,
                                measurement,
                                measured,
                                file.result_of(measured),
                                seen.get(path),
                                recheck=verification_key(path) in rechecks,
                            )
                        elif file.result_of(_stat_identity(path)):  # an error in the worker
                            kept = failed
                        if kept is not None:
                            verified_keys.add(verification_key(path))
                            kept_earlier += 1
                            without_result(path, "kept_earlier_result", kept)
                            finished(path, False, skip=True)
                            continue
                        if measurement is None or measured is None or failed is not None:
                            not_completed += 1
                            without_result(path, "not_completed", failed)
                            finished(path, False, skip=True)
                            continue
                        if path in seen:
                            # Review T1008k: the header finding of the row seen before the read.
                            header_wrong = seen[path].header_wrong
                        judged = verdict(measurement, sensitivity, header_wrong=header_wrong)
                        entries.append(
                            VerificationEntry(
                                path,
                                measured[0],
                                measured[1],
                                measurement,
                                judged,
                                sensitivity,
                                header_wrong,
                                seen.get(path),
                            )
                        )
                        if len(entries) >= SAVE_BATCH:
                            save(entries)
                    save(entries)
                finally:
                    self._service.activity.end(activity_id)
                report(f"Checked {done:,} of {plural(len(chosen), 'file')}.")
                if cancelled():
                    stop_reason = "cancelled"
                    break
            processes = verifier.processes
        elapsed = time.monotonic() - started
        if stop_reason is None and read_again:
            # Review T1008l: files left to read again pause the run (Continue tries them).
            stop_reason = READ_AGAIN
        # Review T1008r: a file on disk that did not answer pauses it too (Continue only).
        paused = stop_reason in {READ_AGAIN, SHARE_UNAVAILABLE}
        not_answering = stop_reason == SHARE_UNAVAILABLE
        # Review T1008r: the files it counted that changed on disk and were not saved again;
        # review T1008s: also one it could not check first whose read found it changed.
        stale = (moved | (unstatted & changed_now)) - {
            verification_key(path) for path in saved_paths
        }
        # Review T1008t (the coordinator's ruling): a credit not checked on disk counts only once
        # this part read it; else it is unchecked (still to do), apart from a known change.
        unverified = unstatted - verified_keys - stale
        return {
            "status": "completed" if stop_reason is None else "paused" if paused else "stopped",
            "stop_reason": stop_reason,
            "cancelled": stop_reason == "cancelled",
            # The shared runner's self-pause (automation/runs.self_paused).
            "paused": paused,
            "read_again": len(read_again),
            **base,
            # Review T1008h: the sensitivity its last results were saved under.
            "sensitivity": sensitivity,
            "decoder_available": ffmpeg is not None,
            "processed": done,
            "not_processed": len(chosen) - done,
            "stored": stored_total,
            "by_status": dict(sorted(outcomes.items())),
            # 0.8.64: of the processed, the files that play with glitches (worth a look).
            "glitches": glitches,
            # Those measured again (completed; the count before a run is of the selected), and those
            # whose earlier result stays because this run could not measure them.
            "glitch_recheck": rechecked["glitch"],
            "checksum_recheck": rechecked["checksum"],
            "recheck_incomplete": rechecked["incomplete"],
            "kept_earlier": kept_earlier,
            # Those without an earlier result that stay to be checked, those that were not there or
            # changed while they were read, those decoded whose stream was not checked whole, and
            # where Continue goes on.
            "not_completed": not_completed,
            "unavailable": unavailable[_GONE],
            "changed": unavailable[_CHANGED],
            "not_fully_checked": unchecked,
            "attempted_through": attempted_through,
            # Review T1008j: the files Continue does not take again (the latest, when more).
            "skipped": skipped[-MAX_SKIPPED:],
            # Review T1008k: how many runs tried each file left unsaved, why measured files were
            # not saved, and the run's key and position.
            "unread": dict(sorted(tries.items())),
            "unsaved": dict(sorted(unsaved.items())),
            # Review T1008q: in a part after Continue, the run's totals per file over all its
            # parts (a file checked again with new bytes counts once, by its latest result).
            # Review T1008r: with the run's own denominator, and without the files it counted
            # whose file on disk changed since.
            **(
                {
                    "run_totals": _run_totals(
                        store,
                        run,
                        leave_out=stale,
                        taken=[verification_key(file.path) for file in chosen] + skipped,
                        unchecked=frozenset(unverified),
                    )
                }
                if continuation is not None
                else {}
            ),
            **({"share_not_answering": True} if not_answering else {}),
            "run": run,
            "checkpoint": checkpoint(),
            "damaged_paths": damaged,
            "failures": failures,
            "lane_waits": lane_waits,
            "lane_wait_seconds": round(lane_wait_seconds, 1),
            "share_pause_seconds": round(pacer.paused_seconds, 1),
            "elapsed_seconds": round(elapsed, 3),
            "seconds_per_file_measured": round(elapsed / done, 3) if done else None,
            "worker_processes": processes,
            # Review T1008t: with what this run counted before and could not check again.
            "next_step": _with_unchecked(
                _not_answering_step(limit)
                if not_answering
                else _with_limit(_read_again_step(len(read_again), len(scan_first), "file"), limit)
                if paused
                else _with_limit(
                    "Continue the Full decode check to verify the remaining files.", limit
                )
                # Review T1008o: also a stop at the limit's boundary (files are left past it).
                if done < len(chosen) or (stop_reason is not None and beyond)
                # Review T1008q: a run that ends with files changed since the Library scanned them
                # says to scan them (an API or MCP client shows it), with the findings after.
                else _scan_step(unsaved[NEEDS_SCAN], _has_findings(outcomes))
                if unsaved[NEEDS_SCAN]
                else f"{FINDINGS} lists what the decode found."
                if outcomes.get("damaged") or outcomes.get("undecodable")
                else None,
                len(unverified),
                "file",
            ),
        }

    # -- mode stream_only (0.8.64) -------------------------------------------------------------

    def _stream_pass(
        self,
        *,
        paths: Sequence[Path] | None,
        roots: Sequence[Path] | None,
        limit: int | None,
        count_only: bool,
        is_cancelled: Callable[[], bool] | None,
        progress: Callable[[int, int, str], None] | None,
        continuation: DecodeAuditContinuation | None,
        workers: int,
        run_key: str | None = None,
        position: Callable[[Session, Mapping[str, Any]], None] | None = None,
        on_file: Callable[[str, bool], None] | None = None,
    ) -> dict[str, Any]:
        """The stream check alone (see the module). Review T1008p: ``on_file`` (the deep
        check-up's) is told each MP3 of the selection whose walk was saved (True) or that was
        left without one (False: not read, left waiting, refused, or waiting at the start)."""

        def reported(key: str, saved: bool) -> None:
            if on_file is not None:
                on_file(key, saved)

        settings = self._service._settings()
        started = time.monotonic()
        store = self._store()
        # No file is judged again here: each walked file keeps its saved judgement, and only the
        # stream's findings are added to it (with_stream_findings). Review T1008h: a file with
        # findings judged under another sensitivity than the chosen one waits for the next run
        # to judge it again (_stream_entry), so what is saved is judged under the chosen one.
        sensitivity = self._sensitivity()
        candidates = store.stream_check_candidates()
        wanted = None if paths is None else {verification_key(path) for path in paths}
        if wanted is not None:
            candidates = [row for row in candidates if row[0] in wanted]
        prefixes = [normalize_path(Path(root)).rstrip("\\/") + os.sep for root in roots or ()]
        if prefixes:
            candidates = [row for row in candidates if any(row[0].startswith(p) for p in prefixes)]
        # Review T1008l: and those whose decode was judged with another header finding than the
        # Library's now (the full check measures them again: ``header``).
        other = store.judged_under_other_keys(sensitivity) | store.header_recheck_keys()
        # Review T1008i: the files left waiting are listed (``deferred``), so that Continue goes
        # back for those judged again since, also before where it goes on.
        deferred = [row[0] for row in candidates if row[0] in other]
        waiting = len(deferred)
        candidates = [row for row in candidates if row[0] not in other]
        in_scope = len(candidates)
        run = _run_of(continuation, run_key)
        full = False
        counted_before: int | None = None
        # Review T1008r: the walks this run saved whose file on disk changed since, and why the
        # check of them on disk stopped early (Pause or Cancel, or a share that did not answer);
        # review T1008s: and those it could not check on disk (walked again).
        moved: frozenset[str] = frozenset()
        unstatted: frozenset[str] = frozenset()
        rewalked: frozenset[str] = frozenset()
        stop_reason: str | None = None
        if continuation is not None:
            # Review T1008j: Continue chooses again from the saved results (a file left waiting
            # and judged since, or not saved, is taken again), but not the files left to the
            # next run (review T1008k: a file not read :data:`MAX_READ_TRIES` times).
            skipped_before = frozenset(continuation.skipped)
            candidates = [row for row in candidates if row[0] not in skipped_before]
            if continuation.run and not count_only:
                # Review T1008r (the coordinator's ruling, the credits on or off): a walk this
                # run saved counts as current only while its file on disk is still the walked
                # bytes; one that changed since is walked again first (when this part can still
                # take it), and is never counted as current.
                counted = [
                    row
                    for row in store.counted_files(run)
                    if (wanted is None or row[0] in wanted)
                    and (not prefixes or any(row[0].startswith(p) for p in prefixes))
                ]
                moved, unstatted, stopped = _changed_on_disk(
                    [_File(row[1], False, row[2], row[3]) for row in counted],
                    lambda: is_cancelled is not None and is_cancelled(),
                    progress,
                )
                stop_reason = stopped
                # The files counted before that still count (distinct, as the full audit's).
                # Review T1008s: a walk not checked on disk (the helper was busy) is walked
                # again, which checks it.
                rewalked = moved | unstatted
                counted_before = len(({row[0] for row in counted} - rewalked) | skipped_before)
                queued = {row[0] for row in candidates}
                again = [
                    row
                    for row in counted
                    if row[0] in rewalked and row[0] not in skipped_before and row[0] not in queued
                ]
                candidates = again + candidates
                in_scope += len(again)
        # Review T1008k: how many runs tried each file that could not be read so far. Review
        # T1008m: of the files still to walk; Continue settles the files they track first.
        # Review T1008n: only of the files this part can still choose.
        candidate_keys = {row[0] for row in candidates}
        tries: dict[str, int] = {
            key: count
            for key, count in (continuation.unread if continuation is not None else ())
            if key in candidate_keys
        }
        if tries:
            candidates = [
                candidates[index] for index in _tracked_first([row[0] for row in candidates], tries)
            ]
        # Review T1008o: whether MP3s are left past this part's limit (for Continue).
        beyond = limit is not None and len(candidates) > int(limit)
        if limit is not None:
            # Review T1008n (the coordinator's ruling): the limit is per part, as the full
            # audit's: each Continue walks up to the run's limit again.
            candidates = candidates[: int(limit)]
        processes = max(1, min(workers, read_lanes(settings)))
        base: dict[str, Any] = {
            "mode": "stream_only",
            "since": None,
            "in_scope": in_scope,
            "selected": len(candidates),
            # Review T1008n: the MP3s each part (this one and each Continue) walks at most.
            "limit": None if limit is None else int(limit),
            # Review T1008h: the MP3s whose decode has findings judged under another sensitivity:
            # left for the next run of the full check, which judges them again.
            "waiting_for_full_check": waiting,
            "chunk_size": CHUNK,
            "workers": processes,
            "share_pause_ms": int(settings.decode_verify_share_pause_ms),
            "verify_version": VERIFY_VERSION,
        }
        if count_only:
            due = store.recheck_reasons()
            return {
                "read_only": True,
                **base,
                # Of the selected, the MP3s the default full check decodes again (and walks), so
                # the deep check-up counts them once.
                "also_due_for_decode": sum(1 for row in candidates if row[0] in due),
                "sample": [row[1] for row in candidates[:20]],
                "next_step": (
                    "Start the Full decode check with these MP3s to check them for glitches."
                    if candidates
                    else None
                ),
            }
        for key in deferred:
            reported(key, False)  # review T1008p: left waiting for a judgement made again
        outcomes: Counter[str] = Counter()
        failures: list[dict[str, Any]] = []
        done = stored = glitches = bytes_read = 0
        lane_waits = 0
        lane_wait_seconds = 0.0
        attempted_through = None if continuation is None else continuation.attempted_through
        # The files not read in a row (reason, its listed failure, normalized path, its tries
        # before and whether it was given up), and where the run was before them: an outage
        # leaves them for Continue.
        streak: list[tuple[str, dict[str, Any] | None, str, int, bool]] = []
        through_before_streak = attempted_through
        unreachable: list[str] = []
        retry = 0
        # Review T1008l: the files of this part Continue reads again (under their few tries), and
        # review T1008r of them those that changed since the Library scanned them.
        read_again: set[str] = set()
        scan_first: set[str] = set()
        # Review T1008r: the walks this part saved; review T1008s: the saved walks it walked again
        # that stand (the same bytes), and the files a walk found changed since the scan.
        saved_now: set[str] = set()
        confirmed: set[str] = set()
        changed_now: set[str] = set()
        # Review T1008j: the files Continue does not take again. Review T1008k: only those not
        # read MAX_READ_TRIES times (a file left to a newer result counts as done instead).
        skipped: list[str] = list(continuation.skipped) if continuation is not None else []
        done_before = (
            counted_before
            if counted_before is not None
            else continuation.processed
            if continuation is not None
            else 0
        )
        begun = continuation.started_at if continuation is not None else _now()
        unsaved: Counter[str] = Counter()
        pacer = _NetworkPacer(int(settings.decode_verify_share_pause_ms))

        def cancelled() -> bool:
            return is_cancelled is not None and is_cancelled()

        def report(message: str) -> None:
            if progress is not None:
                progress(done, len(candidates), message)

        def checkpoint(saved_now: int = 0) -> dict[str, Any]:
            # Review T1008k: where the run stands (as the full audit's position).
            return {
                "run": run,
                "started_at": begun,
                "processed": done_before + done + saved_now,
                "skipped": skipped[-MAX_SKIPPED:],
                "unread": dict(sorted(tries.items())),
            }

        def keep_position(session: Session, counted: int) -> None:
            # Review T1008m: the files this save counts (walks saved, and files they settled).
            if position is not None:
                position(session, checkpoint(counted))

        store.tag = run
        store.after_save = keep_position

        def failed(path: str, status: str, reason: str) -> dict[str, Any] | None:
            outcomes[status] += 1
            if len(failures) < MAX_LISTED_FAILURES:
                listed = {"path": path, "status": status, "reason": reason}
                failures.append(listed)
                return listed
            return None

        def save(walked: list[_Walked]) -> None:
            # Review T1008j: save a few walks; each counts as done once its save committed (a
            # file left waiting or not saved is not done: Continue takes it again).
            nonlocal stored, glitches, waiting, done, full
            if not walked:
                return
            items = {item[0]: item for item in walked}
            saved, left = self._save_walks(store, walked, cancelled)
            stored += len(saved)
            # Plays with glitches (information) as saved.
            glitches += sum(has_glitches(entry.judgement) for entry in saved)
            for entry in saved:
                outcomes[items[verification_key(entry.path)][4].state] += 1
                done += 1
                tries.pop(verification_key(entry.path), None)  # review T1008m: settled
                saved_now.add(verification_key(entry.path))
                reported(verification_key(entry.path), True)
            for key, why in left:
                path = items[key][1]
                reported(key, False)
                if why in {WAITING, OTHER_RULES, HEADER_CHANGED}:
                    waiting += 1
                    outcomes[WAITING] += 1
                    deferred.append(key)
                elif why == NOT_SAVED:
                    unsaved[NOT_SAVED] += 1
                    failed(path, NOT_SAVED, NOT_SAVED_TEXT)
                    deferred.append(key)
                elif why == NOT_CURRENT and key in rewalked:
                    # Review T1008s: a walk of its own walked again to check it on disk: the
                    # saved walk is of these bytes and stands (no newer result came first).
                    done += 1
                    tries.pop(key, None)
                    confirmed.add(key)
                else:
                    # Review T1008k: left to a newer result it is done; scanned again or gone
                    # from the Library meanwhile, it stays to do (a few runs at most). Review
                    # T1008m: so does a file a newer decode without a stream check came first to
                    # (``newer_decode``: the walk settled nothing). Review T1008n: and a file
                    # with no result of the walked bytes at all, counted apart as one that
                    # changed while it was checked (no walk of current bytes was done).
                    if why == CHANGED_DURING_CHECK:
                        failed(path, CHANGED_DURING_CHECK, _REFUSED_TEXT[CHANGED_DURING_CHECK])
                    else:
                        unsaved[why] += 1
                        words = _REFUSED_TEXT.get(why, _REFUSED_TEXT[NOT_CURRENT])
                        failed(path, SUPERSEDED, words)
                    if why in _DONE_WHEN_REFUSED:
                        done += 1
                        tries.pop(key, None)
                        continue
                    given_up = _one_more_try(tries, key)
                    if given_up:
                        done += 1
                        skipped.append(key)
                    else:
                        full = full or given_up is None
                        read_again.add(key)
            walked.clear()
            report(f"Checked {done:,} of {plural(len(candidates), 'MP3')} for glitches.")

        report(f"Checking {plural(len(candidates), 'MP3')} for glitches without decoding them.")
        # Review T1008r: a share that did not answer the check on disk pauses the run at once.
        not_answering = stop_reason == SHARE_UNAVAILABLE
        for start in range(0, len(candidates), CHUNK):
            if stop_reason is not None or cancelled():
                stop_reason = stop_reason or "cancelled"
                break
            if full:
                # Review T1008m: no room to track more: the files it tracks are settled first.
                stop_reason = READ_AGAIN
                break
            chunk = candidates[start : start + CHUNK]
            activity_id, waits, waited, why = self._admit(
                [row[1] for row in chunk], cancelled, report
            )
            lane_waits += waits
            lane_wait_seconds += waited
            if activity_id is None:
                stop_reason = why or "cancelled"
                break
            try:
                rows = store.get_many(row[0] for row in chunk)
                walked: list[_Walked] = []
                items = [(row[1], row[2], row[3]) for row in chunk]
                for (key, path, size, mtime), outcome in zip(
                    chunk, self._stream_outcomes(items, processes, cancelled), strict=False
                ):
                    previous_through, attempted_through = attempted_through, key
                    pacer.after(path)
                    _path, found, read, reason = outcome
                    bytes_read += int(read)
                    stored_row = rows.get(key)
                    if reason is None and (
                        stored_row is None or not stored_row.current_for(size, mtime)
                    ):
                        reason = "changed_since_scan"
                    if reason is not None or found is None or stored_row is None:
                        reason = reason or "unreadable"
                        status = "unreadable" if reason == WORKER_LOST else reason
                        listed = failed(path, status, reason)
                        reported(key, False)
                        # Review T1008k: a file not read is taken again by Continue, in up to
                        # MAX_READ_TRIES runs; then it is done and left to the next run.
                        earlier = tries.get(key, 0)
                        tried = _one_more_try(tries, key)
                        given_up = bool(tried)
                        if given_up:
                            done += 1
                            skipped.append(key)
                        else:
                            full = full or tried is None  # review T1008m: no room to track it
                            read_again.add(key)
                            if reason == "changed_since_scan":
                                scan_first.add(key)
                        if reason == "changed_since_scan":
                            changed_now.add(key)
                        if reason not in _NOT_READ:
                            streak = []
                            continue
                        if not streak:
                            through_before_streak = previous_through
                        streak.append((reason, listed, key, earlier, given_up))
                        if not _share_reachable(path):
                            # The share is gone: the files it left unread are not done, and
                            # were not tried (the outage is not theirs).
                            stop_reason = SOURCE_UNREACHABLE
                            unreachable = [Path(path).anchor or os.path.dirname(path)]
                            retry = len(streak)
                            for unread, entry, unread_key, before, was_given_up in streak:
                                outcomes[unread] -= 1
                                if entry is not None:
                                    failures.remove(entry)
                                if before:
                                    tries[unread_key] = before
                                else:
                                    tries.pop(unread_key, None)
                                if was_given_up:
                                    done -= 1
                                    skipped.remove(unread_key)
                                read_again.discard(unread_key)
                            attempted_through = through_before_streak
                            break
                        if len(streak) >= MAX_UNREAD_IN_A_ROW:
                            stop_reason = SHARE_UNAVAILABLE
                            break
                        continue
                    streak = []
                    walked.append((key, path, size, mtime, found))
                    if len(walked) >= SAVE_BATCH:
                        save(walked)
                save(walked)
            finally:
                self._service.activity.end(activity_id)
            report(f"Checked {done:,} of {plural(len(candidates), 'MP3')} for glitches.")
            if stop_reason is not None:
                break
            if cancelled():
                stop_reason = "cancelled"
                break
        elapsed = time.monotonic() - started
        if stop_reason is None and read_again:
            # Review T1008l: files left to read again pause the run (Continue reads them).
            stop_reason = READ_AGAIN
        paused = stop_reason in {SOURCE_UNREACHABLE, SHARE_UNAVAILABLE, READ_AGAIN}
        status = "completed" if stop_reason is None else "paused" if paused else "stopped"
        # Review T1008r: the walks it saved whose file on disk changed since and that were not
        # walked again now: left out of its totals, and a run that ends with them says to scan
        # (review T1008s: also one not checked first whose walk found it changed).
        stale = (moved | (unstatted & changed_now)) - saved_now - confirmed
        # Review T1008t (the coordinator's ruling): a walk not checked on disk counts only once
        # this part walked it again (saved, or its walk confirmed); else it is unchecked (still
        # to do), apart from a known change, and never counted as checked.
        unverified = unstatted - saved_now - confirmed - stale
        step = (
            _not_answering_step(limit)
            if not_answering
            else _with_limit(_read_again_step(len(read_again), len(scan_first), "MP3"), limit)
            if stop_reason == READ_AGAIN
            else _with_limit(
                "Continue the Full decode check to check the remaining MP3s for glitches.",
                limit,
            )
            # Review T1008o: also a stop at the limit's boundary (MP3s are left past it).
            if done < len(candidates) or (stop_reason is not None and beyond)
            # Review T1008r: a walk it saved whose file changed on disk since is no result.
            else _scan_step(len(stale), False)
            if stale
            else None
        )
        if continuation is not None and continuation.run:
            # Review T1008s: an MP3 it checked that the Library scanned again with other bytes
            # has no decode of them: it needs a Full decode check, which the step says.
            rescanned = len(store.rescanned(run))
            if rescanned:
                step = _with_sentence(step, _redecode_step(rescanned))
        step = _with_unchecked(step, len(unverified), "MP3")
        return {
            "status": status,
            "stop_reason": stop_reason,
            "cancelled": stop_reason == "cancelled",
            # The shared runner's self-pause (automation/runs.self_paused).
            "paused": paused,
            **({"unreachable": {"roots": unreachable}} if unreachable else {}),
            **base,
            "decoder_available": True,
            "processed": done,
            "not_processed": len(candidates) - done,
            "retry_on_continue": retry,
            "read_again": len(read_again),
            "stored": stored,
            "waiting_for_full_check": waiting,
            "deferred": deferred[:MAX_DEFERRED],
            "by_status": {state: count for state, count in sorted(outcomes.items()) if count},
            "glitches": glitches,
            "bytes_read": bytes_read,
            "attempted_through": attempted_through,
            # Review T1008j: the files Continue does not take again (the latest, when more).
            "skipped": skipped[-MAX_SKIPPED:],
            # Review T1008k: how many runs tried each file not read so far, why walks were not
            # saved, and the run's key and position.
            "unread": dict(sorted(tries.items())),
            "unsaved": dict(sorted(unsaved.items())),
            "run": run,
            # Review T1008q: in a part after Continue, the run's totals per file over all its
            # parts (the walks it saved, by their state, and those with glitches). Review T1008r:
            # with the run's own denominator, and without a walk of bytes no longer on disk.
            **(
                {
                    "run_totals": _run_totals(
                        store,
                        run,
                        walks=True,
                        leave_out=stale,
                        taken=[row[0] for row in candidates] + skipped,
                        unchecked=frozenset(unverified),
                    )
                }
                if continuation is not None
                else {}
            ),
            **({"share_not_answering": True} if not_answering else {}),
            "checkpoint": checkpoint(),
            "failures": failures,
            "lane_waits": lane_waits,
            "lane_wait_seconds": round(lane_wait_seconds, 1),
            "share_pause_seconds": round(pacer.paused_seconds, 1),
            "elapsed_seconds": round(elapsed, 3),
            "seconds_per_file_measured": round(elapsed / done, 3) if done else None,
            "worker_processes": processes if processes > 1 else 0,
            "next_step": step,
        }

    def _save_walks(
        self,
        store: DecodeVerifyStore,
        walked: Sequence[_Walked],
        cancelled: Callable[[], bool],
    ) -> tuple[list[VerificationEntry], list[tuple[str, str]]]:
        """Review T1008h/T1008i: save what the walks of one chunk found beside the results as
        saved now, under the sensitivity chosen now (both read again before each try: a
        judgement made again meanwhile, under a sensitivity chosen meanwhile, is the one the walk
        joins), tried again when another was chosen before the save
        (:func:`_retry_after_change`). The entries saved, and the files left with why
        (:data:`WAITING`, :data:`NOT_SAVED`: the setting kept changing, or review T1008j the
        store's reason: :data:`NOT_CURRENT`, ``rescanned``, ``left_library``, ``other_rules``;
        review T1008n: :data:`CHANGED_DURING_CHECK`, no result of the walked bytes)."""

        retries = 0
        while True:
            sensitivity = self._sensitivity()
            now = store.get_many(item[0] for item in walked)
            built = [
                (item[0], _stream_entry(item, now.get(item[0]), sensitivity)) for item in walked
            ]
            entries = [entry for _key, entry in built if isinstance(entry, VerificationEntry)]
            left = [(key, entry) for key, entry in built if isinstance(entry, str)]
            try:
                # Review T1008m: the files settled before the store (a full check saved them
                # meanwhile) count in the position saved with this batch.
                settled = sum(1 for _key, why in left if why == NOT_CURRENT)
                saved = store.save_stream_checks(
                    entries,
                    datetime.now(UTC).isoformat(),
                    **({"settled": settled} if settled else {}),
                )
            except SensitivityChanged:
                retries += 1
                if not _retry_after_change(retries, cancelled):
                    return [], [(item[0], NOT_SAVED) for item in walked]
                continue
            kept = {verification_key(entry.path) for entry in saved}
            refused = store.refused
            left += [
                (key, refused.get(key, NOT_CURRENT))
                for key, entry in built
                if isinstance(entry, VerificationEntry) and key not in kept
            ]
            return saved, left

    @staticmethod
    def _stream_outcomes(
        items: Sequence[tuple[str, int, int]], processes: int, cancelled: Callable[[], bool]
    ) -> Iterator[tuple[str, Any, int, str | None]]:
        """Each item's stream check, in order, until a cancel. 0.8.65: a Pause or Cancel is seen
        within :data:`_STAT_POLL_SECONDS` also while a file call does not return (a share that
        stopped answering): here through :func:`_walk_within`, in worker processes through
        ``ordered_map``'s ``should_stop``. Before, only between files."""

        if processes <= 1 or len(items) < 2:
            for item in items:
                if cancelled():
                    return
                outcome = _walk_within(item, cancelled)
                if outcome is None:
                    return
                yield outcome
            return
        outcomes = ordered_map(
            _stream_item,
            items,
            processes=processes,
            window=processes,
            shared_reads=True,
            chunk_size=1,
            minimum_items=2,
            pause=pause_for_gui,
            should_stop=cancelled,
            on_worker_loss=lambda item, reason: (item[0], None, 0, reason),
        )
        try:
            for outcome in outcomes:
                if cancelled():
                    return
                yield outcome
        finally:
            outcomes.close()

    def _admit(
        self,
        chunk: Sequence[str],
        cancelled: Callable[[], bool],
        report: Callable[[str], None],
    ) -> tuple[str | None, int, float, str | None]:
        """Admit one chunk to the research lane as a ``library.decode_verify.check`` of exactly
        its paths, waiting (cancellably) while a write of some of them runs."""

        registry = self._service.activity
        waits = 0
        waited = 0.0
        while True:
            try:
                activity_id = registry.begin(
                    CHECK, transport=AUDIT, arguments={"paths": list(chunk)}
                )
                return activity_id, waits, waited, None
            except LaneUnavailableError as error:
                waits += 1
                if cancelled():
                    return None, waits, waited, "cancelled"
                names = ", ".join(sorted({str(item.get("operation")) for item in error.conflicts}))
                report(f"Waiting for the write lane ({error.code}: {names}).")
                before = time.monotonic()
                registry.wait_for_change(LANE_WAIT_SECONDS)
                waited += time.monotonic() - before
            except Exception as error:  # the write gate: draining, read-only, recovering
                return None, waits, waited, f"writer_unavailable: {error}"[:300]

    # -- library.decode_verify.findings -----------------------------------------------------

    @staticmethod
    def _with_next_step(document: dict[str, Any]) -> dict[str, Any]:
        """A damaged MP3 or FLAC names the replace-from-backup preview that looks for a good
        copy in the mirror folders."""

        path = str(document.get("path") or "")
        if (
            document.get("status") in DAMAGE_VERDICTS
            and PureWindowsPath(path).suffix.casefold() in REPLACEABLE_SUFFIXES
        ):
            document["next_step"] = {
                "operation": "audio.replace_from_backup.preview",
                "arguments": {"paths": [path]},
                "note": (
                    "Looks for a cleaner copy in the backup folders that mirror this "
                    "file's Library root. Confirm a separate preview before replacing "
                    "anything."
                ),
            }
        return document

    def findings(
        self,
        *,
        statuses: Sequence[str] | None = None,
        limit: int = 100,
        offset: int = 0,
        paths: Sequence[Path] | None = None,
        include_summary: bool = True,
    ) -> dict[str, Any]:
        if paths is not None and not paths:
            raise ValueError("Choose at least one file.")
        if not 1 <= int(limit) <= MAX_FINDINGS_PAGE or int(offset) < 0:
            raise ValueError(f"limit is 1-{MAX_FINDINGS_PAGE:,} and offset 0 or more.")
        wanted = list(dict.fromkeys(statuses or ("damaged", "undecodable")))
        unknown = [value for value in wanted if value not in VERDICTS]
        if unknown:
            raise ValueError(f"statuses are among: {', '.join(VERDICTS)}.")
        store = self._store()
        sensitivity = self._sensitivity()
        # 0.8.64 (reviews T1008f, T1008g): judged in memory under the chosen sensitivity, never
        # saved here, and read from one snapshot. Each item names the sensitivity of its verdict
        # and the one it was saved under.
        rows, total, summary, saved = store.findings_view(
            sensitivity,
            wanted,
            limit=int(limit),
            offset=int(offset),
            keys=None if paths is None else {verification_key(path) for path in paths},
            include_summary=include_summary,
        )
        # Review T1008t: a result judged with another header finding than today's audit's is
        # marked: the next check measures it again (named Verify and the full check alike).
        header_due = store.header_recheck_keys(row.normalized_path for row in rows) if rows else ()
        duration_due = (
            store.duration_recheck_keys(row.normalized_path for row in rows) if rows else ()
        )
        items = [
            self._with_next_step(
                {
                    **row.document(),
                    "saved_sensitivity": saved.get(row.normalized_path, row.rules),
                    **(_HEADER_RECHECK if row.normalized_path in header_due else {}),
                    **(_DURATION_RECHECK if row.normalized_path in duration_due else {}),
                }
            )
            for row in rows
        ]
        rejudged = len(saved)
        return {
            "read_only": True,
            "statuses": wanted,
            "items": items,
            "count": len(items),
            "total": total,
            "limit": int(limit),
            "offset": int(offset),
            **({"summary": summary} if include_summary else {}),
            "labels": {value: VERDICT_LABELS[value] for value in VERDICTS},
            "sensitivity": sensitivity,
            "rejudged": rejudged,
        }


class _Observing(Sequence[str]):
    """Review T1008j: paths that call ``observe`` with each path as it is taken (the shared
    pool takes each just before a worker reads it; a path taken again is observed again)."""

    def __init__(self, paths: Sequence[str], observe: Callable[[str], None]) -> None:
        self._paths = paths
        self._observe = observe

    def __len__(self) -> int:
        return len(self._paths)

    @overload
    def __getitem__(self, index: int) -> str: ...

    @overload
    def __getitem__(self, index: slice) -> Sequence[str]: ...

    def __getitem__(self, index: int | slice) -> str | Sequence[str]:
        if isinstance(index, slice):
            taken = self._paths[index]
            for path in taken:
                self._observe(path)
            return taken
        path = self._paths[index]
        self._observe(path)
        return path


class _Verifier:
    """Verifies files one after another in this process (one worker), or side by side in
    ``workers`` processes of the shared pool (``parallel_work``; ffmpeg decodes in its own process
    and the PCM is measured in pure Python, so threads would share one core). A cancel stops
    between files: the files not yet taken are not processed. If a private retry also loses its
    worker, that file has no measurement and the following files still get their turn."""

    def __init__(
        self,
        *,
        workers: int,
        ffmpeg: str | None,
        is_cancelled: Callable[[], bool] | None,
        loudness_true_peak: bool | None = None,
    ) -> None:
        self._ffmpeg = ffmpeg
        self._loudness_true_peak = loudness_true_peak
        self._is_cancelled = is_cancelled
        self.processes = workers if workers > 1 else 0

    def __enter__(self) -> _Verifier:
        return self

    def __exit__(self, *_exc: object) -> None:
        return None

    def _cancelled(self) -> bool:
        return self._is_cancelled is not None and self._is_cancelled()

    def kept_reason(
        self,
        path: str,
        measurement: DecodeMeasurement,
        measured: tuple[int, int],
        earlier_status: str | None,
        observed: Observed | None,
        *,
        recheck: bool,
    ) -> str | None:
        """Why a new measurement cannot replace the earlier result for the same bytes."""

        if earlier_status is None or earlier_status == NO_RESULT:
            return None
        if measurement.failed is not None:
            return measurement.failed
        if not recheck or measurement.completed:
            return None
        if earlier_status != "verified" or measurement.status != "undecodable":
            return measurement.error or "ffmpeg could not decode the file."

        # Two independent findings on a readable file can overturn Verified. Each worker
        # checks the size, time and file id before and after. Keep the original observation
        # for the save, which checks the Library and the earlier result again.
        if observed is None or observed.library != measured:
            return "The file must match its size and modification time in the Library."
        if self._cancelled():
            return "The second decode was cancelled."
        try:
            with open(path, "rb") as source:
                source.read(1)
        except OSError as error:
            return f"The file could not be opened again ({error})."[:300]
        with read_slot():
            _, second, identity, reason = self._outcome(verify_detached(path, ffmpeg=self._ffmpeg))
        if reason is not None or second is None:
            if reason == _CHANGED:
                return "The file changed during the second decode."
            if reason == _GONE:
                return "The file was unavailable for the second decode."
            return reason or "The second decode had no result."
        if identity != measured:
            return "The file changed between decodes."
        if second.failed is not None:
            return second.failed
        if second.status != "undecodable":
            return "The second decode could not confirm that the file has no playable audio."
        return None

    def _outcome(self, raw: tuple[str, dict[str, Any] | None, Any, str | None]) -> Verified:
        path, document, measured, reason = raw
        measurement = None if document is None else DecodeMeasurement.from_document(document)
        identity = None if measured is None else (int(measured[0]), int(measured[1]))
        cached = document.get("_reusable_loudness") if document is not None else None
        if (
            cached is not None
            and identity is not None
            and reason is None
            and self._ffmpeg is not None
            and self._loudness_true_peak is not None
        ):
            digest, blocks, peak = cached
            remember_loudness(
                digest, self._ffmpeg, self._loudness_true_peak, LoudnessMeasurement(blocks, peak)
            )
        return path, measurement, identity, reason

    def run(
        self, paths: Sequence[str], observe: Callable[[str], None] | None = None
    ) -> Iterator[Verified]:
        """Each path's outcome, in the order of ``paths``. ``observe`` (review T1008j) is called
        with each path immediately before it is handed to the decoder."""

        if self._loudness_true_peak is None:
            verify = partial(verify_detached, ffmpeg=self._ffmpeg)
        else:
            verify = partial(
                verify_detached, ffmpeg=self._ffmpeg, loudness_true_peak=self._loudness_true_peak
            )
        if self.processes <= 1 or len(paths) < 2:
            for path in paths:
                if self._cancelled():
                    yield path, None, None, "not_processed"
                    continue
                if observe is not None:
                    observe(path)
                with read_slot():
                    result = self._outcome(verify(path))
                yield result
            return
        outcomes = ordered_map(
            verify,
            paths if observe is None else _Observing(paths, observe),
            processes=self.processes,
            window=self.processes,
            shared_reads=True,
            chunk_size=1,
            minimum_items=2,
            pause=pause_for_gui,
            on_worker_loss=lambda path, reason: (path, None, None, reason),
        )
        try:
            for index in range(len(paths)):
                if self._cancelled():
                    for later in paths[index:]:
                        yield later, None, None, "not_processed"
                    return
                yield self._outcome(next(outcomes))
        finally:
            outcomes.close()


__all__ = [
    "AUDIO_SUFFIXES",
    "AUDIT",
    "CHECK",
    "CHUNK",
    "FINDINGS",
    "MODES",
    "DecodeVerifyRuns",
]
